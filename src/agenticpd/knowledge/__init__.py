"""GraphRAG knowledge layer: a documentation-grounded knowledge graph of
causal action->effect relations, retrieved per stage into the agent context
(the K_s term of the stage context). See graph.py / graph.yaml."""
from .graph import (  # noqa: F401
    DEFAULT_GRAPH_PATH, KnowledgeEdge, KnowledgeGraph,
)
from .embed import LexicalEmbedder, SentenceTransformerEmbedder, get_embedder  # noqa: F401
