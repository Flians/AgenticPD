"""Stage subagent: proposes ORFS parameters for one PD stage.

Python OWNS the ORFS execution loop; the LLM never shells out to `make`
directly -- agents do the REASONING (propose params, judge).

The stage agent's only job is to call a single structured tool
(`propose_params`) with the values it wants to change from default. Python
reads the proposal straight out of the tool-call arguments in the agent's
message trajectory -- no free-text parsing -- and hands it to
search_space.SearchSpace.compose_env() + orfs.ORFSRunner.run_stage();
anything left unset keeps its current value (the inherited configuration,
or the ORFS/config.mk default at the root). The agent never
touches ORFS/`make` directly.
"""
from __future__ import annotations

from typing import Any, Optional

from pydantic import Field, create_model

from ..search.search_space import ParamSpec, SearchSpace

PROPOSE_TOOL_NAME = "propose_params"
# name of the free-text field every proposal schema carries (cross-iteration experience)
CONCLUSION_FIELD = "conclusion"


def _py_type(p: ParamSpec):
    if p.type == "int":
        return int
    if p.type == "float":
        return float
    if p.type == "bool":
        return bool
    if p.type == "enum":
        from typing import Literal

        return Literal[tuple(p.values)]
    raise ValueError(f"Unsupported param type '{p.type}' for '{p.name}'")


def _coerce(p: ParamSpec, raw: str):
    """Coerce a config.mk string value to the param's type; None if it isn't
    a plain literal (make expressions like $(...) can't anchor a schema)."""
    try:
        if p.type == "int":
            return int(float(raw))
        if p.type == "float":
            return float(raw)
        if p.type == "bool":
            return raw.strip() in ("1", "true", "True")
    except (TypeError, ValueError):
        return None
    return None


# Design anchoring of the proposal schema. Stock designs override several of
# the generic yaml defaults in their own config.mk (e.g. CORE_UTILIZATION), so
# the schema is rebuilt per design and every field description shows the
# design's real baseline. For the geometry / density knobs listed in
# WINDOWED_PARAMS the numeric bounds are additionally intersected with a
# ±DESIGN_WINDOW band around the design's own value -- a calibration aid, not
# a change of the action space: the yaml range remains the action space, and
# `disable_anchor` (CLI: --no-design-anchor) removes the band. Repair, CTS
# and routing knobs always keep their full yaml range.
DESIGN_WINDOW = 0.5
WINDOWED_PARAMS = frozenset({
    "CORE_UTILIZATION", "CORE_ASPECT_RATIO", "CORE_MARGIN",
    "PLACE_DENSITY_LB_ADDON",
})


def _field(p: ParamSpec, design_default=None, window: bool = True):
    """Pydantic field for one param. When the design's own config.mk overrides
    the yaml's generic default, the schema itself carries the design's
    calibration (agents follow the schema text more reliably than a
    prompt-level note):
      - the description's 'default=' becomes the design's real value;
      - for the geometry/density knobs in WINDOWED_PARAMS, ge/le are
        intersected with a ±DESIGN_WINDOW band around that value.
    Every other param keeps the yaml default text + full yaml range."""
    kwargs: dict[str, Any] = {"default": None}
    lo, hi = p.min, p.max
    if design_default is not None:
        kwargs["description"] = (
            f"{p.note or ''} (default={design_default} -- THIS design's own "
            f"config.mk baseline; the generic default {p.default} does NOT "
            "apply to this design)"
        ).strip()
        if window and p.name in WINDOWED_PARAMS and p.type in ("int", "float") \
                and isinstance(design_default, (int, float)) \
                and not isinstance(design_default, bool) and design_default > 0:
            wlo = design_default * (1 - DESIGN_WINDOW)
            whi = design_default * (1 + DESIGN_WINDOW)
            if p.type == "int":
                wlo, whi = int(round(wlo)), int(round(whi))
            else:
                wlo, whi = round(wlo, 4), round(whi, 4)
            lo = wlo if lo is None else max(lo, wlo)
            hi = whi if hi is None else min(hi, whi)
    else:
        kwargs["description"] = f"{p.note or ''} (default={p.default})".strip()
    if p.type in ("int", "float") and lo is not None and hi is not None:
        kwargs["ge"] = lo
        kwargs["le"] = hi
    return Field(**kwargs)


