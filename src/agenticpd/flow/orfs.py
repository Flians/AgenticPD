"""ORFS staged runner for AgenticPD.

Staged `make` execution + metadata parsing:

  - STAGE_GROUPS merges grt + route + finish into ONE "routing" stage
    (the flow's last decision point). Under the default protocol
    (grt_only=True) the routing stage stops at global route and its WNS is
    the in-search objective; detailed routing + signoff are then run once
    on the final incumbent. grt_only=False runs the full grt+route+finish
    group per node and reads the post-DRT signoff WNS.
  - Per-stage env-var remapping (e.g.
    GRT_SETUP_SLACK_MARGIN -> SETUP_SLACK_MARGIN) now comes straight from the
    `orfs_var` field in search/spaces/<platform>.yaml -- see
    agenticpd.search.search_space.SearchSpace.compose_env. The runner just takes an
    already-composed env dict per stage and shells it out.
  - The "finish" phony target is resolved to explicit file targets
    (6_report.log, 6_final.sdc) so the flow stops at post-DRT signoff and
    skips the GDS merge (which needs KLayout and adds nothing to the QoR
    readings).
  - ORFSRunner prepends tools/install/{OpenROAD,yosys}/bin to PATH for every
    subprocess call. The top-level Makefile self-resolves OPENROAD_EXE/
    YOSYS_EXE to absolute paths when not on PATH (see scripts/variables.mk),
    so most stages work without this -- but the CTS stage's
    equivalence check (eqy, invoked from cts.tcl's run_equivalence_test)
    shells out to a bare `yosys` command and has no such fallback, so it
    fails with "yosys: command not found" unless PATH is set.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any


class ORFSRunError(RuntimeError):
    pass


class ORFSTimeoutAbort(ORFSRunError):
    """Routing aborted -- either by the agent watchdog (unproductive DRT) or by
    the hard wall-clock backstop. Subclasses ORFSRunError so callers that catch
    ORFSRunError still record it as a failed iteration, but carries `events`
    (the watchdog trajectory + decision) so the record can distinguish an
    agent-decided abort from an ordinary flow failure."""

    def __init__(self, message: str, events: list[dict] | None = None, agent_decided: bool = False):
        super().__init__(message)
        self.events = events or []
        self.agent_decided = agent_decided


# Ordered stage groups for staged execution. Each tuple lists the make targets
# that belong to one stage's decision point.
STAGE_GROUPS: dict[str, tuple[str, ...]] = {
    "floorplan": ("synth", "floorplan"),
    "placement": ("place",),
    "cts": ("cts",),
    "routing": ("grt", "route", "finish"),
}
# Routing stage of the default protocol (grt_only=True): stop at global route
# (5_1_grt); the in-search objective is the GR-stage WNS
# (globalroute__timing__setup__ws). Detailed routing + signoff are run once,
# on the final incumbent, with STAGE_GROUPS.
STAGE_GROUPS_GRT_ONLY: dict[str, tuple[str, ...]] = {
    **STAGE_GROUPS,
    "routing": ("grt",),
}
STAGE_ORDER: tuple[str, ...] = ("floorplan", "placement", "cts", "routing")

# metadata.json key prefix (before "__timing__setup__ws") holding each stage's
# most-recently-completed WNS reading. For "routing": "globalroute" (GR-stage
# WNS, STAGE_WNS_KEY_GRT_ONLY) is the in-search objective of the default
# protocol; "finish" (post-DRT signoff) is what the final DR of the incumbent
# -- and every node in --dr-every-node mode -- reports.
STAGE_WNS_KEY: dict[str, str] = {
    "floorplan": "floorplan",
    "placement": "detailedplace",
    "cts": "cts",
    "routing": "finish",
}
STAGE_WNS_KEY_GRT_ONLY: dict[str, str] = {
    **STAGE_WNS_KEY,
    "routing": "globalroute",
}


class ORFSRunner:
    def __init__(
        self,
        orfs_root: Path,
        design_config: str,
        platform: str,
        design: str,
        fixed_env: dict[str, Any] | None = None,
        grt_only: bool = False,
        stage_timeout_s: int | None = None,
    ) -> None:
        self.orfs_root = orfs_root
        self.design_config = design_config
        self.platform = platform
        self.design = design
        self.fixed_env = fixed_env or {}
        # grt_only: the routing stage stops at global route (5_1_grt) and its
        # WNS (globalroute__timing__setup__ws) is the in-search objective --
        # the default protocol; grt_only=False runs detailed routing + signoff
        # in the routing stage and reads the post-DRT WNS.
        self.grt_only = grt_only
        # per-stage wall-clock cap; None -> AGENTICPD_STAGE_TIMEOUT_S (7200)
        self.stage_timeout_s = stage_timeout_s
        self.stage_groups = STAGE_GROUPS_GRT_ONLY if grt_only else STAGE_GROUPS
        self.stage_wns_key = STAGE_WNS_KEY_GRT_ONLY if grt_only else STAGE_WNS_KEY
        self._subprocess_env = self._build_subprocess_env(orfs_root)

    @staticmethod
    def _build_subprocess_env(orfs_root: Path) -> dict[str, str]:
        """os.environ with tools/install/{OpenROAD,yosys}/bin prepended to
        PATH (equivalent to sourcing env.sh) -- required by sub-tools that
        shell out to a bare `yosys`/`openroad` command with no absolute-path
        fallback (e.g. cts.tcl's equivalence check via eqy)."""
        backend_root = orfs_root.parent
        extra_bins = [
            backend_root / "tools" / "install" / "OpenROAD" / "bin",
            backend_root / "tools" / "install" / "yosys" / "bin",
        ]
        env = os.environ.copy()
        env["PATH"] = ":".join([*(str(p) for p in extra_bins), env.get("PATH", "")])
        # Cap per-run parallelism. ORFS variables.mk defaults NUM_CORES to
        # `nproc` and passes it as `openroad -threads N`, so a few concurrent
        # detailed-routing phases oversubscribe a shared host. A uniform
        # explicit cap keeps threading identical across runs (and QoR
        # comparable, since some OpenROAD steps are thread-count sensitive).
        # Override via AGENTICPD_NUM_CORES.
        env["NUM_CORES"] = os.environ.get("AGENTICPD_NUM_CORES", "8")
        return env

    def clean(self, flow_variant: str) -> None:
        """Remove all build state for a flow_variant so it can be rerun clean."""
        cmd = [
            "make",
            f"DESIGN_CONFIG=./{self.design_config}",
            f"FLOW_VARIANT={flow_variant}",
            "clean_all",
        ]
        proc = subprocess.run(
            cmd, cwd=self.orfs_root, capture_output=True, text=True, env=self._subprocess_env
        )
        if proc.returncode != 0:
            raise ORFSRunError(f"clean_all failed: {proc.stderr}")

    def run_stage(
        self,
        *,
        stage: str,
        flow_variant: str,
        env: dict[str, Any],
        iteration_dir: Path,
        watchdog: Any = None,
    ) -> dict[str, Any]:
        """Run one stage group (make targets) and read back metadata afterwards.

        `env` must already be composed (bare ORFS make var names -> values);
        see search_space.SearchSpace.compose_env. Returns the cumulative
        metadata dict (all stages completed so far in this flow_variant).
        """
        if stage not in self.stage_groups:
            raise ValueError(f"Unknown stage '{stage}', expected one of {STAGE_ORDER}")

        reports_dir = self.orfs_root / "reports" / self.platform / self.design / flow_variant
        shared_args = self._shared_args(flow_variant, env)

        resolved: list[str] = []
        for t in self.stage_groups[stage]:
            if t == "finish":
                resolved.append(f"./logs/{self.platform}/{self.design}/{flow_variant}/6_report.log")
                resolved.append(f"./results/{self.platform}/{self.design}/{flow_variant}/6_final.sdc")
            else:
                resolved.append(t)

        cmd_build = [shared_args[0], *resolved, *shared_args[1:]]
        cmd_meta = [shared_args[0], "metadata-generate", *shared_args[1:]]

        stdout_chunks: list[str] = []
        stderr_chunks: list[str] = []
        command_log: list[list[str]] = []

        log_dir = iteration_dir / stage
        log_dir.mkdir(parents=True, exist_ok=True)

        # Hard wall-clock cap per stage. Detailed-router runtime can grow
        # sharply past the utilization sweet spot (Jung et al., ICCAD'21), and
        # an uncapped run would block a session indefinitely. A timeout is
        # recorded as a failed node (never estimated from an earlier stage's
        # numbers). Default 2 h; override via AGENTICPD_STAGE_TIMEOUT_S or the
        # runner's stage_timeout_s (the final DR of a session uses a longer
        # cap, see deep_tree.run_tree_session).
        stage_timeout = self.stage_timeout_s or int(
            os.environ.get("AGENTICPD_STAGE_TIMEOUT_S", "7200"))
        stdout_path = log_dir / "orfs.stdout.log"
        stderr_path = log_dir / "orfs.stderr.log"
        watchdog_events: list[dict] = []
        # The agent watchdog only supervises the routing BUILD command (the one
        # that runs detailed routing). Every other stage, and the fast
        # metadata-generate pass, use the plain path below unchanged.
        watch_build = watchdog is not None and stage == "routing"
        t0 = time.monotonic()

        for cmd in (cmd_build, cmd_meta):
            command_log.append(cmd)
            if watch_build and cmd is cmd_build:
                rc = self._run_watched(cmd, stdout_path, stderr_path,
                                       stage_timeout, watchdog, watchdog_events)
                if rc != 0:
                    raise ORFSRunError(
                        f"Stage '{stage}' failed with code {rc}. See {log_dir}/orfs.*.log"
                    )
                continue
            proc = subprocess.Popen(
                cmd, cwd=self.orfs_root, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                env=self._subprocess_env, start_new_session=True,
            )
            try:
                out, err = proc.communicate(timeout=stage_timeout)
            except subprocess.TimeoutExpired:
                # kill the whole process group -- make's openroad child would
                # otherwise survive as an orphan and keep burning cores
                self._killpg(proc)
                out, err = proc.communicate()
                stdout_chunks.append(out or "")
                stderr_chunks.append(err or "")
                self._append(stdout_path, "\n".join(stdout_chunks))
                self._append(stderr_path, "\n".join(stderr_chunks))
                raise ORFSTimeoutAbort(
                    f"Stage '{stage}' hit hard {stage_timeout}s backstop "
                    f"(process group killed). See {log_dir}/orfs.*.log",
                    events=watchdog_events, agent_decided=False,
                )
            stdout_chunks.append(out)
            stderr_chunks.append(err)
            if proc.returncode != 0:
                self._append(stdout_path, "\n".join(stdout_chunks))
                self._append(stderr_path, "\n".join(stderr_chunks))
                raise ORFSRunError(
                    f"Stage '{stage}' failed with code {proc.returncode}. See {log_dir}/orfs.*.log"
                )

        # In the watched path the build command already streamed its output to
        # the log files; only the meta command's chunks (if any) remain to flush.
        if stdout_chunks:
            self._append(stdout_path, "\n".join(stdout_chunks))
            self._append(stderr_path, "\n".join(stderr_chunks))
        elif not watch_build:
            stdout_path.write_text("")
            stderr_path.write_text("")

        metadata_path = reports_dir / "metadata.json"
        if not metadata_path.exists():
            raise ORFSRunError(f"metadata.json not found after stage '{stage}'")
        metadata = json.loads(metadata_path.read_text())

        artifacts_dir = iteration_dir / "orfs_artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(metadata_path, artifacts_dir / f"metadata_{stage}.json")

        result = {"command": command_log, "metadata": metadata,
                  "routing_wall_s": round(time.monotonic() - t0, 1)}
        if watchdog_events:
            result["watchdog_events"] = watchdog_events
        return result

    @staticmethod
    def _killpg(proc: "subprocess.Popen") -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _append(path: Path, text: str) -> None:
        with open(path, "a") as f:
            f.write(text)

    def _run_watched(self, cmd: list[str], stdout_path: Path, stderr_path: Path,
                     stage_timeout: int, watchdog: Any,
                     events: list[dict]) -> int:
        """Run the routing build command under the agent watchdog. Streams
        stdout/stderr to files (no PIPE -> no fill-deadlock during a long
        route), polls for completion, and at the soft threshold hands the live
        DRT convergence trajectory to the agent, which decides continue/abort.
        Returns the process return code; raises ORFSTimeoutAbort on abort."""
        from .watchdog import parse_drt_progress

        poll_s = int(os.environ.get("AGENTICPD_ROUTE_POLL_S", "20"))
        with open(stdout_path, "w") as fout, open(stderr_path, "w") as ferr:
            proc = subprocess.Popen(
                cmd, cwd=self.orfs_root, stdout=fout, stderr=ferr,
                stdin=subprocess.DEVNULL, text=True,
                env=self._subprocess_env, start_new_session=True,
            )
            start = time.monotonic()
            next_consult = watchdog.soft_s
            while True:
                try:
                    proc.wait(timeout=poll_s)
                    break
                except subprocess.TimeoutExpired:
                    pass
                elapsed = time.monotonic() - start
                if elapsed >= stage_timeout:
                    self._killpg(proc)
                    events.append({"kind": "hard_timeout", "elapsed_s": round(elapsed)})
                    raise ORFSTimeoutAbort(
                        f"Routing hit hard {stage_timeout}s backstop (process group killed).",
                        events=events, agent_decided=False,
                    )
                if elapsed < next_consult:
                    continue
                try:
                    text = stdout_path.read_text(errors="ignore")
                except OSError:
                    text = ""
                progress = parse_drt_progress(text)
                if (not progress["drt_started"] or progress["drt_finished"]
                        or not progress["violations"]):
                    # not in DRT yet / already done / no violation sample to judge
                    next_consult = elapsed + poll_s
                    continue
                decision = watchdog.consult(elapsed_s=elapsed, progress=progress)
                events.append({
                    "kind": "consult", "elapsed_s": round(elapsed),
                    "iters_in_pass": progress["iters_in_pass"], "end_iter": progress["end_iter"],
                    "n_passes": progress["n_passes"],
                    "violations_tail": progress["violations"][-8:],
                    "action": decision["action"], "reason": decision["reason"],
                })
                print(f"[watchdog] {elapsed/60:.1f}min pass#{progress['n_passes']} "
                      f"iter={progress['iters_in_pass']}/{progress['end_iter']} "
                      f"viol_tail={progress['violations'][-4:]} -> {decision['action']}: {decision['reason']}",
                      flush=True)
                if decision["action"] == "abort":
                    self._killpg(proc)
                    raise ORFSTimeoutAbort(
                        f"Routing aborted by agent watchdog at {elapsed/60:.1f} min: {decision['reason']}",
                        events=events, agent_decided=True,
                    )
                next_consult = elapsed + decision.get("grant_s", 600)
            return proc.returncode

    def _shared_args(self, flow_variant: str, env: dict[str, Any]) -> list[str]:
        args = ["make", f"DESIGN_CONFIG=./{self.design_config}", f"FLOW_VARIANT={flow_variant}"]
        for key, value in self.fixed_env.items():
            args.append(f"{key}={self._format_value(value)}")
        for key, value in env.items():
            args.append(f"{key}={self._format_value(value)}")
        return args

    @staticmethod
    def _format_value(value: Any) -> str:
        if isinstance(value, bool):
            return "1" if value else "0"
        return str(value)

    def stage_wns(self, metadata: dict[str, Any], stage: str) -> float | None:
        """Read WNS for `stage` using THIS runner's key map (grt_only reads
        the GR-stage WNS for routing, post-DRT signoff otherwise)."""
        return wns(metadata, stage, key_map=self.stage_wns_key)

    def stage_tns(self, metadata: dict[str, Any], stage: str) -> float | None:
        return tns(metadata, stage, key_map=self.stage_wns_key)


def wns(metadata: dict[str, Any], stage: str,
        key_map: dict[str, str] | None = None) -> float | None:
    """Read WNS (worst negative slack, setup corner) for `stage` from a
    metadata dict. key_map=STAGE_WNS_KEY: stage="routing" reads the post-DRT
    signoff value ("finish"). STAGE_WNS_KEY_GRT_ONLY (or a runner's
    stage_wns()) reads the GR-stage value ("globalroute") instead."""
    key_prefix = (key_map or STAGE_WNS_KEY)[stage]
    val = metadata.get(f"{key_prefix}__timing__setup__ws")
    return float(val) if val is not None else None


def tns(metadata: dict[str, Any], stage: str,
        key_map: dict[str, str] | None = None) -> float | None:
    """Read TNS (total negative slack, setup corner) for `stage`, same key
    mapping as wns()."""
    key_prefix = (key_map or STAGE_WNS_KEY)[stage]
    val = metadata.get(f"{key_prefix}__timing__setup__tns")
    return float(val) if val is not None else None
