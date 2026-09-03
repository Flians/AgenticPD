"""LLM-free tests for the stage-skill layer (run: pytest tests/ or
python3 tests/test_skills.py).

Keeps the skills honest: every registered skill must load its card, agree
with the packaged search spaces on its action surface, reject out-of-space
proposals, and produce a well-formed observation from ORFS-shaped metadata.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agenticpd.agents.skills import (  # noqa: E402
    BLOCKER, STAGE_SKILLS, StageObservation, get_skill,
)
from agenticpd.flow.orfs import STAGE_ORDER  # noqa: E402
from agenticpd.search.search_space import SearchSpace  # noqa: E402

SPACES_DIR = Path(__file__).resolve().parents[1] / "src/agenticpd/search/spaces"

# Key shapes taken from real ORFS metadata.json files (see observe.py per
# stage); values are synthetic.
SAMPLE_METADATA = {
    "floorplan__timing__setup__ws": -6.878,
    "floorplan__timing__setup__tns": -1200.0,
    "floorplan__timing__hold__ws": 0.444,
    "floorplan__design__instance__utilization": 0.86,
    "floorplan__design__instance__count": 12787,
    "floorplan__flow__errors__count": 0,
    "detailedplace__timing__setup__ws": -2.199,
    "detailedplace__timing__setup__tns": -156.3,
    "detailedplace__route__wirelength__estimated": 512345.0,
    "cts__timing__setup__ws": -0.561,
    "cts__timing__setup__tns": -9.5,
    "cts__clock__skew__setup": 1.702,
    "cts__design__instance__count": 20000,
    "cts__design__instance__count__hold_buffer": 1500,
    "globalroute__timing__setup__ws": -0.5007,
    "detailedroute__route__drc_errors": 7,
    "detailedroute__route__drc_errors__iter:0": 5000,
    "detailedroute__route__drc_errors__iter:1": 7,
    "detailedroute__route__drc_errors__iter:2": 7,
    "detailedroute__route__drc_errors__iter:3": 7,
    "finish__timing__setup__ws": -0.5238,
}


def test_registry_matches_pipeline():
    assert tuple(STAGE_SKILLS) == STAGE_ORDER
    for stage, skill in STAGE_SKILLS.items():
        assert skill.stage == stage
        card = skill.card()
        assert card.startswith(f"# Skill: {stage}")


def test_action_surface_agrees_with_packaged_spaces():
    for yaml_path in sorted(SPACES_DIR.glob("*.yaml")):
        space = SearchSpace(yaml_path)
        for skill in STAGE_SKILLS.values():
            specs = skill.param_specs(space)
            assert specs, f"{skill.stage} has no Tier-1 knobs in {yaml_path.name}"
            # The card's action row must name every live knob.
            card = skill.card()
            for p in specs:
                assert p.name in card, f"{p.name} missing from {skill.stage} card"
            # Defaults must validate against their own space.
            ok, errs = skill.validate(space, skill.defaults(space))
            assert not errs and set(ok) == {p.name for p in specs}


def test_validation_rejects_out_of_space():
    space = SearchSpace(SPACES_DIR / "sky130hd.yaml")
    fp = get_skill("floorplan")
    ok, errs = fp.validate(space, {
        "CORE_UTILIZATION": 10_000,        # out of bounds
        "PLACE_DENSITY_LB_ADDON": 0.1,     # wrong stage
        "NOT_A_KNOB": 1,                   # unknown
    })
    assert not ok and len(errs) == 3


def test_observations_from_orfs_shaped_metadata():
    for skill in STAGE_SKILLS.values():
        obs = skill.observe(SAMPLE_METADATA)
        assert isinstance(obs, StageObservation) and obs.stage == skill.stage
        ctx = obs.to_context()
        assert None not in ctx["metrics"].values()
    # Stage-specific rules fire on the synthetic values above.
    fp_codes = [d.code for d in get_skill("floorplan").observe(SAMPLE_METADATA).diagnostics]
    assert "FP_UTIL_HIGH" in fp_codes
    cts_codes = [d.code for d in get_skill("cts").observe(SAMPLE_METADATA).diagnostics]
    assert "CTS_HOLD_BUFFER_BLOAT" in cts_codes
    rt = get_skill("routing").observe(SAMPLE_METADATA)
    rt_codes = [d.code for d in rt.diagnostics]
    assert "RT_DRC_UNRESOLVED" in rt_codes and "RT_DRC_STALLED" in rt_codes
    assert rt.blocking()


def test_missing_stage_metadata_is_a_blocker():
    for skill in STAGE_SKILLS.values():
        obs = skill.observe({})
        assert obs.blocking(), f"{skill.stage} should block on empty metadata"
        assert all(d.severity == BLOCKER for d in obs.diagnostics)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
    print("all skill tests passed")
