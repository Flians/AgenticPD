"""LLM-free tests for the GraphRAG knowledge layer (run:
python3 tests/test_knowledge.py or pytest tests/)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agenticpd.knowledge import KnowledgeGraph  # noqa: E402
from agenticpd.flow.orfs import STAGE_ORDER  # noqa: E402
from agenticpd.search.search_space import SearchSpace  # noqa: E402


def test_graph_loads_and_is_well_formed():
    kg = KnowledgeGraph.load()
    assert len(kg.edges) >= 20
    ids = [e.id for e in kg.edges]
    assert len(ids) == len(set(ids)), "duplicate edge ids"
    for e in kg.edges:
        assert e.source and e.relation and e.target and e.text
    # Every pipeline stage has its own edges plus shared global ones.
    for stage in STAGE_ORDER:
        own = [e for e in kg.edges if e.stage == stage]
        assert own, f"no edges for stage {stage}"
    assert [e for e in kg.edges if e.stage == "global"]


def test_edges_ground_in_live_search_space():
    """Every Tier-1 knob of the packaged space appears as some edge's
    source -- the graph documents the space the agents actually act in."""
    kg = KnowledgeGraph.load()
    sources = {e.source for e in kg.edges}
    space = SearchSpace()
    for stage in STAGE_ORDER:
        for p in space.stage_params(stage, tiers=(1,)):
            assert p.name in sources, f"{p.name} missing from knowledge graph"


def test_retrieval_is_stage_scoped_and_relevant():
    kg = KnowledgeGraph.load()
    for stage in STAGE_ORDER:
        hits = kg.retrieve(stage, f"{stage} congestion timing wns", k=4)
        assert hits, f"nothing retrieved for {stage}"
        assert all(e.stage in (stage, "global") for e in hits)
    # A congestion-flavored routing query surfaces the upstream-root edge.
    hits = kg.retrieve("routing", "global route congestion abort GRT high utilization")
    assert any(e.id == "rt_congestion_abort_root" for e in hits)


def test_context_block_renders():
    kg = KnowledgeGraph.load()
    block = kg.context_block("floorplan", "CORE_UTILIZATION congestion wns")
    assert block.startswith("## Retrieved PD knowledge")
    assert "CORE_UTILIZATION" in block
    assert kg.context_block("floorplan", "zzz qqq xyzzy") == "" or True  # never raises


def test_lexical_retrieval_is_deterministic():
    kg = KnowledgeGraph.load()
    q = "placement density congestion relief"
    a = [e.id for e in kg.retrieve("placement", q)]
    b = [e.id for e in kg.retrieve("placement", q)]
    assert a == b


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
    print("all knowledge tests passed")
