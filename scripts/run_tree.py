"""Run one AgenticPD tree-search session.

The Judge Agent + 4 Stage Agents architecture (stage-level branching, Bef(s)
checkpoint reuse) expressed in the deepagents framework — see
src/agenticpd/agents/deep_tree.py. Node 0 is always the untouched
ORFS-default baseline.

Backbones are served through one OpenAI-compatible endpoint (DashScope:
deepseek-v3.2 / qwen3.5 / kimi-k2.5; export DASHSCOPE_API_KEY):

    python3 scripts/run_tree.py <design> <design_config> <session_name> \\
        --backbone deepseek-v3.2 [--platform sky130hd] [--iters 20]

The default prompts (src/agenticpd/agents/prompts/*.md) are generic and work
out of the box; pass --prompts-dir / --knowledge-file to supply your own
tuned prompts and per-design knowledge (see README, "Configuring the agents").

Session naming convention: <design>_<pdk>_tree_s<n>, where n is the
repetition index (the backend is deterministic; repetitions differ only in
LLM sampling).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ORFS_ROOT = ROOT / "third_party" / "OpenROAD-flow-scripts" / "flow"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("design")
    ap.add_argument("design_config")
    ap.add_argument("session_name")
    ap.add_argument("--iters", type=int, default=20,
                    help="total number of tree nodes, INCLUDING the initial "
                         "ORFS-default baseline node (default 20 = 1 baseline "
                         "+ 19 search iterations)")
    ap.add_argument("--backbone", default="deepseek-v3.2",
                    choices=["deepseek-v3.2", "qwen3.5", "kimi-k2.5"],
                    help="LLM backbone, served via DashScope")
    ap.add_argument("--platform", default="sky130hd")
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--orfs-root", type=Path, default=ORFS_ROOT,
                    help="path to the ORFS flow/ directory (default: the "
                         "third_party submodule)")
    ap.add_argument("--search-space", type=Path, default=None,
                    help="search-space YAML (default: the packaged "
                         "search/spaces/<platform>.yaml)")
    ap.add_argument("--no-design-anchor", action="store_true",
                    help="build the stage agents' proposal schema with the "
                         "full yaml ranges only, without the per-design "
                         "calibration band around the design's config.mk "
                         "values for the geometry/density knobs (see README, "
                         "'Search spaces')")
    ap.add_argument("--prompts-dir", type=Path, default=None,
                    help="directory of prompt overrides (floorplan.md, "
                         "placement.md, cts.md, routing.md, judge.md); "
                         "missing files fall back to the packaged defaults")
    ap.add_argument("--knowledge-file", type=Path, default=None,
                    help="plain-text design/PDK knowledge appended to every "
                         "stage agent's context")
    ap.add_argument("--knowledge-graph", type=Path, default=None,
                    help="knowledge-graph yaml for GraphRAG retrieval into "
                         "each stage agent's context (default: the packaged "
                         "documentation-grounded graph)")
    ap.add_argument("--no-knowledge-graph", action="store_true",
                    help="disable GraphRAG retrieval entirely")
    ap.add_argument("--kg-embedder", default="lexical",
                    help="retrieval embedder: 'lexical' (default, no extra "
                         "deps) or a sentence-transformers model name, e.g. "
                         "BAAI/bge-large-en-v1.5")
    ap.add_argument("--resume", action="store_true",
                    help="continue from existing node_*/node.json records")
    ap.add_argument("--dr-every-node", action="store_true",
                    help="stricter (and far slower) mode: run detailed "
                         "routing + signoff on EVERY node and use the "
                         "post-DR WNS as the in-search objective. Default is "
                         "the paper's protocol: rank candidates at global "
                         "route, then detailed-route the final incumbent "
                         "once and report its post-DR WNS.")
    ap.add_argument("--heuristic-judge", action="store_true",
                    help="ABLATION: replace the LLM Judge with a "
                         "deterministic max-bottleneck heuristic (branch from "
                         "best node; restart at the stage with the largest WNS "
                         "degradation vs upstream). Stage agents unchanged.")
    ap.add_argument("--branch-fatigue", action="store_true",
                    help="OPT-IN prompt-level Judge guidance to avoid "
                         "re-probing a stage/dimension that regressed "
                         "repeatedly. OFF by default.")
    args = ap.parse_args()

    from agenticpd.agents.deep_tree import run_tree_session
    from agenticpd.agents.prompts import load_judge_prompt, load_stage_prompts
    from agenticpd.model import build_dashscope_model
    from agenticpd.search.search_space import SearchSpace

    session_dir = ROOT / "workspace" / "sessions" / args.session_name
    model = build_dashscope_model(args.backbone, temperature=args.temperature)

    if args.search_space:
        space = SearchSpace(path=args.search_space)
    else:
        packaged = (ROOT / "src" / "agenticpd" / "search" / "spaces"
                    / f"{args.platform}.yaml")
        if not packaged.exists():
            sys.exit(f"no packaged search space for platform "
                     f"'{args.platform}' ({packaged} missing) -- pass "
                     f"--search-space <yaml>")
        space = SearchSpace(path=packaged)
    stage_prompts = None
    judge_prompt = None
    if args.prompts_dir:
        stage_prompts = load_stage_prompts(args.prompts_dir)
        judge_prompt = load_judge_prompt(args.prompts_dir)
    design_knowledge = (args.knowledge_file.read_text()
                        if args.knowledge_file else "")
    knowledge = None
    if not args.no_knowledge_graph:
        from agenticpd.knowledge import DEFAULT_GRAPH_PATH, KnowledgeGraph
        knowledge = KnowledgeGraph.load(
            args.knowledge_graph or DEFAULT_GRAPH_PATH, embedder=args.kg_embedder)

    grt_only = not args.dr_every_node

    t0 = time.monotonic()
    summary = run_tree_session(
        session_name=args.session_name,
        design=args.design,
        design_config=args.design_config,
        platform=args.platform,
        orfs_root=args.orfs_root,
        session_dir=session_dir,
        model=model,
        backbone=args.backbone,
        num_iterations=args.iters,
        resume=args.resume,
        grt_only=grt_only,
        space=space,
        stage_prompts=stage_prompts,
        judge_prompt=judge_prompt,
        design_knowledge=design_knowledge,
        knowledge=knowledge,
        disable_anchor=args.no_design_anchor,
        branch_fatigue=args.branch_fatigue,
        heuristic_judge=args.heuristic_judge,
    )
    mins = (time.monotonic() - t0) / 60
    if grt_only:
        print(f"\n[{args.session_name}] finished in {mins:.1f} min -- "
              f"incumbent {summary['best_node']}: search (GR) WNS = "
              f"{summary['best_search_wns']}, final post-DR WNS = "
              f"{summary['best_post_route_wns']}, "
              f"{summary['num_failed']} failed nodes")
    else:
        print(f"\n[{args.session_name}] finished in {mins:.1f} min -- "
              f"best post-route WNS = {summary['best_post_route_wns']} "
              f"({summary['best_node']}), {summary['num_failed']} failed nodes")


if __name__ == "__main__":
    main()
