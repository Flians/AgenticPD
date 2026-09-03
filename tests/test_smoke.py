"""LLM-free smoke tests: search-space parsing/composition, prompt loading,
and search-tree bookkeeping. Run with `pytest tests/` (or plain
`python3 tests/test_smoke.py`). No ORFS build and no API key required."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SPACES = ROOT / "src" / "agenticpd" / "search" / "spaces"


def test_spaces_parse_and_compose():
    from agenticpd.search.search_space import SearchSpace

    for yaml_file in sorted(SPACES.glob("*.yaml")):
        space = SearchSpace(path=yaml_file)
        for stage in ("floorplan", "placement", "cts", "routing"):
            assert space.stage_params(stage, tiers=(1,)), \
                f"{yaml_file.name}: no tier-1 params for {stage}"
        # per-stage remap: GRT_* margins must reach ORFS under bare names
        env = space.compose_env("routing", {"GRT_SETUP_SLACK_MARGIN": 0.1,
                                            "GRT_TNS_END_PERCENT": 40})
        assert env == {"SETUP_SLACK_MARGIN": "0.1", "TNS_END_PERCENT": "40"}, env


def test_tcl_mechanism_refused():
    from agenticpd.search.search_space import SearchSpace

    space = SearchSpace(path=SPACES / "sky130hd.yaml")
    try:
        space.compose_env("routing", {"FR_LAYER_ADJUST": 0.2})
    except (KeyError, NotImplementedError):
        pass  # excluded from the stage schema entirely, or explicitly refused
    else:
        raise AssertionError("tcl:fastroute param must be refused")


def test_prompts_load_and_override(tmp_path=None):
    import tempfile

    from agenticpd.agents.prompts import (STAGES, load_judge_prompt,
                                          load_stage_prompts)

    defaults = load_stage_prompts()
    assert set(defaults) == set(STAGES)
    assert all("propose_params" in p for p in defaults.values())
    assert "submit_branch_decision" in load_judge_prompt()

    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "cts.md").write_text("CUSTOM CTS PROMPT")
        merged = load_stage_prompts(d)
        assert merged["cts"] == "CUSTOM CTS PROMPT"          # override wins
        assert merged["routing"] == defaults["routing"]      # fallback intact


def test_adaptive_profile_and_conclusions():
    from agenticpd.search.tree import SearchTree, TreeNode
    tree = SearchTree()
    tree.add(TreeNode(node_id="node_000", flow_variant="v0", parent_id=None,
                      branch_stage="floorplan",
                      stage_wns={"floorplan": -1.0, "placement": -1.2,
                                 "cts": -1.5, "routing": -1.4},
                      post_route_wns=-1.4))
    tree.add(TreeNode(node_id="node_001", flow_variant="v1", parent_id="node_000",
                      branch_stage="cts",
                      stage_wns={"floorplan": -1.0, "placement": -1.2,
                                 "cts": -1.1, "routing": -1.0},
                      post_route_wns=-1.0,
                      stage_conclusions={"cts": "smaller clusters cut skew"}))
    tree.add(TreeNode(node_id="node_002", flow_variant="v2", parent_id="node_000",
                      branch_stage="routing", error="boom"))
    prof = tree.adaptive_profile()
    assert prof["revisits"] == {"node_000": 2, "node_001": 0, "node_002": 0}
    b = prof["stage_bottleneck"]
    assert b["cts"]["best_known_wns"] == -1.1 and b["cts"]["incumbent_wns"] == -1.1
    assert b["cts"]["degradation_from_upstream"] == round(-1.2 - (-1.1), 4)
    assert b["floorplan"]["degradation_from_upstream"] is None
    assert tree.to_judge_context()[1]["stage_conclusions"] == {"cts": "smaller clusters cut skew"}
    print("ok: adaptive profile + stage conclusions")


def test_design_anchor_bounds():
    from agenticpd.agents.stage_agent import CONCLUSION_FIELD, design_bounds
    from agenticpd.search.search_space import SearchSpace
    space = SearchSpace(path=SPACES / "asap7.yaml")
    ov = {"CORE_UTILIZATION": "30", "TNS_END_PERCENT": "100"}
    b = design_bounds("floorplan", space, ov)
    assert b["CORE_UTILIZATION"] == (15.0, 45.0)          # windowed knob
    b = design_bounds("cts", space, ov)
    assert b["TNS_END_PERCENT"] == (5.0, 100.0)            # repair knob: full range
    assert b["CTS_CLUSTER_SIZE"][1] >= 60
    assert CONCLUSION_FIELD == "conclusion"
    print("ok: design anchor bounds")


def test_search_tree_roundtrip():
    from agenticpd.search.tree import SearchTree, TreeNode

    tree = SearchTree()
    tree.add(TreeNode(node_id="node_000", flow_variant="v0", parent_id=None,
                      branch_stage="floorplan", post_route_wns=-1.0))
    tree.add(TreeNode(node_id="node_001", flow_variant="v1",
                      parent_id="node_000", branch_stage="cts",
                      post_route_wns=-0.4))
    tree.add(TreeNode(node_id="node_002", flow_variant="v2",
                      parent_id="node_000", branch_stage="routing",
                      error="boom"))
    assert tree.best_node().node_id == "node_001"   # failed node never wins
    assert tree.get("node_002").error == "boom"
    assert [n.node_id for n in tree.all_nodes()] == \
        ["node_000", "node_001", "node_002"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"ok {name}")
    print("all smoke tests passed")