def build_propose_tool(
    stage: str,
    space: SearchSpace,
    tiers: tuple = (1,),
    design_overrides: dict[str, str] | None = None,
    window: bool = True,
):
    """A StructuredTool whose sole purpose is to let the agent emit a typed,
    bounds-validated proposal. Python reads the call args back out of the
    agent trajectory (see propose() below) -- the tool body itself does no
    real work. `design_overrides` (raw config.mk export map, see
    search_space.read_design_overrides) rebuilds the schema per design;
    window=False keeps the per-design annotations but drops the
    ±DESIGN_WINDOW band (plain yaml ranges)."""
    from langchain_core.tools import StructuredTool

    design_overrides = design_overrides or {}
    params = space.stage_params(stage, tiers=tiers)
    fields = {}
    for p in params:
        design_default = None
        if p.env_key in design_overrides:
            design_default = _coerce(p, design_overrides[p.env_key])
        fields[p.name] = (Optional[_py_type(p)], _field(p, design_default, window))
    fields[CONCLUSION_FIELD] = (Optional[str], Field(
        default=None,
        description="one-sentence conclusion of your reasoning for this "
                    "proposal; recorded with the node as cross-iteration "
                    "experience for later iterations"))
    ProposalModel = create_model(f"{stage.capitalize()}Proposal", **fields)

    def _propose(**kwargs: Any) -> str:
        set_values = {k: v for k, v in kwargs.items()
                      if v is not None and k != CONCLUSION_FIELD}
        return f"Recorded proposal for stage '{stage}': {set_values}"

    return StructuredTool.from_function(
        func=_propose,
        name=PROPOSE_TOOL_NAME,
        description=(
            f"Submit a parameter proposal for the {stage} stage of the PD "
            "flow. Only set the params you want to change from default; "
            "leave the rest unset (they keep their current value: the "
            "inherited configuration, or the ORFS/config.mk default at the root)."
        ),
        args_schema=ProposalModel,
    )


def design_bounds(
    stage: str,
    space: SearchSpace,
    design_overrides: dict[str, str] | None = None,
    tiers: tuple = (1,),
    window: bool = True,
) -> dict[str, tuple[float, float]]:
    """The effective numeric bounds each param gets in the propose schema
    (the yaml range; for WINDOWED_PARAMS intersected with the per-design
    band when the design overrides the default)."""
    design_overrides = design_overrides or {}
    out: dict[str, tuple[float, float]] = {}
    for p in space.stage_params(stage, tiers=tiers):
        if p.type not in ("int", "float"):
            continue
        lo, hi = p.min, p.max
        dd = _coerce(p, design_overrides[p.env_key]) if p.env_key in design_overrides else None
        if window and p.name in WINDOWED_PARAMS and isinstance(dd, (int, float)) \
                and not isinstance(dd, bool) and dd > 0:
            wlo, whi = dd * (1 - DESIGN_WINDOW), dd * (1 + DESIGN_WINDOW)
            lo = wlo if lo is None else max(lo, wlo)
            hi = whi if hi is None else min(hi, whi)
        if lo is not None and hi is not None:
            out[p.name] = (float(lo), float(hi))
    return out



def propose(
    *,
    stage: str,
    model: Any,
    space: SearchSpace,
    system_prompt: str,
    context: str,
    tiers: tuple = (1,),
    design_overrides: dict[str, str] | None = None,
    extra_tools: list | None = None,
) -> dict[str, Any]:
    """Run one agent turn for `stage`. Returns:
      proposal  -- only the params the agent explicitly set
      messages  -- full agent trajectory (for logging)
    Python calls this, then hands `proposal` to SearchSpace.compose_env(stage, proposal)
    and ORFSRunner.run_stage(stage=..., env=composed, ...).

    Deliberately does NOT fill unset params with search_space's generic
    (design-agnostic) defaults before composing -- that would silently
    override each design's own config.mk defaults on the `make` command line
    (e.g. CORE_UTILIZATION: yaml default is 40/gcd, but aes's config.mk sets
    20, jpeg's sets 50). Leaving a param out of `proposal` means exactly what
    the tool description promises: keep the current value (the ORFS/config.mk
    default when nothing was inherited), for whichever design is being run.
    """
    from deepagents import create_deep_agent

    propose_tool = build_propose_tool(
        stage, space, tiers=tiers, design_overrides=design_overrides
    )
    agent = create_deep_agent(
        model=model,
        tools=[propose_tool, *(extra_tools or [])],
        system_prompt=system_prompt,
    )
    result = agent.invoke({"messages": [{"role": "user", "content": context}]})
    messages = result["messages"]

    proposal: dict[str, Any] = {}
    conclusion: str | None = None
    for msg in messages:
        for call in getattr(msg, "tool_calls", None) or []:
            if call["name"] == PROPOSE_TOOL_NAME:
                proposal = {k: v for k, v in call["args"].items()
                            if v is not None and k != CONCLUSION_FIELD}
                conclusion = call["args"].get(CONCLUSION_FIELD) or conclusion

    return {"proposal": proposal, "conclusion": conclusion, "messages": messages}
