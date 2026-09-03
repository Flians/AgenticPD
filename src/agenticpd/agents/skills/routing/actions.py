"""Routing action surface.

Tier-1 knobs (both packaged spaces):

- ``GRT_SETUP_SLACK_MARGIN`` / ``GRT_TNS_END_PERCENT`` -- the post-GR
  repair pass (the routing-stage instance of the staged repair knobs, cf.
  the CTS skill).

Routing is the last decision point: a branch here inherits every upstream
stage from its parent via checkpoint reuse (flow/checkpoint.py) and is the
cheapest branch in the tree. When routing knobs stop moving the objective,
the diagnosis (RT_DRC_STALLED, congestion aborts) usually points upstream
-- which is a Judge decision, not a routing-stage one.
"""
from __future__ import annotations

from typing import Any

from .. import base
from ....search.search_space import ParamSpec, SearchSpace

STAGE = "routing"


def param_specs(space: SearchSpace, tiers: tuple = (1,)) -> list[ParamSpec]:
    return space.stage_params(STAGE, tiers)


def defaults(space: SearchSpace, tiers: tuple = (1,)) -> dict[str, Any]:
    return space.defaults(STAGE, tiers)


def validate(space: SearchSpace, proposal: dict[str, Any],
             tiers: tuple = (1,)) -> tuple[dict[str, Any], list[str]]:
    return base.validate_proposal(space, STAGE, proposal, tiers)


def compose_env(space: SearchSpace, accepted: dict[str, Any]) -> dict[str, str]:
    return space.compose_env(STAGE, accepted)
