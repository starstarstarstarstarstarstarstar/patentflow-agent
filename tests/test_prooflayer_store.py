"""One suite for both store back ends.

Every test that takes `prooflayer_store` runs on SQLite and on PostgreSQL. The tests at the
bottom are for one back end only and say so in their name.
"""

import numpy as np
import pytest
import sqlalchemy as sa
from prooflayer_docs import cookbook, heading, made_document, para, sentences

from prooflayer.chunk import StructureChunker
from prooflayer.ingest import PlainTextParser
from prooflayer.interfaces import KeywordIndex, Store, VectorIndex
from prooflayer.models import (
    SPAN_JOIN,
    AbstainReason,
    Answer,
    Claim,
    Evidence,
    SearchFilter,
    SupportStatus,
    chunk_problems,
)
from prooflayer.store import SqliteStore, query_words, schema
from prooflayer.store.base import chunk_hash, unit_vectors

DIM = schema.DEFAULT_VECTOR_DIMENSION
CHUNKER = StructureChunker(max_chars=300, overlap_chars=60)


def axis(*positions: int) -> np.ndarray:
    """A vector of 384 numbers that points along the given axes (not yet of length 1)."""
    vector = np.zeros(DIM, dtype=np.float32)
    vector[list(positions)] = 1.0
    return vector


def saved(store, document=None, chunker=CHUNKER):
    document = document or cookbook()
    chunks = chunker.chunk(document)
    store.save_document(document, chunks)
    return document, chunks


def answer_citing(chunk, answer_id="ans_1") -> Answer:
    """A stored answer with one supported claim whose quote is the first 20 characters of a chunk."""
    evidence = Evidence(
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        quote=chunk.text[:20],
        spans=chunk.locate(0, 20),
    )
    claim = Claim(claim_id=f"clm_{answer_id}", statement="A made statement.", evidence=[evidence])
    claim = claim.with_verdict(SupportStatus.supported, verifier="test/1")
    return Answer.from_claims(
        answer_id=answer_id, question="A made question?", text="A made answer.", claims=[claim]
    )


# ------------------------------------------------------------------------------ round trip


def test_a_document_and_its_chunks_come_back_exactly_as_saved(prooflayer_store):
    document, chunks = saved(prooflayer_store)
    assert prooflayer_store.get_document(document.document_id) == document
    assert prooflayer_store.chunks_of(document.document_id) == chunks
    wanted = [chunks[2].chunk_id, "chk_not_there", chunks[0].chunk_id]
    assert prooflayer_store.get_chunks(wanted) == [chunks[2], chunks[0]]
    assert prooflayer_store.get_document("doc_not_there") is None
    assert prooflayer_store.chunks_of("doc_not_there") == []


def test_every_stored_chunk_reads_back_from_the_stored_document_at_its_spans(prooflayer_store):
    # The promise of the whole step, checked on what the DATABASE gives back, not on the
    # objects that went in. The paragraph with unusual characters is there on purpose: a
    # database that counted bytes instead of characters would shift every offset after it.
    document = made_document(
        [
            [
                heading("Résumé"),
                para("Density 5.1 g/cm³ at 1070 °C in the α-phase 😀 was found."),
                para(sentences(12)),
            ],
            [para(sentences(4, "disc"))],
        ]
    )
    saved(prooflayer_store, document)
    stored_document = prooflayer_store.get_document(document.document_id)
    stored_chunks = prooflayer_store.chunks_of(document.document_id)
    assert len(stored_chunks) >= 4
    assert [p for c in stored_chunks for p in chunk_problems(c, stored_document)] == []

    # The same again with nothing but SQL: cut each span out of the stored page text.
    with prooflayer_store._engine.connect() as conn:
        for chunk in stored_chunks:
            pieces = [
                conn.execute(
                    sa.text(
                        "SELECT substr(text, :start, :length) FROM pages "
                        "WHERE document_id = :d AND page_number = :p"
                    ),
                    {
                        "start": span.char_start + 1,  # SQL counts characters from 1
                        "length": span.char_end - span.char_start,
                        "d": span.document_id,
                        "p": span.page_number,
                    },
                ).scalar_one()
                for span in chunk.spans
            ]
            assert SPAN_JOIN.join(pieces) == chunk.text


