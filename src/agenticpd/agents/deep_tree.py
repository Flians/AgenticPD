"""AgenticPD tree search, rebuilt NATIVELY on the deepagents framework.

The architecture (Judge Agent + 4 Stage Agents + harness, stage-level
branching with Bef(s) checkpoint reuse) is expressed natively in the
deepagents framework:

  Judge  = create_deep_agent(model, tools=[submit_branch_decision,
                                           run_stage_and_observe],
                             system_prompt=..., subagents=[4 stage agents])
  Stage agents = deepagents SubAgents, each owning ONE structured
                 `propose_params` tool (schema-anchored, bounds-validated).

One tree node = ONE Judge trajectory: the Judge reads the search tree, commits
a branch decision, then for each stage from the branch point onward delegates
to that stage's subagent (framework `task` tool) and runs the stage through
the harness tool. Python's tool bodies keep ALL execution deterministic
(compose_env + ORFSRunner.run_stage -- the LLM never touches `make`), enforce
protocol order, and refuse out-of-order calls with corrective text.

Objective (default protocol): candidates are ranked by the routing-stage
WNS read after global route; detailed routing + signoff run once on the
final incumbent and its post-DR WNS is what gets reported. --dr-every-node
searches on the post-DR signoff WNS (6_report) of every node instead.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from ..flow.checkpoint import CheckpointManager
from ..flow.orfs import ORFSRunError, ORFSRunner, wns
from ..search.search_space import SearchSpace, read_design_overrides
from .prompts import STAGE_PROMPTS, load_judge_prompt
from .stage_agent import CONCLUSION_FIELD, PROPOSE_TOOL_NAME, build_propose_tool
from ..search.tree import STAGE_ORDER, SearchTree, TreeNode

JUDGE_SYSTEM_PROMPT = load_judge_prompt()

# Opt-in PROMPT-LEVEL guidance, appended to the Judge system prompt only when
# branch_fatigue=True. It gives the Judge a real signal (its own branch history
# + per-node WNS, already in the tree JSON) and asks it to DECIDE to diversify
# -- an agent decision, not a hardcoded veto. Off by default; not used for the
# results reported in the paper.
BRANCH_FATIGUE_NOTE = """

BRANCH-FATIGUE AWARENESS: before choosing where to branch, review the
branch_stage and resulting WNS of the recent nodes in the search tree. If the
last few nodes repeatedly branched the SAME stage/dimension without improving
the session best (e.g. several floorplan re-probes that all regressed), that
dimension is likely exhausted or noisy at the current operating point -- prefer
to branch a DIFFERENT stage that has not been recently exploited, or return to
the best node and attack a different bottleneck. This is your judgement call
based on the observed history, not a hard rule: if you have a specific,
well-motivated reason to re-probe the same dimension (a new value you have not
yet tried that your diagnosis predicts will help), you may still do so and
should state that reason in your rationale."""

STAGE_TASK_NOTE = """

