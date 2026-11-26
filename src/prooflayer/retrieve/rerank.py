"""Reranking: read the question and each found chunk TOGETHER and put the chunks in a better order.

Why a second model. The embedding model reads the question and a chunk separately and compares
two vectors. A cross-encoder reads the pair as one text, so it can see that a chunk mentions
the right words in the wrong relation. That is slower (one model call per pair), so it is only
run on the few dozen chunks a first retriever found, never on the whole collection.

The reranker is OPTIONAL and OFF by default (CONTRACT D4). The model is
cross-encoder/ms-marco-MiniLM-L-6-v2 from Hugging Face, in ONNX form, trained on web search
questions (MS MARCO), not on patents or papers. `reranker_status()` says in one line whether
the files are on this machine; `benchmarks/prooflayer/fetch_reranker.py` downloads them.
Nothing in this module downloads anything.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from prooflayer import tracing
from prooflayer.interfaces import Reranker, Retriever
from prooflayer.models import RetrievalQuery, RetrievedChunk
from prooflayer.retrieve.embedder import ModelNotInstalled, hf_snapshot, text_to_embed

RERANKER_REPO = "cross-encoder/ms-marco-MiniLM-L-6-v2"
RERANKER_FILES = ("tokenizer.json", "onnx/model.onnx")
RERANKER_PACKAGES = ("onnxruntime", "tokenizers")
RERANKER_MAX_TOKENS = 512


def reranker_status() -> str:
    """One line: "INSTALLED: ..." or "NOT INSTALLED: why". Loads nothing heavy."""
    missing = [name for name in RERANKER_PACKAGES if importlib.util.find_spec(name) is None]
    if missing:
        return f"NOT INSTALLED: package(s) missing: {', '.join(missing)}"
    try:
        folder = hf_snapshot(RERANKER_REPO, RERANKER_FILES)
    except ModelNotInstalled as error:
        return f"NOT INSTALLED: {error} (run benchmarks/prooflayer/fetch_reranker.py)"
    return f"INSTALLED: {RERANKER_REPO} snapshot {folder.name[:12]}"


class OnnxCrossEncoderReranker:
    """`Reranker` backed by the ONNX cross-encoder. Raises `ModelNotInstalled` if it is absent."""

    def __init__(self, folder: Path | None = None, *, batch_size: int = 16) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = folder or hf_snapshot(RERANKER_REPO, RERANKER_FILES)
        self.folder = Path(folder)
        self.batch_size = batch_size
        self.tok: Any = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
        self.tok.enable_truncation(RERANKER_MAX_TOKENS)
        self.tok.enable_padding()
        options = ort.SessionOptions()
        options.log_severity_level = 3
        self.sess: Any = ort.InferenceSession(
            str(self.folder / "onnx/model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {i.name for i in self.sess.get_inputs()}
        self.name = f"{RERANKER_REPO}@{self.folder.name[:12]}:onnx"

    def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        """One number per passage: higher = the model thinks it answers the query better."""
        out: list[float] = []
        for start in range(0, len(passages), self.batch_size):
            batch = passages[start : start + self.batch_size]
            # A pair (query, passage) is encoded as ONE text with a separator between the two;
            # `type_ids` marks which tokens belong to which half.
            enc = self.tok.encode_batch([(query, passage) for passage in batch])
            feed = {
                "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64),
            }
            # Some exports of a model leave an input out; hand over only what this file asks for.
            logits = self.sess.run(None, {k: v for k, v in feed.items() if k in self._inputs})[0]
            out.extend(float(x) for x in np.asarray(logits).reshape(len(batch), -1)[:, 0])
        return out

    def rerank(
        self, query: str, hits: Sequence[RetrievedChunk], *, top_k: int | None = None
    ) -> list[RetrievedChunk]:
        texts = [text_to_embed(h.chunk.heading_path, h.chunk.text) for h in hits]
        return reorder(hits, self.scores(query, texts) if hits else [], self.name, top_k)


def reorder(
    hits: Sequence[RetrievedChunk],
    scores: Sequence[float],
    reranker: str,
    top_k: int | None = None,
) -> list[RetrievedChunk]:
    """The hits in the order of `scores` (higher first), as new `RetrievedChunk`s.

    The new score is the reranker's, and `retriever` becomes "first+reranker" so the score is
    never read as the first retriever's. What the first retriever said is kept in
    `component_scores`. Equal scores keep the first retriever's order.
    """
    if len(hits) != len(scores):
        raise ValueError(f"{len(scores)} scores for {len(hits)} hits")
    order = sorted(range(len(hits)), key=lambda i: (-scores[i], hits[i].rank))
    if top_k is not None:
        order = order[:top_k]
    return [
        RetrievedChunk(
            chunk=hits[i].chunk,
            score=scores[i],
            rank=rank,
            retriever=f"{hits[i].retriever}+rerank",
            component_scores={
                **hits[i].component_scores,
                f"first:{hits[i].retriever}": hits[i].score,
                f"rerank:{reranker}": scores[i],
            },
        )
        for rank, i in enumerate(order, start=1)
    ]


class RerankingRetriever:
    """A retriever followed by a reranker, as one `Retriever`.

    The first retriever is asked for `depth` chunks, the reranker reorders them, the best
    `query.top_k` are returned. A chunk the first retriever did not find cannot be brought back
    by the reranker: reranking can only improve the order, never the recall at `depth`.
    """

    def __init__(
        self, first: Retriever, reranker: Reranker, *, depth: int = 50, name: str | None = None
    ) -> None:
        self.first, self.reranker, self.depth = first, reranker, depth
        self.name = name or f"{first.name}+rerank"

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        deep = query.model_copy(update={"top_k": max(self.depth, query.top_k)})
        with tracing.span(
            tracing.SPAN_RETRIEVE,
            **{tracing.ATTR_RETRIEVER: self.name, tracing.ATTR_TOP_K: query.top_k},
        ) as outer:
            candidates = self.first.retrieve(deep)
            # The reranker is its own span inside the retrieve span: reading every candidate
            # with a second model is the slow part, and a trace should show it apart.
            with tracing.span(
                tracing.SPAN_RERANK,
                **{"prooflayer.candidates": len(candidates), tracing.ATTR_TOP_K: query.top_k},
            ):
                found = self.reranker.rerank(query.text, candidates, top_k=query.top_k)
            outer.set_attribute(tracing.ATTR_RESULTS, len(found))
            # The reranker names its own output; this retriever's name is the one promised to
            # callers.
            return [hit.model_copy(update={"retriever": self.name}) for hit in found]
