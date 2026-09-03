"""CTS action surface.

Tier-1 knobs (both packaged spaces):

- ``CTS_CLUSTER_SIZE`` / ``CTS_CLUSTER_DIAMETER`` -- clock-tree topology:
  how many sinks share a buffer and how far apart they may sit;
- ``SETUP_SLACK_MARGIN`` / ``TNS_END_PERCENT`` -- the post-CTS repair
  pass: how far past zero slack to over-fix and how deep into the TNS
  tail to work.

The repair knobs also exist at floorplan and routing with independent
values; ORFS env vars are global per ``make`` call, which is exactly why
execution is staged (one ``make`` per stage carrying only that stage's
parameters -- see flow/orfs.py STAGE_GROUPS).
"""
from __future__ import annotations

from typing import Any

from .. import base
from ....search.search_space import ParamSpec, SearchSpace

STAGE = "cts"

TOPOLOGY_KNOBS = ("CTS_CLUSTER_SIZE", "CTS_CLUSTER_DIAMETER")
REPAIR_KNOBS = ("SETUP_SLACK_MARGIN", "TNS_END_PERCENT")


def param_specs(space: SearchSpace, tiers: tuple = (1,)) -> list[ParamSpec]:
    return space.stage_params(STAGE, tiers)


def defaults(space: SearchSpace, tiers: tuple = (1,)) -> dict[str, Any]:
    return space.defaults(STAGE, tiers)


def validate(space: SearchSpace, proposal: dict[str, Any],
             tiers: tuple = (1,)) -> tuple[dict[str, Any], list[str]]:
    return base.validate_proposal(space, STAGE, proposal, tiers)


def compose_env(space: SearchSpace, accepted: dict[str, Any]) -> dict[str, str]:
    return space.compose_env(STAGE, accepted)


def proposal_kind(accepted: dict[str, Any]) -> str:
    """Classify a CTS proposal: 'topology' (tree structure), 'repair'
    (post-CTS fixing), or 'mixed'. Topology moves change what the repair
    pass sees, so mixed proposals are harder to attribute."""
    topo = any(k in accepted for k in TOPOLOGY_KNOBS)
    repair = any(k in accepted for k in REPAIR_KNOBS)
    if topo and repair:
        return "mixed"
    return "topology" if topo else "repair" if repair else "none"