You are invoked by the Judge Agent with a directive and the current
observations. Respond by calling propose_params EXACTLY ONCE with only the
parameters you want to change from the current configuration (leave others
unset) and fill its `conclusion` field with ONE short sentence stating your
reasoning conclusion for this proposal (it is recorded with the node and
shown to later iterations). Then reply with the same sentence."""


class _NodeState:
    """Mutable per-node registry shared by the harness tools (tool bodies run
    in-process, so proposals/decisions are captured here -- no trajectory
    parsing across the subagent nesting)."""

    def __init__(self) -> None:
        self.decision: dict[str, Any] | None = None
        self.proposals: dict[str, dict[str, Any] | None] = {s: None for s in STAGE_ORDER}
        self.stage_wns: dict[str, float | None] = {}
        self.stage_params: dict[str, dict[str, Any]] = {}
        self.stages_run: list[str] = []
        self.pending: list[str] = []          # stages still to run, in order
        self.error: str | None = None
        self.routing_wall_s: float | None = None
        self.conclusions: dict[str, str] = {}


class DecisionArgs(BaseModel):
    parent_node_id: str = Field(description="node_id of the tree node to branch from")
    branch_stage: Literal["floorplan", "placement", "cts", "routing"] = Field(
        description="first stage to re-run; every stage before it is inherited "
                    "from the parent node's cached results")
    rationale: str = Field(description="one-paragraph diagnosis: why this node & stage")
    floorplan_directive: Optional[str] = None
    placement_directive: Optional[str] = None
    cts_directive: Optional[str] = None
    routing_directive: Optional[str] = None


class RunStageArgs(BaseModel):
    stage: Literal["floorplan", "placement", "cts", "routing"] = Field(
        description="stage to execute now (must be the next pending stage)")


def _fmt_wns(v: float | None) -> str:
    return "n/a" if v is None else f"{v:+.4f} ns"


def build_node_tools(
    *,
    state: _NodeState,
    tree: SearchTree,
    runner: ORFSRunner,
    ckpt: CheckpointManager,
    space: SearchSpace,
    flow_variant: str,
    node_dir: Path,
    best_wns: float | None,
    objective_label: str = "routing-stage WNS",
    watchdog: Any = None,
):
    """The Judge's two harness tools, closed over this node's state."""
    from langchain_core.tools import StructuredTool

    # mtime snapshot of the inherited stage files, taken right after
    # inherit_stages; checked after every make call (see checkpoint.py).
    inherit_guard: dict[str, dict[str, int]] = {"snap": {}}

    def _submit_decision(**kwargs: Any) -> str:
        if state.decision is not None:
            return "REFUSED: branch decision already submitted for this node."
        parent_id = kwargs["parent_node_id"]
        stage = kwargs["branch_stage"]
        if not tree.has(parent_id):
            known = [n.node_id for n in tree.all_nodes()]
            return f"REFUSED: unknown parent_node_id '{parent_id}'. Known nodes: {known}"
        parent = tree.get(parent_id)
        if parent.error is not None:
            return (f"REFUSED: parent node {parent_id} FAILED at "
                    f"'{parent.branch_stage}' -- its checkpoints are incomplete. "
                    "Branch from a successful node instead.")
        state.decision = dict(kwargs)
        # inherit Bef(s) from the parent's canonical variants
        inherited = ckpt.stages_before(stage)
        runner.clean(flow_variant)
        copied = ckpt.inherit_stages(
            stage_source_variant=parent.stage_source_variant,
            stages=inherited,
            to_variant=flow_variant,
        )
        inherit_guard["snap"] = ckpt.snapshot_mtimes(flow_variant, inherited)
        # cumulative params: start from the parent's
        state.stage_params = {s: dict(parent.stage_params.get(s, {})) for s in STAGE_ORDER}
        state.pending = STAGE_ORDER[STAGE_ORDER.index(stage):]
        return (
            f"Decision recorded. Branching from {parent_id} at '{stage}'. "
            f"Inherited cached stages: { {s: copied.get(s, 0) for s in inherited} } "
            f"(stage: files copied). Stages to run, in order: {state.pending}. "
            f"Now delegate to {stage}-agent, then call run_stage_and_observe('{stage}')."
        )

    def _run_stage(stage: str) -> str:
        if state.decision is None:
            return "REFUSED: submit_branch_decision first."
        if state.error is not None:
            return f"REFUSED: node already failed ({state.error}). Summarize and stop."
        if not state.pending or stage != state.pending[0]:
            return (f"REFUSED: next pending stage is "
                    f"'{state.pending[0] if state.pending else 'NONE (all done)'}', not '{stage}'.")
        if state.proposals[stage] is None:
            return (f"REFUSED: delegate to {stage}-agent first (its propose_params "
                    "call must be recorded before the stage can run).")
        merged = dict(state.stage_params.get(stage, {}))
        merged.update(state.proposals[stage])
        state.stage_params[stage] = merged
        env = space.compose_env(stage, merged)
        t0 = time.time()
        try:
            result = runner.run_stage(
                stage=stage,
                flow_variant=flow_variant,
                env=env,
                iteration_dir=node_dir,
                watchdog=watchdog if stage == "routing" else None,
            )
        except ORFSRunError as exc:
            state.error = f"{stage}: {exc}"
            state.stage_wns[stage] = None
            return (f"STAGE FAILED ({stage}) after {time.time()-t0:.0f}s: {exc}\n"
                    "Do not run further stages. Summarize the failure and stop.")
        rebuilt = ckpt.verify_inherited_unchanged(flow_variant, inherit_guard["snap"])
        if rebuilt:
            state.error = (
                f"{stage}: INHERITANCE VIOLATION -- make rebuilt inherited "
                f"upstream files ({', '.join(rebuilt[:6])}); the labeled config "
                "did not run. Node aborted."
            )
            state.stage_wns[stage] = None
            return (
                f"STAGE FAILED ({stage}): inheritance violation -- make silently "
                f"rebuilt inherited upstream results ({rebuilt[:6]}). This node's "
                "data would be mislabeled and has been discarded. Do not run "
                "further stages; summarize the failure and stop."
            )
        stage_wns = runner.stage_wns(result["metadata"], stage)
        state.stage_wns[stage] = stage_wns
        state.stages_run.append(stage)
        state.pending.pop(0)
        if stage == "routing":
            state.routing_wall_s = result.get("routing_wall_s")
        obs = [f"{stage} completed in {time.time()-t0:.0f}s. "
               f"Stage WNS = {_fmt_wns(stage_wns)}."]
        if stage == "routing":
            obs.append(f"OBJECTIVE ({objective_label}) = {_fmt_wns(stage_wns)}. "
                       f"Session best so far = {_fmt_wns(best_wns)}.")
        if state.pending:
            nxt = state.pending[0]
            obs.append(f"Next: delegate to {nxt}-agent, then run_stage_and_observe('{nxt}').")
        else:
            obs.append("All stages done. Give your 2-4 sentence node summary.")
        return " ".join(obs)

    decision_tool = StructuredTool.from_function(
        func=_submit_decision,
        name="submit_branch_decision",
        description=("Commit this node's branch decision (parent node, branch "
                     "stage, rationale, per-stage directives). Call exactly once, "
                     "BEFORE any delegation."),
        args_schema=DecisionArgs,
    )
    run_tool = StructuredTool.from_function(
        func=lambda stage: _run_stage(stage),
        name="run_stage_and_observe",
        description=("Execute the next pending pipeline stage through the "
                     "deterministic ORFS harness and return its results "
                     "(stage WNS; for routing, the objective value)."),
        args_schema=RunStageArgs,
    )
    return [decision_tool, run_tool]


def build_stage_subagents(
    *,
    state: _NodeState,
    space: SearchSpace,
    design_overrides: dict[str, str],
    stage_prompts: dict[str, str] | None = None,
    disable_anchor: bool = False,
    knowledge: Any = None,
    knowledge_query: str = "",
) -> list[dict[str, Any]]:
    """The 4 stage agents as deepagents SubAgents. Each owns one
    schema-anchored propose tool whose body records into the node state.

    stage_prompts overrides the default per-stage system prompts (see
    agents/prompts). disable_anchor=True builds the propose schema without
    the per-design ±window band on the geometry/density knobs (plain yaml
    ranges); the per-design default annotations are kept either way.

    knowledge (a knowledge.KnowledgeGraph) enables GraphRAG: per stage, the
    edges most similar to the current stage condition (knowledge_query +
    stage + its tunable knobs) are retrieved and appended to that stage
    agent's context as the K_s knowledge block."""
    from langchain_core.tools import StructuredTool

    stage_prompts = stage_prompts or STAGE_PROMPTS
    subagents = []
    for stage in STAGE_ORDER:
        base = build_propose_tool(stage, space, tiers=(1,),
                                  design_overrides=design_overrides,
                                  window=not disable_anchor)

        def _make_recorder(st: str):
            def _propose(**kwargs: Any) -> str:
                conclusion = kwargs.get(CONCLUSION_FIELD)
                if conclusion:
                    state.conclusions[st] = str(conclusion)
                set_values = {k: v for k, v in kwargs.items()
                              if v is not None and k != CONCLUSION_FIELD}
                state.proposals[st] = set_values
                return f"Recorded proposal for stage '{st}': {set_values or '(keep current config)'}"
            return _propose

        tool = StructuredTool.from_function(
            func=_make_recorder(stage),
            name=PROPOSE_TOOL_NAME,
            description=base.description,
            args_schema=base.args_schema,
        )
        sys_prompt = stage_prompts[stage] + STAGE_TASK_NOTE
        if knowledge is not None:
            knob_names = " ".join(p.name for p in space.stage_params(stage, tiers=(1,)))
            k_block = knowledge.context_block(
                stage, f"{knowledge_query} {stage} {knob_names}")
            if k_block:
                sys_prompt = sys_prompt + "\n\n" + k_block
        subagents.append({
            "name": f"{stage}-agent",
            "description": (f"Expert agent for the {stage} stage: reads the Judge's "
                            f"directive and observations, then proposes {stage} "
                            "parameters via its propose_params tool."),
            "system_prompt": sys_prompt,
            "tools": [tool],
        })
    return subagents


