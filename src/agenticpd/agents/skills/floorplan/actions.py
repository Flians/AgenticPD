"""Floorplan action surface.

The knobs this skill exposes (Tier-1, both packaged spaces) shape the die
before anything is placed:

- ``CORE_UTILIZATION`` -- sets die size; the single highest-leverage and
  highest-risk knob in the space (too high starves the router downstream);
- ``CORE_ASPECT_RATIO`` / ``CORE_MARGIN`` -- reshape the core and its
  peripheral routing room.

All proposals go through :func:`validate` (typed, bounds-checked) before
:func:`compose_env` can turn them into ORFS make variables -- the agent has
no path to an out-of-space configuration.
"""
from __future__ import annotations

from typing import Any

from .. import base
from ....search.search_space import ParamSpec, SearchSpace

STAGE = "floorplan"

# The stage's high-leverage knob; used by prompts and by proposal_risk().
PRIMARY_KNOB = "CORE_UTILIZATION"


def param_specs(space: SearchSpace, tiers: tuple = (1,)) -> list[ParamSpec]:
    return space.stage_params(STAGE, tiers)


def defaults(space: SearchSpace, tiers: tuple = (1,)) -> dict[str, Any]:
    return space.defaults(STAGE, tiers)


def validate(space: SearchSpace, proposal: dict[str, Any],
             tiers: tuple = (1,)) -> tuple[dict[str, Any], list[str]]:
    return base.validate_proposal(space, STAGE, proposal, tiers)


def compose_env(space: SearchSpace, accepted: dict[str, Any]) -> dict[str, str]:
    return space.compose_env(STAGE, accepted)


def proposal_risk(space: SearchSpace, accepted: dict[str, Any]) -> str | None:
    """Floorplan-specific risk note for an accepted proposal: a large
    single-step utilization move is the observed way to push a branch into
    unrecoverable congestion. Returns a warning string or None."""
    if PRIMARY_KNOB not in accepted:
        return None
    spec = next((p for p in space.stage_params(STAGE) if p.name == PRIMARY_KNOB), None)
    if spec is None or spec.default is None:
        return None
    try:
        step = abs(float(accepted[PRIMARY_KNOB]) - float(spec.default))
        span = float(spec.max) - float(spec.min)
    except (TypeError, ValueError):
        return None
    if span > 0 and step / span > 0.5:
        return (f"{PRIMARY_KNOB} moves {step:g} from default in one step "
                f"(>{50}% of its range); prefer smaller moves -- congestion "
                "failures at this stage cost the whole downstream branch")
    return None