def test_a_chunk_whose_text_is_not_at_its_spans_is_refused_and_nothing_is_saved(prooflayer_store):
    document = cookbook()
    chunks = CHUNKER.chunk(document)
    span = chunks[1].spans[0]
    moved = span.model_copy(
        update={"char_start": span.char_start + 1, "char_end": span.char_end + 1}
    )
    chunks[1] = chunks[1].model_copy(update={"spans": [moved, *chunks[1].spans[1:]]})
    with pytest.raises(ValueError, match="not the text at its spans"):
        prooflayer_store.save_document(document, chunks)
    assert set(prooflayer_store.counts().values()) == {0}

    other = cookbook(seed="other")
    with pytest.raises(ValueError, match="another document"):
        prooflayer_store.save_document(document, CHUNKER.chunk(other))


def test_a_save_that_fails_half_way_leaves_nothing_behind(prooflayer_store, monkeypatch):
    document = cookbook()

    def broken(conn, chunks):
        raise RuntimeError("the keyword index broke")

    monkeypatch.setattr(prooflayer_store, "_keyword_write", broken)
    with pytest.raises(RuntimeError):
        prooflayer_store.save_document(document, CHUNKER.chunk(document))
    monkeypatch.undo()
    # The document row and the pages were written before the failure. All of it is undone.
    assert set(prooflayer_store.counts().values()) == {0}


# -------------------------------------------------------------- the same file, twice


def test_ingesting_the_same_file_twice_makes_no_duplicates(prooflayer_store):
    data = ("Sintering\n\n" + sentences(14) + "\n\n" + sentences(5, "disc")).encode()

    def ingest():
        document = PlainTextParser().parse(data, source_name="notes.txt")
        chunks = CHUNKER.chunk(document)
        prooflayer_store.save_document(document, chunks)
        return document, chunks

    first, chunks = ingest()
    vectors = np.stack([axis(i) for i in range(len(chunks))])
    prooflayer_store.vector_index.add(chunks, vectors, collection="default")
    prooflayer_store.save_answer(answer_citing(chunks[0]))
    before = prooflayer_store.counts()
    assert before["documents"] == 1 and before["chunks"] == len(chunks) > 3
    assert before["keyword_entries"] == before["vectors"] == len(chunks)

    second, _ = ingest()
    assert second.document_id == first.document_id
    assert second.created_at != first.created_at  # parsed at another moment
    assert prooflayer_store.counts() == before  # vectors and the answer are still there
    # It is the same document, so it keeps the time it was first stored.
    assert prooflayer_store.get_document(first.document_id) == first
    hits = prooflayer_store.keyword_index.search("sintered pellet", top_k=50)
    assert len(hits) == len({h.chunk_id for h in hits})


def test_saving_again_with_other_chunks_replaces_the_old_ones_and_what_hung_on_them(
    prooflayer_store,
):
    document, old = saved(prooflayer_store)
    prooflayer_store.vector_index.add(
        old, np.stack([axis(i) for i in range(len(old))]), collection="default"
    )
    prooflayer_store.save_answer(answer_citing(old[0]))

    new = StructureChunker(max_chars=500, overlap_chars=0).chunk(document)
    assert not {c.chunk_id for c in old} & {c.chunk_id for c in new}
    prooflayer_store.save_document(document, new)
    counts = prooflayer_store.counts()
    assert counts["documents"] == 1 and counts["chunks"] == len(new)
    assert counts["keyword_entries"] == len(new)
    assert counts["vectors"] == 0  # they belonged to chunks that are gone
    assert counts["answers"] == 0 and counts["answer_sources"] == 0  # it quoted a gone chunk
    assert prooflayer_store.chunks_of(document.document_id) == new


# ----------------------------------------------------------------------------- deleting