def _judge_user_message(
    *,
    design: str,
    platform: str,
    node_idx: int,
    num_iterations: int,
    tree: SearchTree,
    best_wns: float | None,
    space: SearchSpace,
    objective_label: str = "routing-stage WNS",
    design_knowledge: str = "",
) -> str:
    space_lines = []
    for stage in STAGE_ORDER:
        names = [p.name for p in space.stage_params(stage, tiers=(1,))]
        space_lines.append(f"  {stage}: {', '.join(names)}")
    knowledge_block = f"\n{design_knowledge}\n" if design_knowledge else ""
    return (
        f"Design: {design} on {platform}. Node {node_idx} of {num_iterations - 1} "
        f"(node 0 was the ORFS-default baseline).\n"
        f"Objective: maximize {objective_label}. Session best: {_fmt_wns(best_wns)}.\n"
        + knowledge_block +
        f"\nTunable parameters per stage:\n" + "\n".join(space_lines) + "\n\n"
        "ADAPTIVE PROFILE (Observation Tool): `revisits` = how many branches "
        "were already taken from each node; `stage_bottleneck` = per stage, "
        "the best WNS any node reached there, the incumbent's WNS there, "
        "their gap, and the incumbent's degradation from the upstream stage:\n"
        + json.dumps(tree.adaptive_profile(), indent=1, default=str)
        + "\n\nSEARCH TREE so far (JSON, one entry per node):\n"
        + json.dumps(tree.to_judge_context(), indent=1, default=str)
        + "\n\nFollow your protocol: diagnose, submit_branch_decision, then per "
        "re-run stage delegate to its subagent and run_stage_and_observe."
    )


