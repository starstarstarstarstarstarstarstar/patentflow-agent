"""The eleven interfaces fit together: bytes in, a checked answer out, through stand-ins only.

This is the test of the DESIGN, written before any real part exists. If a real parser or store
later needs something an interface does not give it, the interface is changed here first and
this file shows whether the other parts still connect.
"""

import numpy as np
import pytest
from prooflayer_fakes import (
    BlockChunker,
    ExactQuoteVerifier,
    HashEmbedder,
    KeywordRetriever,
    MemoryKeywordIndex,
    MemoryStore,
    MemoryVectorIndex,
    ScriptedGenerator,
    ScriptedOcr,
    ShortestFirstReranker,
    TextParser,
)

from prooflayer import interfaces
from prooflayer.models import (
    AbstainReason,
    Answer,
    RetrievalQuery,
    SearchFilter,
    SupportStatus,
    chunk_problems,
)

FURNACE = (
    b"# Sintering\n\nThe pellet was sintered at 1070 C for 2 hours.\n\n"
    b"Density reached 96 percent of theory.\fNo lead was added."
)
COOKING = b"Bread is baked at 220 C for 30 minutes."


def build():
    """Ingest two small documents into two collections; return every part, wired up."""
    parser, chunker, embedder = TextParser(), BlockChunker(), HashEmbedder()
    store, keyword, vector = MemoryStore(), MemoryKeywordIndex(), MemoryVectorIndex()
    documents = [
        parser.parse(FURNACE, source_name="furnace.txt", collection="lab"),
        parser.parse(COOKING, source_name="bread.txt", collection="kitchen"),
    ]
    for document in documents:
        chunks = chunker.chunk(document)
        assert all(chunk_problems(c, document) == [] for c in chunks)
        store.save_document(document, chunks)
        keyword.add(chunks, collection=document.collection)
        vectors = embedder.embed([c.text for c in chunks], role="passage")
        vector.add(chunks, vectors, collection=document.collection)
    return documents, store, keyword, vector, embedder


def test_each_stand_in_fits_its_interface():
    _, store, keyword, vector, embedder = build()
    pairs = [
        (TextParser(), interfaces.Parser),
        (ScriptedOcr([]), interfaces.OcrEngine),
        (BlockChunker(), interfaces.Chunker),
        (embedder, interfaces.Embedder),
        (keyword, interfaces.KeywordIndex),
        (vector, interfaces.VectorIndex),
        (KeywordRetriever(keyword, store), interfaces.Retriever),
        (ShortestFirstReranker(), interfaces.Reranker),
        (ScriptedGenerator([]), interfaces.Generator),
        (ExactQuoteVerifier(), interfaces.Verifier),
        (store, interfaces.Store),
    ]
    for thing, interface in pairs:
        assert isinstance(thing, interface), f"{type(thing).__name__} is not a {interface.__name__}"
    # All eleven interfaces the specification names are covered, none twice.
    assert [i for _, i in pairs] == list(interfaces.INTERFACES) and len(pairs) == 11


def test_the_interface_check_can_say_no():
    class HalfAStore:
        def save_document(self, document, chunks):
            pass

    assert not isinstance(HalfAStore(), interfaces.Store)
    assert not isinstance(MemoryKeywordIndex(), interfaces.VectorIndex)  # no `dimension`
    assert not isinstance(object(), interfaces.Parser)


def test_a_question_goes_from_bytes_to_a_checked_answer():
    documents, store, keyword, _, _ = build()
    furnace = documents[0]
    retriever = KeywordRetriever(keyword, store)
    question = "At what temperature was the pellet sintered?"

    hits = retriever.retrieve(RetrievalQuery(text=question, top_k=3))
    assert hits[0].chunk.text == "The pellet was sintered at 1070 C for 2 hours."
    assert [h.rank for h in hits] == list(range(1, len(hits) + 1))
    assert {h.retriever for h in hits} == {"fake-keyword"}

    # The model "says" two things: one with a real quote, one with a quote it made up.
    generator = ScriptedGenerator(
        [
            ("The pellet was sintered at 1070 C.", "sintered at 1070 C"),
            ("The furnace was held under argon.", "held under flowing argon"),
        ]
    )
    draft = generator.generate(question, hits)
    assert draft.support is SupportStatus.unverified  # nothing has been checked yet
    assert all(not e.located for c in draft.claims for e in c.evidence)

    verifier = ExactQuoteVerifier()
    known = {h.chunk.chunk_id: h.chunk for h in hits}
    checked = [verifier.verify(claim, known) for claim in draft.claims]
    assert [c.support for c in checked] == [
        SupportStatus.supported,
        SupportStatus.invalid_citation,
    ]

    kept = [c for c in checked if c.support is SupportStatus.supported]
    answer = Answer.from_claims(
        answer_id=draft.answer_id,
        question=question,
        text=" ".join(c.statement for c in kept),
        claims=kept,
        dropped=[c for c in checked if c not in kept],
        retrieved=hits,
    )
    assert answer.support is SupportStatus.supported
    assert [c.statement for c in answer.dropped] == ["The furnace was held under argon."]
    assert answer.dropped[0].checks[0].detail == "quote not in chunk"

    # THE POINT OF THE WHOLE DESIGN: the citation is a place, and the place holds the quote.
    (evidence,) = answer.claims[0].evidence
    (span,) = evidence.spans
    stored = store.get_document(furnace.document_id)
    assert span.page_number == 1
    assert stored.span_text(span) == evidence.quote == "sintered at 1070 C"

    # And the answer survives being stored and read back.
    store.save_answer(answer)
    assert (
        Answer.model_validate_json(store.get_answer(answer.answer_id).model_dump_json()) == answer
    )