def test_deleting_a_document_takes_everything_that_hangs_on_it_and_nothing_else(
    prooflayer_store,
):
    document, chunks = saved(prooflayer_store)
    other, other_chunks = saved(prooflayer_store, cookbook(collection="second"))
    for doc, its in ((document, chunks), (other, other_chunks)):
        prooflayer_store.vector_index.add(
            its, np.stack([axis(i) for i in range(len(its))]), collection=doc.collection
        )
    prooflayer_store.save_answer(answer_citing(chunks[0], "ans_first"))
    prooflayer_store.save_answer(answer_citing(other_chunks[0], "ans_other"))
    assert prooflayer_store.counts()["documents"] == 2

    assert prooflayer_store.delete_document(document.document_id) is True
    assert prooflayer_store.counts() == {
        "documents": 1,
        "pages": 2,
        "chunks": len(other_chunks),
        "answers": 1,
        "answer_sources": 1,
        "keyword_entries": len(other_chunks),
        "vectors": len(other_chunks),
    }
    assert prooflayer_store.get_document(document.document_id) is None
    assert prooflayer_store.get_answer("ans_first") is None
    assert prooflayer_store.get_answer("ans_other") is not None
    assert prooflayer_store.get_document(other.document_id) == other
    assert prooflayer_store.delete_document(document.document_id) is False


# ----------------------------------------------------------------------- keyword search


def test_keyword_search_finds_the_chunk_that_has_the_words(prooflayer_store):
    document, chunks = saved(prooflayer_store)
    index = prooflayer_store.keyword_index
    by_id = {c.chunk_id: c for c in chunks}

    hits = index.search("Why was the furnace cooled slowly?", top_k=3)
    assert "furnace was cooled slowly" in by_id[hits[0].chunk_id].text
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)
    assert all(h.score > 0 for h in hits)

    # A word in another form is still found ("crack" for "cracking").
    assert "did not crack" in by_id[index.search("cracking", top_k=1)[0].chunk_id].text
    # Words of a heading find the chunks under it, though the heading is not in their text.
    under_results = {c.chunk_id for c in chunks if "Results" in c.heading_path}
    assert (
        under_results and {h.chunk_id for h in index.search("results", top_k=10)} == under_results
    )
    # The table is found by a cell.
    assert by_id[index.search("1100", top_k=1)[0].chunk_id].kind.value == "table"

    assert len(index.search("sintered pellet", top_k=2)) == 2
    assert index.search("zirconium", top_k=5) == []
    assert index.search("", top_k=5) == [] and index.search("?!", top_k=5) == []


def test_a_query_full_of_search_operators_is_just_words(prooflayer_store):
    saved(prooflayer_store)
    index = prooflayer_store.keyword_index
    for query in [
        'furnace" OR (',
        "NEAR(furnace AND",
        "furnace & ! | :* <->",
        "'; DROP TABLE x; --",
    ]:
        index.search(query, top_k=3)  # must not raise
    assert query_words('The "Furnace", the furnace!') == ["the", "furnace"]


def test_search_is_limited_by_collection_and_by_document(prooflayer_store):
    first, _ = saved(prooflayer_store, cookbook(collection="alice"))
    second, _ = saved(prooflayer_store, cookbook(collection="bob"))
    assert first.document_id != second.document_id
    index = prooflayer_store.keyword_index

    def documents_found(where):
        hits = index.search("furnace pellets", top_k=50, where=where)
        return {c.document_id for c in prooflayer_store.get_chunks([h.chunk_id for h in hits])}

    assert documents_found(None) == {first.document_id, second.document_id}
    assert documents_found(SearchFilter(collection="bob")) == {second.document_id}
    assert documents_found(SearchFilter(document_ids=[first.document_id])) == {first.document_id}
    assert (
        documents_found(SearchFilter(collection="bob", document_ids=[first.document_id])) == set()
    )
    assert documents_found(SearchFilter(document_ids=[])) == set()
    assert [d.document_id for d in prooflayer_store.list_documents(collection="alice")] == [
        first.document_id
    ]
    assert prooflayer_store.list_documents(collection="alice") == [first.summary()]
    assert len(prooflayer_store.list_documents()) == 2


def test_the_keyword_index_can_be_emptied_and_filled_again_without_duplicates(prooflayer_store):
    document, chunks = saved(prooflayer_store)
    index = prooflayer_store.keyword_index
    index.remove_document(document.document_id)
    assert index.search("furnace", top_k=5) == []
    assert prooflayer_store.counts()["chunks"] == len(chunks)  # the chunks themselves stay
    index.add(chunks, collection="default")
    index.add(chunks, collection="default")
    assert prooflayer_store.counts()["keyword_entries"] == len(chunks)
    assert len(index.search("furnace", top_k=50)) == len(
        {h.chunk_id for h in index.search("furnace", top_k=50)}
    )