def _run_baseline_node(
    *,
    runner: ORFSRunner,
    space: SearchSpace,
    flow_variant: str,
    node_dir: Path,
) -> tuple[dict[str, float | None], str | None, list[str]]:
    """Node 0: the design's ORFS defaults, no agent involvement (every
    method opens at the identical ORFS-default configuration)."""
    stage_wns: dict[str, float | None] = {}
    ran: list[str] = []
    runner.clean(flow_variant)
    for stage in STAGE_ORDER:
        try:
            result = runner.run_stage(
                stage=stage, flow_variant=flow_variant,
                env=space.compose_env(stage, {}), iteration_dir=node_dir,
            )
        except ORFSRunError as exc:
            stage_wns[stage] = None
            return stage_wns, f"{stage}: {exc}", ran
        stage_wns[stage] = runner.stage_wns(result["metadata"], stage)
        ran.append(stage)
    return stage_wns, None, ran


def _heuristic_decision(tree: SearchTree) -> dict[str, Any]:
    """HEURISTIC-JUDGE ablation: branch from the best-WNS
    node; restart at the stage with the largest WNS degradation vs its UPSTREAM
    stage. Deltas are computed across the stage transitions that have an
    upstream WNS (placement vs floorplan, cts vs placement, routing vs cts);
    floorplan has no upstream stage, so the heuristic always restarts at
    placement or later. Fallback = the routing stage. No directives. This
    isolates the Judge; the Stage Agents, prompts, space and protocol are
    untouched."""
    best = tree.best_node()
    w = {s: best.stage_wns.get(s) for s in STAGE_ORDER}
    deltas: dict[str, float] = {}
    for up, s in zip(STAGE_ORDER[:-1], STAGE_ORDER[1:]):
        if w[up] is not None and w[s] is not None:
            deltas[s] = float(w[up]) - float(w[s])  # positive = s degraded WNS
    start = max(deltas, key=deltas.get) if deltas else "routing"
    return {
        "parent_node_id": best.node_id, "branch_stage": start,
        "rationale": f"max-bottleneck heuristic: largest stage WNS degradation at "
                     f"{start} (deltas {{ {', '.join(f'{k}:{v:+.4f}' for k,v in deltas.items())} }})",
        "mode": "heuristic", "deltas": deltas,
    }


