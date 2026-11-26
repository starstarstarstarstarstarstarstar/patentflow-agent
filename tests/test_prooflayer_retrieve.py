"""Retrieval: keyword, vector, hybrid, reranking, and the embedding model.

The corpora here are tiny and hand-built so that the RIGHT ranking is known before the code
runs. Five one-paragraph documents and an embedder that knows five words (see
`prooflayer_retrieval_fakes.py`): every expected order and score below was worked out on paper.

The tests of the two real models skip, with the reason, when the model files are not on the
machine. A skip is not a pass: `pytest -rs` lists them.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from prooflayer_docs import made_document, para
from prooflayer_retrieval_fakes import WordAxisEmbedder, WordCountReranker

from prooflayer.chunk import StructureChunker
from prooflayer.interfaces import Embedder, Reranker, Retriever
from prooflayer.models import RetrievalQuery, RetrievedChunk, SearchFilter
from prooflayer.retrieve import (
    MODEL_REPO,
    QUERY_PREFIX,
    RERANKER_REPO,
    HybridRetriever,
    KeywordRetriever,
    ModelNotInstalled,
    OnnxCrossEncoderReranker,
    OnnxEmbedder,
    RerankingRetriever,
    VectorRetriever,
    hf_snapshot,
    reciprocal_rank_fusion,
    reorder,
    reranker_status,
    text_to_embed,
)

TEXTS = {
    "A": "Copper oxide powder was heated in the furnace.",  # axes copper + furnace
    "B": "Zinc chloride was dissolved in water.",  # zinc + water
    "C": "The membrane separates salt from water.",  # membrane + water
    "D": "Copper wire.",  # copper only
    "E": "The furnace temperature was raised slowly.",  # furnace only
}


def tiny_corpus(store, embedder, collection: str = "default") -> dict[str, str]:
    """Save the five documents with their vectors. Returns chunk id -> letter."""
    chunker = StructureChunker()
    letter_of: dict[str, str] = {}
    for letter, text in TEXTS.items():
        document = made_document([[para(text)]], seed=f"tiny-{letter}", collection=collection)
        chunks = chunker.chunk(document)
        assert len(chunks) == 1  # one short paragraph = one chunk
        store.save_document(document, chunks)
        store.vector_index.add(
            chunks, embedder.embed([c.text for c in chunks], role="passage"), collection=collection
        )
        letter_of[chunks[0].chunk_id] = letter
    return letter_of


def letters(hits, letter_of) -> list[str]:
    return [letter_of[h.chunk.chunk_id] for h in hits]


# ------------------------------------------------------------------ reciprocal rank fusion


def test_rank_fusion_by_hand():
    # With k = 60 a first place is worth 1/61, a second 1/62, a third 1/63.
    fused = reciprocal_rank_fusion({"keyword": ["a", "b", "c"], "vector": ["c", "a", "d"]})
    assert [item for item, _, _ in fused] == ["a", "c", "b", "d"]
    by_item = {item: (score, parts) for item, score, parts in fused}
    assert by_item["a"][0] == pytest.approx(1 / 61 + 1 / 62)
    assert by_item["c"][0] == pytest.approx(1 / 63 + 1 / 61)
    assert by_item["b"] == (pytest.approx(1 / 62), {"keyword": pytest.approx(1 / 62)})
    assert by_item["a"][1] == {"keyword": pytest.approx(1 / 61), "vector": pytest.approx(1 / 62)}


def test_rank_fusion_prefers_what_both_lists_like_and_breaks_ties_by_id():
    # "both" is second in each list (2/62 = 0.0323); "solo" is first in one list only
    # (1/61 = 0.0164). Being liked twice wins.
    fused = reciprocal_rank_fusion({"x": ["solo", "both"], "y": ["other", "both"]})
    assert [item for item, _, _ in fused] == ["both", "other", "solo"]  # other/solo tie: by id
    # A smaller k makes the top places count for more: with k = 1, first place = 1/2.
    assert reciprocal_rank_fusion({"x": ["p", "q"]}, k=1)[0][1] == pytest.approx(0.5)
    with pytest.raises(ValueError, match="more than once"):
        reciprocal_rank_fusion({"x": ["p", "p"]})
    with pytest.raises(ValueError, match="at least 1"):
        reciprocal_rank_fusion({"x": ["p"]}, k=0)


# ------------------------------------------------------------------ on both stores


def test_keyword_retrieval_returns_the_chunk_with_the_words(prooflayer_store):
    letter_of = tiny_corpus(prooflayer_store, WordAxisEmbedder())
    retriever = KeywordRetriever(prooflayer_store, prooflayer_store.keyword_index)

    hits = retriever.retrieve(RetrievalQuery(text="membrane", top_k=5))
    assert letters(hits, letter_of) == ["C"]  # the only document with the word
    assert letters(retriever.retrieve(RetrievalQuery(text="zinc chloride")), letter_of) == ["B"]
    # A has both words; D and E have one each. A must be first on both back ends.
    hits = retriever.retrieve(RetrievalQuery(text="copper furnace", top_k=5))
    assert letters(hits, letter_of)[0] == "A" and set(letters(hits, letter_of)) == {"A", "D", "E"}
    # Every hit: the chunk itself, a score, a rank, and the retriever that produced it.
    assert [h.rank for h in hits] == [1, 2, 3]
    assert all(
        h.retriever == "keyword" and h.component_scores == {"keyword": h.score} for h in hits
    )
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
    assert hits[0].chunk.text == TEXTS["A"]
    assert retriever.retrieve(RetrievalQuery(text="platinum")) == []
    assert len(retriever.retrieve(RetrievalQuery(text="copper furnace", top_k=2))) == 2


def test_vector_retrieval_ranks_by_cosine(prooflayer_store):
    embedder = WordAxisEmbedder()
    letter_of = tiny_corpus(prooflayer_store, embedder)
    retriever = VectorRetriever(prooflayer_store, prooflayer_store.vector_index, embedder)

    # The question points along the copper axis. D (copper only) is the same direction:
    # cosine 1. A (copper + furnace) is half way: 1/sqrt(2) = 0.7071. The rest share nothing.
    hits = retriever.retrieve(RetrievalQuery(text="copper", top_k=2))
    assert letters(hits, letter_of) == ["D", "A"]
    assert [round(h.score, 4) for h in hits] == [1.0, 0.7071]
    assert all(h.retriever == "vector" for h in hits)
    # The question was embedded as a question, the chunks as passages.
    assert embedder.calls[-1] == ("query", 1)
    assert {role for role, _ in embedder.calls[:-1]} == {"passage"}
    # "water" is in B and C equally (0.7071 each): equal scores come in chunk-id order.
    hits = retriever.retrieve(RetrievalQuery(text="water", top_k=2))
    assert sorted(letters(hits, letter_of)) == ["B", "C"]
    assert [h.chunk.chunk_id for h in hits] == sorted(h.chunk.chunk_id for h in hits)


def test_hybrid_merges_keyword_and_vector(prooflayer_store):
    embedder = WordAxisEmbedder()
    letter_of = tiny_corpus(prooflayer_store, embedder)
    keyword = KeywordRetriever(prooflayer_store, prooflayer_store.keyword_index)
    vector = VectorRetriever(prooflayer_store, prooflayer_store.vector_index, embedder)
    hybrid = HybridRetriever([keyword, vector])

    hits = hybrid.retrieve(RetrievalQuery(text="copper furnace", top_k=3))
    # A is first for the keyword search (both words) and first for the vectors (same
    # direction as the question), so its fused score is 1/61 + 1/61.
    assert letters(hits, letter_of)[0] == "A"
    assert hits[0].score == pytest.approx(2 / 61)
    assert hits[0].component_scores == {
        "keyword": pytest.approx(1 / 61),
        "vector": pytest.approx(1 / 61),
    }
    assert [h.rank for h in hits] == [1, 2, 3] and all(h.retriever == "hybrid" for h in hits)
    # D and E follow in some order (one word each); B and C have neither word.
    assert set(letters(hits, letter_of)[1:]) == {"D", "E"}


def test_a_search_can_be_limited_to_a_collection(prooflayer_store):
    embedder = WordAxisEmbedder()
    mine = tiny_corpus(prooflayer_store, embedder, collection="mine")
    tiny_corpus(prooflayer_store, embedder, collection="theirs")
    keyword = KeywordRetriever(prooflayer_store, prooflayer_store.keyword_index)
    vector = VectorRetriever(prooflayer_store, prooflayer_store.vector_index, embedder)
    for retriever in (keyword, vector, HybridRetriever([keyword, vector])):
        query = RetrievalQuery(text="copper", top_k=10, where=SearchFilter(collection="mine"))
        hits = retriever.retrieve(query)
        assert hits and all(h.chunk.chunk_id in mine for h in hits), retriever.name


# ------------------------------------------------------------------ pieces, no store


class ListRetriever:
    """Returns a fixed list. Lets the hybrid be checked against arithmetic done by hand."""

    def __init__(self, name: str, chunks) -> None:
        self.name, self.chunks, self.asked = name, chunks, []

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        self.asked.append(query.top_k)
        return [
            RetrievedChunk(chunk=c, score=100.0 - i, rank=i, retriever=self.name)
            for i, c in enumerate(self.chunks[: query.top_k], start=1)
        ]


def four_chunks():
    chunker = StructureChunker()
    return [
        chunker.chunk(made_document([[para(TEXTS[letter])]], seed=f"list-{letter}"))[0]
        for letter in "ABCD"
    ]


def test_hybrid_order_is_the_fused_order_and_it_asks_each_retriever_for_more():
    a, b, c, d = four_chunks()
    keyword, vector = ListRetriever("keyword", [a, b, c]), ListRetriever("vector", [c, a, d])
    hybrid = HybridRetriever([keyword, vector], depth=20)
    hits = hybrid.retrieve(RetrievalQuery(text="anything", top_k=3))
    # Same lists as test_rank_fusion_by_hand: a, c, b, d. Asked for 3, so d is cut.
    assert [h.chunk.chunk_id for h in hits] == [a.chunk_id, c.chunk_id, b.chunk_id]
    assert hits[1].score == pytest.approx(1 / 63 + 1 / 61)
    assert keyword.asked == [20] and vector.asked == [20]  # depth, not top_k

    assert isinstance(hybrid, Retriever)
    with pytest.raises(ValueError, match="at least two"):
        HybridRetriever([keyword])
    with pytest.raises(ValueError, match="share a name"):
        HybridRetriever([keyword, ListRetriever("keyword", [])])


def test_reranker_double_reorders_and_keeps_what_the_first_retriever_said():
    a, b, c, d = four_chunks()  # "copper" occurs in A once, in D once, in B and C never
    first = ListRetriever("keyword", [b, c, d, a])
    reranker = WordCountReranker("copper")
    retriever = RerankingRetriever(first, reranker, depth=4)
    assert isinstance(reranker, Reranker) and isinstance(retriever, Retriever)
    assert retriever.name == "keyword+rerank"

    hits = retriever.retrieve(RetrievalQuery(text="copper", top_k=2))
    # Scores 0, 0, 1, 1 for b, c, d, a. Higher first; equal scores keep the first order: d, a.
    assert [h.chunk.chunk_id for h in hits] == [d.chunk_id, a.chunk_id]
    assert [h.rank for h in hits] == [1, 2] and [h.score for h in hits] == [1.0, 1.0]
    assert all(h.retriever == "keyword+rerank" for h in hits)
    # d was third for the first retriever, with its score of 97: still on record.
    assert hits[0].component_scores["first:keyword"] == 97.0
    assert hits[0].component_scores["rerank:fake-word-count/1"] == 1.0
    assert reranker.seen == [4] and first.asked == [4]  # it read 4 chunks to return 2

    with pytest.raises(ValueError, match="scores for"):
        reorder(hits, [1.0], "x")
    assert reorder([], [], "x") == []


def test_vector_retriever_refuses_an_embedder_of_the_wrong_size(prooflayer_store):
    class Small(WordAxisEmbedder):
        dimension = 32

    with pytest.raises(ValueError, match="32 numbers"):
        VectorRetriever(prooflayer_store, prooflayer_store.vector_index, Small())


def test_headings_are_embedded_with_the_text():
    assert text_to_embed(["Examples", "Example 3"], "It was heated.") == (
        "Examples\nExample 3\nIt was heated."
    )
    assert text_to_embed([], "It was heated.") == "It was heated."


def test_importing_retrieval_loads_no_model_runtime():
    # The optional packages are imported only when a model object is made.
    code = "import prooflayer.retrieve, sys; print('onnxruntime' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"


def test_a_missing_model_is_reported_not_downloaded(tmp_path, monkeypatch):
    # An empty home folder: no Hugging Face cache at all.
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    with pytest.raises(ModelNotInstalled, match="not in the Hugging Face cache"):
        hf_snapshot(MODEL_REPO)
    with pytest.raises(ModelNotInstalled):
        OnnxEmbedder()
    with pytest.raises(ModelNotInstalled):
        OnnxCrossEncoderReranker()
    status = reranker_status()
    assert status.startswith("NOT INSTALLED: ") and RERANKER_REPO in status
    # A snapshot folder with a file missing says which file.
    snapshot = tmp_path / ".cache/huggingface/hub/models--o--m/snapshots/abc"
    snapshot.mkdir(parents=True)
    (snapshot / "tokenizer.json").write_text("{}")
    with pytest.raises(ModelNotInstalled, match="onnx/model.onnx"):
        hf_snapshot("o/m", ("tokenizer.json", "onnx/model.onnx"))
    assert hf_snapshot("o/m", ("tokenizer.json",)) == snapshot


# ------------------------------------------------------------------ the real models


def real_embedder() -> OnnxEmbedder:
    try:
        return OnnxEmbedder()
    except (ModelNotInstalled, ImportError) as error:
        pytest.skip(f"the embedding model is not on this machine: {error}")


def old_query_encoder(folder: Path, texts: list[str], *, query: bool = True) -> np.ndarray:
    """PatentFlow's encoder as it stood before it moved into the engine, copied line for line
    from `patentflow/artsearch/vectors.py` at commit 3770710. The reference for 'unchanged'."""
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tok.enable_truncation(512)
    tok.enable_padding()
    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    sess = ort.InferenceSession(
        str(folder / "onnx/model.onnx"), opts, providers=["CPUExecutionProvider"]
    )
    texts = [
        ("Represent this sentence for searching relevant passages: " + t) if query else t
        for t in texts
    ]
    enc = tok.encode_batch(texts)
    ids = np.array([e.ids for e in enc], dtype=np.int64)
    mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
    out = sess.run(
        None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
    )[0][:, 0]
    return (out / np.linalg.norm(out, axis=1, keepdims=True)).astype(np.float32)


def test_patentflow_encoder_is_the_engine_embedder_and_its_numbers_did_not_change():
    real_embedder()
    from patentflow.artsearch import vectors

    assert issubclass(vectors.QueryEncoder, OnnxEmbedder)
    assert vectors.QUERY_PREFIX == QUERY_PREFIX and vectors.DIM == 384
    encoder = vectors.QueryEncoder()
    texts = [
        "zeolite catalyst for methane conversion",
        "A membrane separates salt from water. " * 40,  # long enough to be padded against
        "x",
    ]
    for as_query in (True, False):
        old = old_query_encoder(vectors.model_dir(), texts, query=as_query)
        new = encoder.encode(texts, query=as_query)
        assert new.shape == (3, 384) and new.dtype == np.float32
        assert float(np.abs(old - new).max()) <= 1e-6
    # The default is still "this is a question".
    assert np.array_equal(encoder.encode(texts[:1]), encoder.encode(texts[:1], query=True))


def test_real_embedder_fits_the_interface_and_puts_like_with_like():
    embedder = real_embedder()
    assert isinstance(embedder, Embedder) and embedder.dimension == 384
    assert embedder.name.startswith("BAAI/bge-small-en-v1.5@")
    passages = [
        "The zeolite catalyst converts methane to methanol at 200 degrees Celsius.",
        "The reverse osmosis membrane removes sodium chloride from seawater.",
        "The committee met on Tuesday to discuss the parking rules.",
    ]
    vectors = embedder.embed(passages, role="passage")
    assert vectors.shape == (3, 384) and vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)
    question = embedder.embed(["How is salt taken out of sea water?"], role="query")[0]
    assert int(np.argmax(vectors @ question)) == 1
    # More texts than one batch, in mixed lengths: each vector lands on its own row.
    many = [passages[i % 3] + " extra" * (i % 5) for i in range(19)]
    together = embedder.embed(many, role="passage")
    alone = embedder.embed([many[7]], role="passage")[0]
    assert float(np.abs(together[7] - alone).max()) < 1e-4
    with pytest.raises(ValueError, match="role"):
        embedder.embed(["x"], role="title")  # type: ignore[arg-type]


def test_real_reranker_puts_the_answering_passage_first():
    if not reranker_status().startswith("INSTALLED"):
        pytest.skip(f"reranker {reranker_status()}")
    reranker = OnnxCrossEncoderReranker()
    assert isinstance(reranker, Reranker)
    a, b, c, d = four_chunks()
    first = [
        RetrievedChunk(chunk=chunk, score=1.0, rank=i, retriever="keyword")
        for i, chunk in enumerate([c, b, a, d], start=1)
    ]
    hits = reranker.rerank("What was heated in the furnace?", first, top_k=2)
    assert hits[0].chunk.chunk_id == a.chunk_id  # "Copper oxide powder was heated in the furnace."
    assert len(hits) == 2 and hits[0].score > hits[1].score
    assert hits[0].retriever == "keyword+rerank"
