"""Agentic DRT watchdog.

When detailed routing (TritonRoute, the flow's dominant time sink) runs
abnormally long, the Python harness reports the LIVE convergence trajectory to
an agent, which DECIDES whether to keep routing or abort this configuration and
move to the next iteration. The abort is the agent's decision, informed by the
harness -- not a hard-coded timer.

WHY trajectory, not wall-clock: a long detailed route is often converging,
not failing (the router iterates to legalize DRCs and close timing), so a
wall-clock-only timeout would kill good long runs. detailed_route prints
"Number of violations = V" once per optimization iteration; the trajectory of
those counts is the real signal:
  steadily -> 0        = productively closing  -> KEEP ROUTING
  plateau / oscillate  = unlikely to converge  -> ABORT (try next config)
A fixed timer cannot tell these apart; an agent reading the trajectory can.

On any LLM/infra failure the watchdog defaults to CONTINUE, so a network
blip can never cost a good run.
"""
from __future__ import annotations

import os
import re
from typing import Any, Optional

# ---- live detail_route log parsing --------------------------------------

_ENDITER = re.compile(r"-droute_end_iter\s+(\d+)")
_START = re.compile(r"Start (\d+)(?:st|nd|rd|th) optimization iteration")
_VIOL = re.compile(r"Number of violations = (\d+)")
_DRT_BEGIN = re.compile(r"stage 5_2_route|Running detail_route|detailed_route -output_drc")
_DRT_DONE = re.compile(r"Complete detail routing|stage 5_3_fillcell|5_3_fillcell fillcell")


def parse_drt_progress(text: str) -> dict[str, Any]:
    """Extract the detailed-route convergence state from the live make stdout.

    violations[k] = DRC-violation count reported at successive TritonRoute
    optimization iterations ("Number of violations = V"). Detailed routing is
    invoked in SEVERAL passes (repair_timing / incremental global route between
    them); each pass restarts its "Start Nth optimization iteration" counter at
    0, so we track the current pass separately. end_iter is the per-pass
    iteration cap (`-droute_end_iter`); a pass grinding toward that cap with
    violations still high is the pathological case.
    """
    m = _ENDITER.search(text)
    end_iter = int(m.group(1)) if m else None
    viols = [int(x) for x in _VIOL.findall(text)]
    start_nums = [int(x) for x in _START.findall(text)]
    n_passes = sum(1 for n in start_nums if n == 0)
    iters_in_pass = start_nums[-1] if start_nums else None
    return {
        "drt_started": bool(_DRT_BEGIN.search(text)),
        "drt_finished": bool(_DRT_DONE.search(text)),
        "end_iter": end_iter,
        "iters_in_pass": iters_in_pass,
        "n_passes": n_passes,
        "violations": viols,
    }


def _trajectory_text(progress: dict[str, Any]) -> str:
    v = progress.get("violations") or []
    if not v:
        return ("detailed routing has started but no optimization iteration has "
                "reported a violation count yet.")
    shown = v if len(v) <= 14 else v[:2] + ["..."] + v[-10:]
    line = " -> ".join(str(x) for x in shown)
    latest, lowest = v[-1], min(v)
    tail = v[-5:]
    if latest == 0:
        trend = "the current pass has reached 0 violations (it is converging/near done)"
    elif len(tail) >= 3 and tail[-1] < tail[0] * 0.9:
        trend = "decreasing"
    elif len(tail) >= 3 and tail[-1] > tail[0] * 1.1:
        trend = "increasing (diverging)"
    elif len(tail) >= 3:
        trend = "roughly flat over the last few iterations (not converging)"
    else:
        trend = "too few samples to judge the trend"
    ei, ip, npass = progress.get("end_iter"), progress.get("iters_in_pass"), progress.get("n_passes")
    head = ""
    if ip is not None and ei is not None:
        head = f"Current routing pass is on optimization iteration {ip} of at most {ei}"
        head += f" (routing pass #{npass}). " if npass and npass > 1 else ". "
    return (f"{head}Violations per iteration so far: {line}. "
            f"Latest={latest}, lowest-so-far={lowest}, recent trend: {trend}.")


# ---- the adjudicator agent ----------------------------------------------

WATCHDOG_SYSTEM_PROMPT = (
    "You are the routing-time adjudicator of an automated physical-design flow. "
    "Detailed routing (TritonRoute) for the CURRENT configuration has been "
    "running longer than this design usually takes. TritonRoute legalizes wire "
    "and via DRC violations over successive optimization iterations, driving the "
    "violation count toward 0 (timing closes only at 0 violations). You are given "
    "the live violation trajectory and how long it has run. Decide:\n"
    "  continue  -- the trajectory is steadily heading toward 0; it is "
    "productively closing. Long routes on hard designs often give the BEST "
    "timing, so do NOT abort a converging run.\n"
    "  abort     -- the trajectory has plateaued or is oscillating while many "
    "optimization iterations remain; it is unlikely to converge soon. Aborting "
    "records this configuration as a timeout (no score) and lets the flow spend "
    "its budget on the next configuration instead.\n"
    "Weigh the convergence trend far more than the raw elapsed time. Call "
    "route_time_decision exactly once."
)