def _run_heuristic_node(
    *,
    model: Any,
    state: _NodeState,
    tree: SearchTree,
    runner: ORFSRunner,
    ckpt: CheckpointManager,
    space: SearchSpace,
    subagents: list[dict[str, Any]],
    flow_variant: str,
    node_dir: Path,
    best_wns: float | None,
    objective_label: str,
    design: str,
    platform: str,
) -> None:
    """Run one node with the deterministic heuristic Judge in place of the LLM
    Judge. The Stage Agents (LLM) still propose params; only the branch decision
    is deterministic (no directives). Mutates `state` like the harness tools do."""
    from deepagents import create_deep_agent

    decision = _heuristic_decision(tree)
    state.decision = decision
    parent = tree.get(decision["parent_node_id"])
    branch_stage = decision["branch_stage"]
    inherited = ckpt.stages_before(branch_stage)
    runner.clean(flow_variant)
    ckpt.inherit_stages(
        stage_source_variant=parent.stage_source_variant,
        stages=inherited, to_variant=flow_variant)
    inherit_snap = ckpt.snapshot_mtimes(flow_variant, inherited)
    state.stage_params = {s: dict(parent.stage_params.get(s, {})) for s in STAGE_ORDER}
    state.pending = STAGE_ORDER[STAGE_ORDER.index(branch_stage):]

    sub_by_stage = {sa["name"].replace("-agent", ""): sa for sa in subagents}

    for stage in list(state.pending):
        # delegate to this stage's agent (no Judge directive -- heuristic gives none)
        sa = sub_by_stage[stage]
        agent = create_deep_agent(
            model=model, tools=sa["tools"], system_prompt=sa["system_prompt"])
        prev = ""
        idx = STAGE_ORDER.index(stage)
        if idx > 0:
            up = STAGE_ORDER[idx - 1]
            prev = f"Upstream {up}-stage WNS so far: {_fmt_wns(state.stage_wns.get(up) or parent.stage_wns.get(up))}. "
        cur = {s: state.stage_params.get(s, {}) for s in STAGE_ORDER}
        msg = (
            f"Design {design} on {platform}. You are the {stage} stage agent. "
            f"The branch decision was made by a deterministic max-bottleneck "
            f"heuristic (no directive is provided): re-run stage '{branch_stage}' "
            f"onward, branching from the best node. {prev}"
            f"Objective: maximize {objective_label}; session best {_fmt_wns(best_wns)}. "
            f"Current cumulative parameters: {json.dumps(cur, default=str)}. "
            f"Propose your {stage} parameters now via propose_params.")
        try:
            agent.invoke({"messages": [{"role": "user", "content": msg}]},
                         config={"recursion_limit": 40})
        except Exception as exc:  # noqa: BLE001
            state.error = f"{stage}: stage-agent error: {exc}"
            state.stage_wns[stage] = None
            return
        if state.proposals[stage] is None:
            state.proposals[stage] = {}  # agent proposed nothing -> keep current
        merged = dict(state.stage_params.get(stage, {}))
        merged.update(state.proposals[stage])
        state.stage_params[stage] = merged
        env = space.compose_env(stage, merged)
        try:
            result = runner.run_stage(
                stage=stage, flow_variant=flow_variant, env=env,
                iteration_dir=node_dir)
        except ORFSRunError as exc:
            state.error = f"{stage}: {exc}"
            state.stage_wns[stage] = None
            return
        rebuilt = ckpt.verify_inherited_unchanged(flow_variant, inherit_snap)
        if rebuilt:
            state.error = (
                f"{stage}: INHERITANCE VIOLATION -- make rebuilt inherited "
                f"upstream files ({', '.join(rebuilt[:6])}); the labeled config "
                "did not run. Node aborted."
            )
            state.stage_wns[stage] = None
            return
        state.stage_wns[stage] = runner.stage_wns(result["metadata"], stage)
        state.stage_params[stage] = merged
        state.stages_run.append(stage)
        state.pending.pop(0)
        if stage == "routing":
            state.routing_wall_s = result.get("routing_wall_s")