def test_a_claim_that_cites_an_unknown_chunk_is_an_invalid_citation():
    _, store, keyword, _, _ = build()
    hits = KeywordRetriever(keyword, store).retrieve(RetrievalQuery(text="pellet sintered"))
    draft = ScriptedGenerator([("It was sintered.", "sintered")]).generate("q", hits)
    checked = ExactQuoteVerifier().verify(draft.claims[0], {})
    assert checked.support is SupportStatus.invalid_citation
    assert checked.checks[0].detail == "chunk not known"


def test_nothing_retrieved_means_the_generator_abstains():
    _, store, keyword, _, _ = build()
    hits = KeywordRetriever(keyword, store).retrieve(RetrievalQuery(text="zebra migration"))
    assert hits == []
    answer = ScriptedGenerator([("x", "y")]).generate("Where do zebras go?", hits)
    assert answer.abstained and answer.abstain_reason is AbstainReason.no_evidence
    assert answer.claims == [] and answer.support is SupportStatus.unsupported


def test_a_search_stays_inside_its_collection_and_its_documents():
    documents, store, keyword, vector, embedder = build()
    furnace, bread = documents
    query = "temperature in C for hours or minutes"
    everywhere = keyword.search(query, top_k=10)
    kitchen = keyword.search(query, top_k=10, where=SearchFilter(collection="kitchen"))
    assert len(everywhere) > len(kitchen) == 1
    assert store.get_chunks([kitchen[0].chunk_id])[0].document_id == bread.document_id

    q = embedder.embed(["baked bread"], role="query")[0]
    only_furnace = vector.search(
        q, top_k=10, where=SearchFilter(document_ids=[furnace.document_id])
    )
    ids = {c.chunk_id for c in store.chunks_of(furnace.document_id)}
    assert only_furnace and {h.chunk_id for h in only_furnace} <= ids
    # Without the filter the bread chunk is the nearest vector: it shares both words.
    best = vector.search(q, top_k=1)[0]
    assert store.get_chunks([best.chunk_id])[0].document_id == bread.document_id


def test_embeddings_have_the_promised_shape():
    embedder = HashEmbedder()
    vectors = embedder.embed(["one text", "another text here", ""], role="passage")
    assert vectors.shape == (3, embedder.dimension) and vectors.dtype == np.float32
    assert np.linalg.norm(vectors[0]) == pytest.approx(1.0)
    assert np.linalg.norm(vectors[2]) == 0.0  # a text with no words has no direction
    # The same text gives the same vector in every run (no built-in hash()).
    assert np.array_equal(
        vectors, embedder.embed(["one text", "another text here", ""], role="passage")
    )


def test_saving_twice_makes_no_duplicates_and_deleting_takes_the_chunks_along():
    documents, store, keyword, vector, _ = build()
    furnace = documents[0]
    chunks = store.chunks_of(furnace.document_id)
    store.save_document(furnace, chunks)
    assert len(store.list_documents()) == 2
    assert [d.source_name for d in store.list_documents(collection="lab")] == ["furnace.txt"]
    assert store.chunks_of(furnace.document_id) == chunks

    assert store.delete_document(furnace.document_id) is True
    assert store.delete_document(furnace.document_id) is False
    assert store.get_document(furnace.document_id) is None
    assert store.chunks_of(furnace.document_id) == []
    assert store.get_chunks([c.chunk_id for c in chunks]) == []
    keyword.remove_document(furnace.document_id)
    vector.remove_document(furnace.document_id)
    assert keyword.search("pellet sintered density lead", top_k=10) == []
    assert len(vector.search(np.ones(32, dtype=np.float32), top_k=10)) == 1


def test_a_reranker_may_reorder_and_renumbers_the_ranks():
    _, store, keyword, _, _ = build()
    hits = KeywordRetriever(keyword, store).retrieve(
        RetrievalQuery(text="pellet sintered density lead added", top_k=5)
    )
    assert len(hits) == 3
    again = ShortestFirstReranker().rerank("q", hits, top_k=2)
    assert [h.chunk.text for h in again] == [
        "No lead was added.",
        "Density reached 96 percent of theory.",
    ]
    assert [h.rank for h in again] == [1, 2]
    assert again[0].retriever == "fake-keyword+fake-shortest-first"


def test_ocr_lines_carry_a_box_and_a_confidence():
    lines = ScriptedOcr(["first line", "second line"]).read(b"not really a picture")
    assert [line.text for line in lines] == ["first line", "second line"]
    assert lines[1].bbox.y0 > lines[0].bbox.y0 and lines[0].confidence == 0.9


def test_a_parser_refuses_bytes_it_cannot_read():
    with pytest.raises(ValueError, match="not UTF-8"):
        TextParser().parse(b"\xff\xfe\x00bad", source_name="broken.txt")