# ------------------------------------------------------------------------ vector search


def test_vector_search_returns_the_nearest_first_with_the_cosine_as_score(prooflayer_store):
    document, chunks = saved(prooflayer_store)
    a, b, c = chunks[:3]
    index = prooflayer_store.vector_index
    # By hand: a points along axis 0, b along axis 1, c half way between them. Seen from
    # axis 0 the cosines are 1, 0 and 1/sqrt(2) = 0.7071. `3 * axis(0)` is on purpose not of
    # length 1: the store must scale it.
    index.add([a, b, c], np.stack([3 * axis(0), axis(1), axis(0, 1)]), collection="default")
    hits = index.search(axis(0), top_k=3)
    assert [h.chunk_id for h in hits] == [a.chunk_id, c.chunk_id, b.chunk_id]
    assert [round(h.score, 4) for h in hits] == [1.0, 0.7071, 0.0]
    assert [h.chunk_id for h in index.search(axis(1), top_k=1)] == [b.chunk_id]
    assert index.dimension == DIM

    # Adding again replaces: a now points along axis 5.
    index.add([a], axis(5).reshape(1, -1), collection="default")
    assert prooflayer_store.counts()["vectors"] == 3
    assert [h.chunk_id for h in index.search(axis(0), top_k=1)] == [c.chunk_id]

    index.remove_document(document.document_id)
    assert index.search(axis(0), top_k=3) == []
    assert prooflayer_store.counts()["chunks"] == len(chunks)


def test_vector_search_is_limited_by_collection_and_by_document(prooflayer_store):
    first, first_chunks = saved(prooflayer_store, cookbook(collection="alice"))
    second, second_chunks = saved(prooflayer_store, cookbook(collection="bob"))
    index = prooflayer_store.vector_index
    index.add(first_chunks[:2], np.stack([axis(0), axis(1)]), collection="alice")
    index.add(second_chunks[:2], np.stack([axis(0, 2), axis(1)]), collection="bob")
    everywhere = index.search(axis(0), top_k=10)
    assert len(everywhere) == 4 and everywhere[0].chunk_id == first_chunks[0].chunk_id
    in_bob = index.search(axis(0), top_k=10, where=SearchFilter(collection="bob"))
    assert [h.chunk_id for h in in_bob] == [second_chunks[0].chunk_id, second_chunks[1].chunk_id]
    one = index.search(axis(0), top_k=1, where=SearchFilter(document_ids=[second.document_id]))
    assert [h.chunk_id for h in one] == [second_chunks[0].chunk_id]


def test_vectors_that_cannot_be_right_are_refused(prooflayer_store):
    document, chunks = saved(prooflayer_store)
    index = prooflayer_store.vector_index
    with pytest.raises(ValueError, match="shape"):
        index.add(chunks[:2], np.ones((2, 7), dtype=np.float32), collection="default")
    with pytest.raises(ValueError, match="shape"):
        index.add(chunks[:2], axis(0).reshape(1, -1), collection="default")
    with pytest.raises(ValueError, match="zeros"):
        index.add(chunks[:1], np.zeros((1, DIM), dtype=np.float32), collection="default")
    with pytest.raises(ValueError, match="not finite"):
        index.add(chunks[:1], np.full((1, DIM), np.nan, dtype=np.float32), collection="default")
    with pytest.raises(ValueError, match="collection"):
        index.add(chunks[:1], axis(0).reshape(1, -1), collection="somewhere-else")
    unsaved = CHUNKER.chunk(cookbook(seed="never-saved"))
    with pytest.raises(ValueError, match="not in the store"):
        index.add(unsaved[:1], axis(0).reshape(1, -1), collection="default")
    assert prooflayer_store.counts()["vectors"] == 0


# ------------------------------------------------------------------------------ answers


def test_answers_come_back_exactly_and_saving_again_replaces(prooflayer_store):
    document, chunks = saved(prooflayer_store)
    answer = answer_citing(chunks[0])
    prooflayer_store.save_answer(answer)
    prooflayer_store.save_answer(answer)
    assert prooflayer_store.get_answer(answer.answer_id) == answer
    assert prooflayer_store.counts()["answers"] == 1
    refusal = Answer.abstain(
        answer_id="ans_none",
        question="What is not in the documents?",
        reason=AbstainReason.no_evidence,
    )
    prooflayer_store.save_answer(refusal)
    assert prooflayer_store.get_answer("ans_none") == refusal
    assert prooflayer_store.get_answer("ans_not_there") is None
    # The stored citation still points at real text of the stored document.
    stored = prooflayer_store.get_answer(answer.answer_id).claims[0].evidence[0]
    page_text = prooflayer_store.get_document(document.document_id).span_text(stored.spans[0])
    assert page_text == stored.quote


