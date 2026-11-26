"""Stand-ins for the two models of retrieval, small enough to work out by hand.

`WordAxisEmbedder` is not a language model. It knows five words and gives each its own axis:
a text's vector is the sum of the axes of the known words in it, scaled to length 1. So the
cosine similarity of two texts can be computed on paper, which is what lets a test say what
the right ranking IS instead of copying whatever the code returned.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import numpy as np

from prooflayer.models import RetrievedChunk
from prooflayer.retrieve import reorder

AXES = {"copper": 0, "zinc": 1, "furnace": 2, "membrane": 3, "water": 4}


class WordAxisEmbedder:
    name = "fake-word-axis/1"
    dimension = 384  # the size the stores are built for

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []  # (role, number of texts), for the tests

    def embed(self, texts: Sequence[str], *, role: str) -> np.ndarray:
        self.calls.append((role, len(texts)))
        out = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in set(re.findall(r"[a-z]+", text.lower())):
                if word in AXES:
                    out[row, AXES[word]] = 1.0
            if not out[row].any():
                # A text with none of the five words: its own far-away axis, so it is unlike
                # everything (the stores refuse a vector of zeros, rightly).
                out[row, 300] = 1.0
            out[row] /= np.linalg.norm(out[row])
        return out


class WordCountReranker:
    """Scores a chunk by how often ONE chosen word occurs in it. A scripted cross-encoder."""

    name = "fake-word-count/1"

    def __init__(self, word: str) -> None:
        self.word = word
        self.seen: list[int] = []  # how many hits each call was handed

    def rerank(
        self, query: str, hits: Sequence[RetrievedChunk], *, top_k: int | None = None
    ) -> list[RetrievedChunk]:
        self.seen.append(len(hits))
        scores = [float(h.chunk.text.lower().count(self.word)) for h in hits]
        return reorder(hits, scores, self.name, top_k)