def _build_decision_tool():
    from typing import Literal

    from langchain_core.tools import StructuredTool
    from pydantic import Field, create_model

    Model = create_model(
        "RouteTimeDecision",
        action=(Literal["continue", "abort"], Field(..., description="keep routing or abort this configuration")),
        reason=(str, Field(..., description="one sentence citing the violation trajectory / trend")),
        grant_minutes=(Optional[int], Field(10, description="if continue: minutes to keep routing before re-checking")),
    )

    def _decide(action: str, reason: str, grant_minutes: Optional[int] = 10) -> str:
        return f"Recorded routing-time decision: {action} ({reason})"

    return StructuredTool.from_function(
        func=_decide,
        name="route_time_decision",
        description="Decide whether detailed routing should continue or abort. Call exactly once.",
        args_schema=Model,
    )


class RouteWatchdog:
    """Closure object handed to ORFSRunner.run_stage. `.soft_s` is when the
    first consult fires; `.consult()` runs the adjudicator agent and returns
    {'action','reason','grant_s'}."""

    def __init__(self, *, model: Any, design: str, typical_drt_s: float,
                 soft_mult: float, soft_floor_s: float):
        self.model = model
        self.design = design
        self.typical_drt_s = typical_drt_s
        self.soft_s = max(soft_floor_s, soft_mult * typical_drt_s)

    def consult(self, *, elapsed_s: float, progress: dict[str, Any]) -> dict[str, Any]:
        traj = _trajectory_text(progress)
        typ = self.typical_drt_s / 60.0
        context = (
            f"Design: {self.design}. Detailed routing has run {elapsed_s/60:.1f} min "
            f"(this design typically finishes detailed routing in about {typ:.0f} min).\n"
            f"{traj}\n"
            "Should routing continue, or abort this configuration and move on?"
        )
        try:
            from deepagents import create_deep_agent

            tool = _build_decision_tool()
            agent = create_deep_agent(model=self.model, tools=[tool],
                                      system_prompt=WATCHDOG_SYSTEM_PROMPT)
            result = agent.invoke({"messages": [{"role": "user", "content": context}]})
            action, reason, grant = "continue", "no decision parsed", 10
            for msg in result["messages"]:
                for call in getattr(msg, "tool_calls", None) or []:
                    if call["name"] == "route_time_decision":
                        a = call["args"]
                        action = a.get("action", "continue")
                        reason = a.get("reason", "")
                        grant = a.get("grant_minutes") or 10
        except Exception as exc:  # noqa: BLE001 -- infra failure must never abort a good run
            return {"action": "continue", "reason": f"adjudicator unavailable ({exc}); defaulting to continue",
                    "grant_s": 600, "context": context}
        return {"action": action, "reason": reason,
                "grant_s": max(60, int(grant) * 60), "context": context}


def make_route_watchdog(*, model: Any, design: str) -> Optional[RouteWatchdog]:
    """Build a watchdog iff AGENTICPD_ROUTE_WATCHDOG is set. Tunables (env):
      AGENTICPD_ROUTE_WATCHDOG      1 to enable (default off -> None)
      AGENTICPD_ROUTE_SOFT_MULT     first consult at mult x typical DRT (default 1.5)
      AGENTICPD_ROUTE_SOFT_FLOOR_S  never consult before this many s (default 600)
      AGENTICPD_ROUTE_TYPICAL_S     override the per-design typical DRT seconds
    """
    if os.environ.get("AGENTICPD_ROUTE_WATCHDOG", "0") not in ("1", "true", "True"):
        return None
    # rough per-design detailed-route wall-clock (s), used only to schedule
    # the first consult; fallback 1200 s for other designs. Override via
    # AGENTICPD_ROUTE_TYPICAL_S.
    typical = {"gcd": 60, "aes": 1200, "ibex": 1200, "jpeg": 1800}
    typ = float(os.environ.get("AGENTICPD_ROUTE_TYPICAL_S", typical.get(design, 1200)))
    mult = float(os.environ.get("AGENTICPD_ROUTE_SOFT_MULT", "1.5"))
    floor = float(os.environ.get("AGENTICPD_ROUTE_SOFT_FLOOR_S", "600"))
    return RouteWatchdog(model=model, design=design, typical_drt_s=typ,
                         soft_mult=mult, soft_floor_s=floor)