def test_the_store_and_its_two_indexes_fit_the_interfaces(prooflayer_store):
    assert isinstance(prooflayer_store, Store)
    assert isinstance(prooflayer_store.keyword_index, KeywordIndex)
    assert isinstance(prooflayer_store.vector_index, VectorIndex)


# ------------------------------------------------------------- without a database at all


def test_unit_vectors_and_the_chunk_checksum():
    scaled = unit_vectors(np.array([[3.0, 4.0]]), 1, 2)
    assert scaled.dtype == np.float32 and np.allclose(scaled, [[0.6, 0.8]])  # 3-4-5 triangle
    chunks = CHUNKER.chunk(cookbook())
    assert chunk_hash(chunks[0]) == chunk_hash(chunks[0].model_copy())
    assert chunk_hash(chunks[0]) != chunk_hash(chunks[0].model_copy(update={"ordinal": 99}))


# ---------------------------------------------------------------------------- SQLite only


def test_sqlite_a_file_keeps_its_documents_and_refuses_another_vector_length(tmp_path):
    path = tmp_path / "kept.sqlite3"
    first = SqliteStore(path, dimension=8)
    document, chunks = saved(first)
    first.close()
    again = SqliteStore(path, dimension=8)
    assert again.get_document(document.document_id) == document
    assert again.chunks_of(document.document_id) == chunks
    again.close()
    with pytest.raises(ValueError, match="vector_dimension = 8"):
        SqliteStore(path)


def test_sqlite_in_memory_store_works_and_has_foreign_keys_switched_on():
    store = SqliteStore(":memory:", dimension=4)
    document, chunks = saved(store)
    with store._engine.connect() as conn:
        assert conn.execute(sa.text("PRAGMA foreign_keys")).scalar_one() == 1
    assert store.delete_document(document.document_id) and store.counts()["chunks"] == 0
    store.close()


# ------------------------------------------------------------------------ PostgreSQL only


@pytest.mark.filterwarnings("ignore:Did not recognize type 'vector'")
def test_postgres_the_migration_and_the_python_tables_agree(postgres_url):
    # The migration is written by hand and `schema.py` is written by hand. If one gets a
    # column the other lacks, saving would fail only in production. Compare them here.
    engine = sa.create_engine(postgres_url)
    inspector = sa.inspect(engine)
    in_database = {
        table: {column["name"] for column in inspector.get_columns(table)}
        for table in inspector.get_table_names()
    }
    engine.dispose()
    for table in schema.SHARED_TABLES:
        extra = {"search"} if table.name == "chunks" else set()
        assert in_database[table.name] == {c.name for c in table.columns} | extra, table.name
    assert in_database["chunk_vectors"] == {"chunk_id", "embedding"}
    assert set(in_database) == {t.name for t in schema.SHARED_TABLES} | {
        "chunk_vectors",
        "alembic_version",
    }


def test_postgres_upgrade_can_be_run_again_and_a_database_that_is_behind_is_refused(
    postgres_url, monkeypatch
):
    from prooflayer.store import postgres

    assert postgres.upgrade(postgres_url) == "0001"
    store = postgres.PostgresStore(postgres_url)
    assert store.dimension == 384
    store.close()
    monkeypatch.setattr(postgres, "head_revision", lambda: "9999")
    with pytest.raises(RuntimeError, match="python -m prooflayer.store upgrade"):
        postgres.PostgresStore(postgres_url)


def test_postgres_a_vector_written_as_text_reads_back_as_the_same_float32():
    from prooflayer.store.postgres import vector_text

    rng = np.random.default_rng(7)
    vector = rng.standard_normal(DIM).astype(np.float32)
    parsed = np.array([float(x) for x in vector_text(vector)[1:-1].split(",")], dtype=np.float32)
    assert np.array_equal(parsed, vector)
