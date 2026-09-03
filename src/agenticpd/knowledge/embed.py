"""Pluggable embedders for knowledge-graph retrieval.

The default :class:`LexicalEmbedder` is dependency-free and deterministic:
TF vectors over word tokens with cosine similarity. For dense retrieval,
:class:`SentenceTransformerEmbedder` wraps any sentence-transformers model
(default ``BAAI/bge-large-en-v1.5``); it is imported lazily so the package
stays an optional dependency.
"""
from __future__ import annotations

import math
import re
from collections import Counter

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _tokens(text: str) -> Counter:
    return Counter(_TOKEN_RE.findall(text.lower()))


class LexicalEmbedder:
    """TF cosine over word tokens. Zero dependencies, fully deterministic,
    good enough to route a stage condition to the handful of relevant edges
    in a curated graph."""

    name = "lexical"

    def similarity(self, query: str, docs: list[str]) -> list[float]:
        q = _tokens(query)
        qn = math.sqrt(sum(v * v for v in q.values())) or 1.0
        out = []
        for doc in docs:
            d = _tokens(doc)
            dn = math.sqrt(sum(v * v for v in d.values())) or 1.0
            dot = sum(v * d[k] for k, v in q.items() if k in d)
            out.append(dot / (qn * dn))
        return out


class SentenceTransformerEmbedder:
    """Dense retrieval via sentence-transformers (optional dependency)."""

    def __init__(self, model_name: str = "BAAI/bge-large-en-v1.5"):
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as e:  # pragma: no cover
            raise ImportError(
                "dense retrieval needs the optional dependency: "
                "pip install sentence-transformers"
            ) from e
        self.name = model_name
        self._model = SentenceTransformer(model_name)

    def similarity(self, query: str, docs: list[str]) -> list[float]:
        import numpy as np

        vecs = self._model.encode([query] + docs, normalize_embeddings=True)
        return list(np.asarray(vecs[1:]) @ np.asarray(vecs[0]))


def get_embedder(name: str = "lexical"):
    """'lexical' -> LexicalEmbedder; anything else is treated as a
    sentence-transformers model name."""
    if name == "lexical":
        return LexicalEmbedder()
    return SentenceTransformerEmbedder(name)
