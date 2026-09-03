"""Search tree for the stage-aware branch search.

Stage set = orfs.STAGE_GROUPS (floorplan, placement, cts, routing). Under
the default protocol the routing stage's in-search value is the
global-route WNS (`globalroute__timing__setup__ws`); detailed routing +
signoff are run once on the final incumbent. With --dr-every-node the
routing stage carries the post-DR signoff WNS (`finish__timing__setup__ws`).

Each node = one flow through the 4-stage pipeline under its own FLOW_VARIANT.
A child node branches from a parent at `branch_stage`: every stage BEFORE the
branch is inherited (result files copied, see checkpoint.py), stages from the
branch onward are re-run with the stage agents' new proposals.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STAGE_ORDER = ["floorplan", "placement", "cts", "routing"]

# ORFS results-file prefixes each stage group produces (flow/orfs.py
# STAGE_GROUPS): floorplan = synth+floorplan -> 1_* + 2_*; placement -> 3_*;
# cts -> 4_*; routing = grt+route+finish -> 5_* + 6_* (never inherited --
# it is the last stage, a branch there still re-runs it).
STAGE_FILE_PATTERNS: dict[str, list[str]] = {
    "floorplan": ["1_*", "2_*"],
    "placement": ["3_*"],
    "cts": ["4_*"],
    "routing": ["5_*", "6_*"],
}


@dataclass
class TreeNode:
    """One node in the search tree -- a completed (or failed) pipeline run.

    `branch_stage` is the first stage that actually RAN in this node; stages
    before it were inherited from the parent. `stage_source_variant` maps each
    stage to the FLOW_VARIANT whose results dir holds that stage's canonical
    files (walks up the ancestry as branches stack).
    `stage_params` is the CUMULATIVE per-stage param dict in effect for this
    node (parent's params overlaid with this node's proposals);
    `stage_params_decided` is only what this node's agents newly set.
    `post_route_wns` is the routing-stage value used as the search objective
    (global-route WNS under the default protocol; post-DR signoff WNS with
    --dr-every-node) -- the incumbent's signoff value is reported separately
    in session_summary.json. `stage_conclusions` holds each stage agent's
    one-sentence conclusion (cross-iteration experience for later nodes).
    """

    node_id: str
    flow_variant: str
    parent_id: str | None
    branch_stage: str
    inherited_stages: list[str] = field(default_factory=list)
    ran_stages: list[str] = field(default_factory=list)
    stage_source_variant: dict[str, str] = field(default_factory=dict)
    stage_params: dict[str, dict[str, Any]] = field(default_factory=dict)
    stage_params_decided: dict[str, dict[str, Any]] = field(default_factory=dict)
    stage_wns: dict[str, float | None] = field(default_factory=dict)
    post_route_wns: float | None = None
    judge: dict[str, Any] = field(default_factory=dict)  # decision + rationale
    stage_conclusions: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    routing_wall_s: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TreeNode":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def to_summary(self) -> dict[str, Any]:
        """Compact view fed to the Judge (kept small: the observation profile
        must stay well inside the smallest backbone's context window)."""
        return {
            "node_id": self.node_id,
            "parent_id": self.parent_id,
            "branch_stage": self.branch_stage,
            "post_route_wns": self.post_route_wns,
            "stage_wns": self.stage_wns,
            "params_decided": self.stage_params_decided,
            "judge_rationale": (self.judge or {}).get("rationale"),
            "stage_conclusions": self.stage_conclusions,
            "error": self.error,
        }


class SearchTree:
    def __init__(self) -> None:
        self._nodes: dict[str, TreeNode] = {}
        self.order: list[str] = []

    def add(self, node: TreeNode) -> None:
        self._nodes[node.node_id] = node
        self.order.append(node.node_id)

    def get(self, node_id: str) -> TreeNode:
        return self._nodes[node_id]

    def has(self, node_id: str) -> bool:
        return node_id in self._nodes

    def all_nodes(self) -> list[TreeNode]:
        return [self._nodes[i] for i in self.order]

    def best_node(self) -> TreeNode | None:
        ok = [n for n in self.all_nodes()
              if n.error is None and n.post_route_wns is not None]
        return max(ok, key=lambda n: n.post_route_wns) if ok else None

    def to_judge_context(self) -> list[dict[str, Any]]:
        return [n.to_summary() for n in self.all_nodes()]

    def adaptive_profile(self) -> dict[str, Any]:
        """The Observation Tool's adaptive profile A_k = ({E(n)}, {B(s)}).

        E(n)  -- exploration balance: how often node n has been revisited,
                 i.e. how many branches were taken from it so far.
        B(s)  -- stage bottleneck: how far stage s falls behind its
                 best-known result. Per stage: the best WNS any successful
                 node reached at s, the incumbent's WNS at s, their gap, and
                 the incumbent's WNS degradation from the upstream stage.
        Both are computed from the tree; the Judge reads them next to the
        compressed tree snapshot."""
        ok = [n for n in self.all_nodes() if n.error is None]
        revisits = {n.node_id: 0 for n in self.all_nodes()}
        for n in self.all_nodes():
            if n.parent_id in revisits:
                revisits[n.parent_id] += 1
        best = self.best_node()
        bottleneck: dict[str, dict[str, float | None]] = {}
        for i, s in enumerate(STAGE_ORDER):
            vals = [n.stage_wns.get(s) for n in ok if n.stage_wns.get(s) is not None]
            best_known = max(vals) if vals else None
            inc = best.stage_wns.get(s) if best else None
            up = best.stage_wns.get(STAGE_ORDER[i - 1]) if (best and i > 0) else None
            bottleneck[s] = {
                "best_known_wns": best_known,
                "incumbent_wns": inc,
                "gap_to_best": (round(best_known - inc, 4)
                                if best_known is not None and inc is not None else None),
                "degradation_from_upstream": (round(up - inc, 4)
                                              if up is not None and inc is not None else None),
            }
        return {"revisits": revisits, "stage_bottleneck": bottleneck}

    @classmethod
    def from_session_dir(cls, session_dir: Path) -> "SearchTree":
        """Rebuild the tree from node_*.json records (resume support)."""
        tree = cls()
        for f in sorted(session_dir.glob("node_*/node.json")):
            tree.add(TreeNode.from_dict(json.loads(f.read_text())))
        return tree
