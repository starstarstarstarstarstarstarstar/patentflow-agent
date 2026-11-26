"""Keyword, vector and hybrid retrieval over a store.

All three are a `Retriever`: a query goes in, a ranked list of `RetrievedChunk` comes out, and
every hit names the retriever that produced it beside its score. A score means nothing without
that name: BM25 scores, cosine similarities and fused rank scores are on different scales.

The retrievers do no searching of their own. The store's two indexes do (see
`docs/DECISIONS.md` entry 14); a retriever asks an index for chunk ids, loads those chunks from
the store and numbers them 1, 2, 3.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from prooflayer import tracing
from prooflayer.interfaces import Embedder, KeywordIndex, Retriever, Store, VectorIndex
from prooflayer.models import IndexHit, RetrievalQuery, RetrievedChunk

# The usual constant of reciprocal rank fusion, from the paper that introduced it (Cormack,
# Clarke and Buettcher 2009). It was not tuned here.
RRF_K = 60


def _retrieve_span(name: str, query: RetrievalQuery):  # noqa: ANN202  (a context manager)
    """One span per `retrieve` call: which retriever, how many chunks were asked for.

    The question's text is NOT put on the span: a trace is read by operators, and a question
    can quote a private document. A hybrid retriever shows as one span with one span of each
    of its parts inside it, so a reader sees which part took the time.
    """
    return tracing.span(
        tracing.SPAN_RETRIEVE, **{tracing.ATTR_RETRIEVER: name, tracing.ATTR_TOP_K: query.top_k}
    )


def _hits_to_chunks(store: Store, hits: Sequence[IndexHit], retriever: str) -> list[RetrievedChunk]:
    """Index hits as retrieved chunks, ranks counted from 1.

    An index can name a chunk the store no longer has only if the two got out of step. Such a
    hit is dropped (there is no text to return), and the ranks stay 1, 2, 3 with no gap.
    """
    by_id = {c.chunk_id: c for c in store.get_chunks([h.chunk_id for h in hits])}
    found = [h for h in hits if h.chunk_id in by_id]
    return [
        RetrievedChunk(
            chunk=by_id[h.chunk_id],
            score=h.score,
            rank=rank,
            retriever=retriever,
            component_scores={retriever: h.score},
        )
        for rank, h in enumerate(found, start=1)
    ]


class KeywordRetriever:
    """Word search. The score is the keyword index's own (BM25 in SQLite, `ts_rank` in PostgreSQL)."""

    def __init__(self, store: Store, index: KeywordIndex, *, name: str = "keyword") -> None:
        self.store, self.index, self.name = store, index, name

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        with _retrieve_span(self.name, query) as current:
            hits = self.index.search(query.text, top_k=query.top_k, where=query.where)
            current.set_attribute(tracing.ATTR_RESULTS, len(hits))
            return _hits_to_chunks(self.store, hits, self.name)


class VectorRetriever:
    """Search by meaning. The score is the cosine similarity of question and chunk vectors."""

    def __init__(
        self, store: Store, index: VectorIndex, embedder: Embedder, *, name: str = "vector"
    ) -> None:
        if embedder.dimension != index.dimension:
            # Caught here, at construction, and not at the first search in production.
            raise ValueError(
                f"the embedder makes vectors of {embedder.dimension} numbers, "
                f"the index holds vectors of {index.dimension}"
            )
        self.store, self.index, self.embedder, self.name = store, index, embedder, name

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        with _retrieve_span(self.name, query) as current:
            vector = self.embedder.embed([query.text], role="query")[0]
            hits = self.index.search(vector, top_k=query.top_k, where=query.where)
            current.set_attribute(tracing.ATTR_RESULTS, len(hits))
            return _hits_to_chunks(self.store, hits, self.name)


def reciprocal_rank_fusion(
    rankings: Mapping[str, Sequence[str]], *, k: int = RRF_K
) -> list[tuple[str, float, dict[str, float]]]:
    """Merge several rankings into one. Returns (id, fused score, each ranking's share), best first.

    The idea in plain words: the scores of two retrievers cannot be added (a BM25 score of 14
    and a cosine of 0.7 are different units), but their RANKS can be compared. Each ranking
    gives an item `1 / (k + rank)` points: first place gives 1/61, tenth place 1/70. An item's
    fused score is the sum of its points. An item both rankings like beats an item only one
    ranking loves, and `k` decides how much the very top places count for.

    `rankings` maps a name to ids, best first. Equal fused scores are ordered by id, so the same
    input always gives the same output.
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    shares: dict[str, dict[str, float]] = {}
    for name, ids in rankings.items():
        if len(ids) != len(set(ids)):
            raise ValueError(f"ranking '{name}' lists an id more than once")
        for rank, item in enumerate(ids, start=1):
            shares.setdefault(item, {})[name] = 1.0 / (k + rank)
    fused = [(item, sum(parts.values()), parts) for item, parts in shares.items()]
    fused.sort(key=lambda row: (-row[1], row[0]))
    return fused


class HybridRetriever:
    """Runs several retrievers and merges their lists by reciprocal rank fusion.

    `depth` is how many chunks are taken from EACH retriever before merging. It is larger than
    the number asked for, because a chunk at place 30 in both lists can deserve a place in the
    final 10.
    """

    def __init__(
        self,
        retrievers: Sequence[Retriever],
        *,
        depth: int = 50,
        rrf_k: int = RRF_K,
        name: str = "hybrid",
    ) -> None:
        names = [r.name for r in retrievers]
        if len(retrievers) < 2:
            raise ValueError("a hybrid retriever needs at least two retrievers to merge")
        if len(names) != len(set(names)):
            raise ValueError(f"two retrievers share a name: {names}")
        self.retrievers, self.depth, self.rrf_k, self.name = list(retrievers), depth, rrf_k, name

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        with _retrieve_span(self.name, query) as current:
            deep = query.model_copy(update={"top_k": max(self.depth, query.top_k)})
            lists = {r.name: r.retrieve(deep) for r in self.retrievers}
            chunks = {hit.chunk.chunk_id: hit.chunk for hits in lists.values() for hit in hits}
            fused = reciprocal_rank_fusion(
                {name: [h.chunk.chunk_id for h in hits] for name, hits in lists.items()},
                k=self.rrf_k,
            )
            merged = [
                RetrievedChunk(
                    chunk=chunks[chunk_id],
                    score=score,
                    rank=rank,
                    retriever=self.name,
                    # Each part's share of the fused score, so a reader can see who found the chunk.
                    component_scores=parts,
                )
                for rank, (chunk_id, score, parts) in enumerate(fused[: query.top_k], start=1)
            ]
            current.set_attribute(tracing.ATTR_RESULTS, len(merged))
            return merged
