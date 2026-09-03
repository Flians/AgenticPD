"""Documentation-grounded knowledge graph + GraphRAG retrieval.

The graph (packaged ``graph.yaml``) stores causal edges between stage-level
actions and their metric / downstream effects, distilled from the ORFS
variable documentation and the search-space notes. At each activated stage,
``retrieve()`` selects the edges most similar to the current stage
condition (design, platform, stage, tunable knobs), and
``context_block()`` renders them as the knowledge block K_s that joins the
stage agent's context alongside upstream QoR, cross-iteration experience,
and the Judge's hint.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .embed import LexicalEmbedder, get_embedder

DEFAULT_GRAPH_PATH = Path(__file__).parent / "graph.yaml"
STAGES = ("floorplan", "placement", "cts", "routing", "global")


@dataclass(frozen=True)
class KnowledgeEdge:
    """One causal edge: `source --relation--> target`, with the grounding
    text that gets injected into the agent context."""
    id: str
    stage: str
    source: str
    relation: str
    target: str
    text: str
    tags: tuple[str, ...] = ()

    def document(self) -> str:
        """The searchable surface of the edge."""
        return " ".join((self.source, self.relation, self.target,
                         " ".join(self.tags), self.text))

    def render(self) -> str:
        return f"- {self.source} {self.relation.replace('_', ' ')} {self.target}: {self.text}"


class KnowledgeGraph:
    def __init__(self, edges: list[KnowledgeEdge], embedder=None):
        self.edges = edges
        self.embedder = embedder or LexicalEmbedder()

    @classmethod
    def load(cls, path: Path = DEFAULT_GRAPH_PATH, embedder: str = "lexical") -> "KnowledgeGraph":
        raw = yaml.safe_load(Path(path).read_text())
        edges = []
        for e in raw["edges"]:
            if e["stage"] not in STAGES:
                raise ValueError(f"edge '{e['id']}': unknown stage '{e['stage']}'")
            edges.append(KnowledgeEdge(
                id=e["id"], stage=e["stage"], source=e["source"],
                relation=e["relation"], target=e["target"],
                text=" ".join(str(e["text"]).split()),
                tags=tuple(e.get("tags", ())),
            ))
        return cls(edges, get_embedder(embedder))

    def stage_edges(self, stage: str) -> list[KnowledgeEdge]:
        """Edges eligible for one stage: its own plus the cross-stage
        (`global`) ones."""
        return [e for e in self.edges if e.stage in (stage, "global")]

    def retrieve(self, stage: str, query: str, k: int = 4) -> list[KnowledgeEdge]:
        """Top-k eligible edges by similarity of `query` (the current stage
        condition) to each edge's searchable surface."""
        cand = self.stage_edges(stage)
        if not cand:
            return []
        scores = self.embedder.similarity(query, [e.document() for e in cand])
        ranked = sorted(zip(scores, cand), key=lambda t: -t[0])
        return [e for s, e in ranked[:k] if s > 0]

    def context_block(self, stage: str, query: str, k: int = 4) -> str:
        """Rendered K_s block for the stage agent's context; empty string if
        nothing relevant retrieved."""
        hits = self.retrieve(stage, query, k)
        if not hits:
            return ""
        return ("## Retrieved PD knowledge (documentation-grounded)\n"
                + "\n".join(e.render() for e in hits))
