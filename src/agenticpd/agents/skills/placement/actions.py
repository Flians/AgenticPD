"""Placement action surface.

Tier-1 knobs (both packaged spaces):

- ``PLACE_DENSITY_LB_ADDON`` -- headroom above the density lower bound;
  the primary congestion-vs-wirelength trade;
- ``GPL_TIMING_DRIVEN`` -- global placement's timing-driven mode;
- ``CELL_PAD_IN_SITES_GLOBAL_PLACEMENT`` -- artificial cell padding, a
  congestion valve paid in effective utilization;
- ``SLEW_MARGIN`` -- over-fixing margin for the resizer's slew repair.
"""
from __future__ import annotations

from typing import Any

from .. import base
from ....search.search_space import ParamSpec, SearchSpace

STAGE = "placement"

# Knobs that trade congestion against packing; grouped so agents (and the
# tests) can reason about them as one lever.
CONGESTION_KNOBS = ("PLACE_DENSITY_LB_ADDON", "CELL_PAD_IN_SITES_GLOBAL_PLACEMENT")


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
    """Placement-specific risk note: raising density headroom and cell
    padding together compounds -- both consume the same placement slack."""
    moved = [k for k in CONGESTION_KNOBS if k in accepted]
    if len(moved) < 2:
        return None
    ups = []
    for name in moved:
        spec = next((p for p in space.stage_params(STAGE) if p.name == name), None)
        try:
            if spec is not None and float(accepted[name]) > float(spec.default):
                ups.append(name)
        except (TypeError, ValueError):
            continue
    if len(ups) == 2:
        return (f"{ups[0]} and {ups[1]} both increased in one proposal: they "
                "compound on the same placement slack; move one at a time to "
                "keep the effect attributable")
    return None