def run_tree_session(
    *,
    session_name: str,
    design: str,
    design_config: str,
    platform: str,
    orfs_root: Path,
    session_dir: Path,
    model: Any,
    backbone: str,
    num_iterations: int,
    space: SearchSpace | None = None,
    recursion_limit: int = 100,
    resume: bool = False,
    runner: Any | None = None,
    grt_only: bool = False,
    stage_prompts: dict[str, str] | None = None,
    judge_prompt: str | None = None,
    design_knowledge: str = "",
    knowledge: Any = None,
    disable_anchor: bool = False,
    branch_fatigue: bool = False,
    heuristic_judge: bool = False,
) -> dict[str, Any]:
    """Python owns THIS loop (deterministic): one Judge-trajectory per node,
    ORFS execution only inside harness tool bodies. Node 0 = the ORFS-default
    baseline (no LLM). `runner` is injectable for wiring tests (must expose
    orfs_root/platform/design, clean(), run_stage()).

    grt_only=True (the entry point's default): the routing stage stops at
    global route and its WNS is the in-search objective; after the loop the
    incumbent is detail-routed once and its signoff WNS reported.
    grt_only=False (--dr-every-node): every node runs detailed routing +
    signoff and the post-DR WNS is the in-search objective."""
    from deepagents import create_deep_agent

    space = space or SearchSpace()
    if runner is None:
        runner = ORFSRunner(orfs_root=orfs_root, design_config=design_config,
                            platform=platform, design=design, grt_only=grt_only)
    grt_only = getattr(runner, "grt_only", grt_only)
    objective_label = ("GR-stage (global-route) WNS" if grt_only
                       else "post-route (post-DRT signoff) WNS")
    design_overrides = read_design_overrides(orfs_root / design_config)
    ckpt = CheckpointManager(runner)
    session_dir.mkdir(parents=True, exist_ok=True)

    tree = SearchTree.from_session_dir(session_dir) if resume else SearchTree()
    start = len(tree.order)
    if start:
        print(f"[resume] {start} nodes loaded; continuing at node {start}")

    def best() -> float | None:
        b = tree.best_node()
        return b.post_route_wns if b else None

    for i in range(start, num_iterations):
        node_id = f"node_{i:03d}"
        flow_variant = f"{session_name}_n{i:03d}"
        node_dir = session_dir / node_id
        node_dir.mkdir(parents=True, exist_ok=True)
        t_node = time.time()

        if i == 0:
            stage_wns, error, ran = _run_baseline_node(
                runner=runner, space=space, flow_variant=flow_variant, node_dir=node_dir)
            node = TreeNode(
                node_id=node_id, flow_variant=flow_variant, parent_id=None,
                branch_stage="floorplan", inherited_stages=[], ran_stages=ran,
                stage_source_variant={s: flow_variant for s in ran},
                stage_params={s: {} for s in STAGE_ORDER},
                stage_params_decided={}, stage_wns=stage_wns,
                post_route_wns=stage_wns.get("routing"),
                judge={"rationale": "ORFS-default baseline: no agents involved"},
                error=error,
            )
        else:
            state = _NodeState()
            tools = build_node_tools(
                state=state, tree=tree, runner=runner, ckpt=ckpt, space=space,
                flow_variant=flow_variant, node_dir=node_dir, best_wns=best(),
                objective_label=objective_label)
            subagents = build_stage_subagents(
                state=state, space=space, design_overrides=design_overrides,
                stage_prompts=stage_prompts, disable_anchor=disable_anchor,
                knowledge=knowledge,
                knowledge_query=f"{design} on {platform}, best WNS {_fmt_wns(best())}")
            protocol_error = None
            if heuristic_judge:
                try:
                    _run_heuristic_node(
                        model=model, state=state, tree=tree, runner=runner,
                        ckpt=ckpt, space=space, subagents=subagents,
                        flow_variant=flow_variant, node_dir=node_dir,
                        best_wns=best(), objective_label=objective_label,
                        design=design, platform=platform)
                except Exception as exc:  # noqa: BLE001
                    protocol_error = f"heuristic node error: {exc}"
            else:
                judge_base = judge_prompt or JUDGE_SYSTEM_PROMPT
                judge_sys = (judge_base + BRANCH_FATIGUE_NOTE
                             if branch_fatigue else judge_base)
                judge = create_deep_agent(
                    model=model, tools=tools,
                    system_prompt=judge_sys, subagents=subagents)
                msg = _judge_user_message(
                    design=design, platform=platform, node_idx=i,
                    num_iterations=num_iterations, tree=tree, best_wns=best(), space=space,
                    objective_label=objective_label, design_knowledge=design_knowledge)
                try:
                    result = judge.invoke(
                        {"messages": [{"role": "user", "content": msg}]},
                        config={"recursion_limit": recursion_limit})
                    (node_dir / "judge_trajectory.json").write_text(json.dumps(
                        [getattr(m, "content", str(m)) for m in result["messages"]],
                        indent=1, default=str))
                except Exception as exc:  # noqa: BLE001 -- LLM/graph errors => failed node
                    protocol_error = f"judge trajectory error: {exc}"

            if protocol_error is None and state.decision is None:
                protocol_error = "protocol violation: no branch decision submitted"
            if protocol_error is None and state.error is None and state.pending:
                protocol_error = (f"protocol violation: stages not run: {state.pending}")

            if state.decision is not None:
                parent = tree.get(state.decision["parent_node_id"])
                branch_stage = state.decision["branch_stage"]
                inherited = ckpt.stages_before(branch_stage)
                src = {s: parent.stage_source_variant.get(s, "") for s in inherited}
                src.update({s: flow_variant for s in state.stages_run})
                node = TreeNode(
                    node_id=node_id, flow_variant=flow_variant,
                    parent_id=parent.node_id, branch_stage=branch_stage,
                    inherited_stages=inherited, ran_stages=state.stages_run,
                    stage_source_variant=src,
                    stage_params={**{s: dict(parent.stage_params.get(s, {}))
                                     for s in STAGE_ORDER}, **state.stage_params},
                    stage_params_decided={s: p for s, p in state.proposals.items()
                                          if p},
                    stage_wns={**{s: parent.stage_wns.get(s) for s in inherited},
                               **state.stage_wns},
                    post_route_wns=state.stage_wns.get("routing"),
                    judge=state.decision,
                    stage_conclusions=dict(state.conclusions),
                    error=state.error or protocol_error,
                    routing_wall_s=state.routing_wall_s,
                )
            else:
                node = TreeNode(
                    node_id=node_id, flow_variant=flow_variant, parent_id=None,
                    branch_stage="", error=protocol_error or "no decision")

        (node_dir / "node.json").write_text(
            json.dumps(node.to_dict(), indent=2, default=str))
        tree.add(node)
        status = "FAILED: " + node.error if node.error else \
            f"{objective_label} {_fmt_wns(node.post_route_wns)}"
        print(f"[{session_name}] {node_id} done in {(time.time()-t_node)/60:.1f} min "
              f"-- {status} (best {_fmt_wns(best())})")

    b = tree.best_node()

    # Final step (GR-proxy protocol): detailed-route the incumbent ONCE and
    # report its post-DR signoff WNS. During search every candidate was ranked
    # at GR; only the selected configuration pays the DR cost. In the
    # DR-every-node mode the best node already carries its post-DR value.
    final_dr_wns: float | None = None
    final_dr_error: str | None = None
    if grt_only and b is not None and not b.error:
        print(f"[{session_name}] final DR on incumbent {b.node_id} ...")
        # the single final DR gets its own, longer wall-clock cap
        # (AGENTICPD_FINAL_DR_TIMEOUT_S, default 6 h) so a slow host cannot
        # lose the reported number to the per-stage backstop
        dr_runner = type(runner)(
            orfs_root=runner.orfs_root, design_config=design_config,
            platform=platform, design=design, grt_only=False,
            stage_timeout_s=int(os.environ.get("AGENTICPD_FINAL_DR_TIMEOUT_S",
                                               "21600")))
        try:
            dr_dir = session_dir / "final_dr"
            dr_dir.mkdir(parents=True, exist_ok=True)
            result = dr_runner.run_stage(
                stage="routing", flow_variant=b.flow_variant,
                env=space.compose_env("routing",
                                      b.stage_params.get("routing", {})),
                iteration_dir=dr_dir)
            final_dr_wns = wns(result["metadata"], "routing")
            print(f"[{session_name}] final post-DR WNS = {_fmt_wns(final_dr_wns)}")
        except Exception as exc:  # noqa: BLE001 -- report, don't crash the session
            final_dr_error = str(exc)
            print(f"[{session_name}] final DR FAILED: {exc}")

    summary = {
        "session_name": session_name, "design": design, "platform": platform,
        "judge": "heuristic" if heuristic_judge else "llm",
        "backbone": backbone, "framework": "deepagents",
        "objective": "gr_search_final_dr" if grt_only else "post_drt_every_node",
        "branch_fatigue": branch_fatigue,
        "heuristic_judge": heuristic_judge,
        "search_objective_key": "globalroute__timing__setup__ws" if grt_only
                                 else "finish__timing__setup__ws",
        "num_iterations": num_iterations,
        "num_failed": sum(1 for n in tree.all_nodes() if n.error),
        # in-search objective value of the incumbent (GR WNS under the
        # GR-proxy protocol; post-DR WNS in DR-every-node mode)
        "best_search_wns": b.post_route_wns if b else None,
        # true post-route (post-DR signoff) WNS of the incumbent
        "best_post_route_wns": (final_dr_wns if grt_only
                                 else (b.post_route_wns if b else None)),
        "final_dr_error": final_dr_error,
        "best_node": b.node_id if b else None,
        "nodes": [n.to_summary() for n in tree.all_nodes()],
    }
    (session_dir / "session_summary.json").write_text(
        json.dumps(summary, indent=2, default=str))
    return summary
