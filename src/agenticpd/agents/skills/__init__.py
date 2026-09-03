"""Stage skills: the agent-facing capability layer, one package per PD stage.

A *skill* bundles everything an agent needs to operate one flow stage:

- ``SKILL.md`` -- the skill card: role, knobs, operating notes, and the
  diagnostics the stage can emit (can be appended to a stage prompt);
- ``actions.py`` -- the typed action surface: parameter specs, defaults,
  proposal validation, env composition for the staged runner, plus
  stage-specific helpers (risk notes, proposal classification);
- ``observe.py`` -- the structured observation surface: stage metrics
  extracted from ORFS metadata plus rule-based diagnostics.

Skills are framework-agnostic: they expose the same search-space, env
composition and ORFS-metadata surfaces the bundled deepagents harness
(``stage_agent.py``/``deep_tree.py``) is built on, so any agent framework
can drive a stage directly::

    from agenticpd.agents.skills import get_skill
    from agenticpd.search.search_space import SearchSpace

    skill = get_skill("floorplan")
    space = SearchSpace()                       # packaged sky130hd space
    schema = skill.param_specs(space)           # typed action schema
    ok, errs = skill.validate(space, {"CORE_UTILIZATION": 45})
    env = skill.compose_env(space, ok)          # -> ORFS make env vars
    obs = skill.observe(metadata)               # -> StageObservation
    obs.to_context()                            # -> compact dict for the LLM
"""
from __future__ import annotations

from .base import (  # noqa: F401
    BLOCKER, INFO, WARN,
    Diagnostic, StageObservation, StageSkill, delta, validate_proposal,
)
from .cts import SKILL as CTS_SKILL
from .floorplan import SKILL as FLOORPLAN_SKILL
from .placement import SKILL as PLACEMENT_SKILL
from .routing import SKILL as ROUTING_SKILL

# In pipeline order; keys match flow/orfs.py STAGE_ORDER.
STAGE_SKILLS: dict[str, StageSkill] = {
    s.stage: s for s in (FLOORPLAN_SKILL, PLACEMENT_SKILL, CTS_SKILL, ROUTING_SKILL)
}


def get_skill(stage: str) -> StageSkill:
    """Look up one stage's skill; raises KeyError with the valid names."""
    try:
        return STAGE_SKILLS[stage]
    except KeyError:
        raise KeyError(
            f"unknown stage '{stage}'; expected one of {list(STAGE_SKILLS)}"
        ) from None
