"""Everything the two stores do the same way: saving, loading, replacing, deleting.

`SqlStore` is written against the shared tables in `schema.py`. The two back ends
(`SqliteStore`, `PostgresStore`) inherit it and fill in the six small methods that differ:
how keywords are indexed and searched, and how vectors are kept and searched.

Three rules this file keeps, each with a test in `tests/test_prooflayer_store.py`:

1. **One transaction per call.** `with self._engine.begin() as conn:` opens a transaction and
   commits it at the end of the block, or rolls everything back if an error is raised inside.
   So a document is never half saved: its pages, chunks and keyword entries arrive together.
2. **Saving the same document again makes no duplicates.** The document id is made from the
   file's bytes, so the second save finds the first and replaces it. Chunks that did not
   change are left alone, with their vectors.
3. **The store refuses a chunk whose text is not at its spans.** The check that the chunker's
   tests run (`chunk_problems`) runs again at the door of the store.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Sequence
from typing import Any

import numpy as np
import sqlalchemy as sa

from prooflayer.models import (
    Answer,
    Chunk,
    Document,
    DocumentSummary,
    IndexHit,
    Page,
    SearchFilter,
    chunk_problems,
)
from prooflayer.store import schema

HEADING_JOIN = " > "
MAX_QUERY_WORDS = 64
_WORD = re.compile(r"\w+")


def query_words(query: str) -> list[str]:
    """The words of a search query: lower case, each once, in the order they came.

    Both databases have a query language of their own (`AND`, `NEAR`, `"..."`, `&`, `!`). A
    question typed by a person, or written by a model, is not in that language: a stray quote
    mark would be a syntax error. So the query is reduced to plain words here, and each back
    end builds a safe "any of these words" query from them.
    """
    seen: dict[str, None] = {}
    for word in _WORD.findall(query.lower()):
        seen.setdefault(word)
    return list(seen)[:MAX_QUERY_WORDS]


def chunk_hash(chunk: Chunk) -> str:
    """A checksum of everything in a chunk. Two chunks with the same checksum are the same."""
    canonical = json.dumps(chunk.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def unit_vectors(vectors: np.ndarray, count: int, dimension: int) -> np.ndarray:
    """Check a block of vectors and scale each to length 1, as float32.

    With every stored vector of length 1, the cosine similarity of two of them is just their
    dot product. A vector of all zeros has no direction and is refused.
    """
    array = np.asarray(vectors, dtype=np.float32)
    if array.ndim == 1 and count == 1:
        array = array.reshape(1, -1)
    if array.shape != (count, dimension):
        raise ValueError(
            f"expected {count} vectors of {dimension} numbers, got an array of shape {array.shape}"
        )
    if not np.isfinite(array).all():
        raise ValueError("a vector holds a number that is not finite (nan or inf)")
    lengths = np.linalg.norm(array, axis=1, keepdims=True)
    if (lengths == 0).any():
        raise ValueError("a vector of all zeros has no direction and cannot be searched")
    return (array / lengths).astype(np.float32)


def batched(items: Sequence[str], size: int = 500) -> Iterator[list[str]]:
    """Cut a long list of ids into lists of 500: a database limits how many values one
    statement may carry."""
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


class StoreKeywordIndex:
    """The store's keyword search, seen through the `KeywordIndex` interface."""

    def __init__(self, store: SqlStore) -> None:
        self._store = store

    def add(self, chunks: Sequence[Chunk], *, collection: str) -> None:
        self._store._index_add(chunks, collection, vectors=None)

    def search(
        self, query: str, *, top_k: int, where: SearchFilter | None = None
    ) -> list[IndexHit]:
        words = query_words(query)
        if not words or top_k < 1:
            return []
        with self._store._engine.connect() as conn:
            return self._store._keyword_search(conn, words, top_k, where or SearchFilter())

    def remove_document(self, document_id: str) -> None:
        with self._store._engine.begin() as conn:
            self._store._keyword_remove_document(conn, document_id)


class StoreVectorIndex:
    """The store's nearest-vector search, seen through the `VectorIndex` interface."""

    def __init__(self, store: SqlStore) -> None:
        self._store = store

    @property
    def dimension(self) -> int:
        return self._store.dimension

    def add(self, chunks: Sequence[Chunk], vectors: np.ndarray, *, collection: str) -> None:
        self._store._index_add(chunks, collection, vectors=vectors)

    def search(
        self, vector: np.ndarray, *, top_k: int, where: SearchFilter | None = None
    ) -> list[IndexHit]:
        if top_k < 1:
            return []
        query = unit_vectors(vector, 1, self.dimension)[0]
        with self._store._engine.begin() as conn:
            return self._store._vector_search(conn, query, top_k, where or SearchFilter())

    def remove_document(self, document_id: str) -> None:
        with self._store._engine.begin() as conn:
            self._store._vector_remove_document(conn, document_id)


class SqlStore:
    """The `Store` interface on a SQL database. Use `SqliteStore` or `PostgresStore`.

    Why the two indexes are separate small objects (`store.keyword_index`,
    `store.vector_index`) and not methods of this class: the `KeywordIndex` and `VectorIndex`
    interfaces both have a method called `add` and one called `search`, with different
    arguments. One class cannot have two methods of the same name. The two objects share this
    store's database connection, so rows and index entries still change in one transaction.
    """

    dimension: int

    def __init__(self, engine: sa.Engine, dimension: int) -> None:
        self._engine = engine
        self.dimension = dimension
        self.keyword_index = StoreKeywordIndex(self)
        self.vector_index = StoreVectorIndex(self)

    # ------------------------------------------------------------------------- documents

    def save_document(self, document: Document, chunks: Sequence[Chunk]) -> None:
        self._refuse_unsound(document, chunks)
        incoming = {chunk.chunk_id: chunk_hash(chunk) for chunk in chunks}
        with self._engine.begin() as conn:
            before = conn.execute(
                sa.select(
                    schema.documents.c.sha256,
                    schema.documents.c.parser,
                    schema.documents.c.created_at,
                ).where(schema.documents.c.document_id == document.document_id)
            ).first()
            row = {
                "document_id": document.document_id,
                "collection": document.collection,
                "title": document.title,
                "source_name": document.source_name,
                "media_type": document.media_type,
                "sha256": document.sha256,
                "parser": document.parser,
                "page_count": len(document.pages),
                "metadata": dict(document.metadata),
                "created_at": document.created_at,
            }
            if before is None:
                conn.execute(sa.insert(schema.documents), [row])
            else:
                # The same bytes read by the same parser are the same document: it keeps the
                # time it was FIRST stored. Anything else is a new reading with a new time.
                if (before.sha256, before.parser) == (document.sha256, document.parser):
                    row["created_at"] = before.created_at
                conn.execute(
                    sa.update(schema.documents)
                    .where(schema.documents.c.document_id == document.document_id)
                    .values(row)
                )
                conn.execute(
                    sa.delete(schema.pages).where(
                        schema.pages.c.document_id == document.document_id
                    )
                )
            conn.execute(
                sa.insert(schema.pages),
                [
                    {
                        "document_id": document.document_id,
                        "page_number": page.page_number,
                        "text": page.text,
                        "layout": page.model_dump(mode="json", exclude={"text"}),
                    }
                    for page in document.pages
                ],
            )

            stored = dict(
                conn.execute(
                    sa.select(schema.chunks.c.chunk_id, schema.chunks.c.content_hash).where(
                        schema.chunks.c.document_id == document.document_id
                    )
                ).all()
            )
            # A stored chunk is stale when the new save does not have it, or has it changed.
            stale = [cid for cid, digest in stored.items() if incoming.get(cid) != digest]
            self._delete_chunks(conn, stale)
            unchanged = set(stored) - set(stale)
            fresh = [c for c in chunks if c.chunk_id not in unchanged]
            if fresh:
                conn.execute(sa.insert(schema.chunks), [self._chunk_row(c) for c in fresh])
                self._keyword_write(conn, fresh)

    def get_document(self, document_id: str) -> Document | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(schema.documents).where(schema.documents.c.document_id == document_id)
            ).first()
            if row is None:
                return None
            page_rows = conn.execute(
                sa.select(schema.pages.c.text, schema.pages.c.layout)
                .where(schema.pages.c.document_id == document_id)
                .order_by(schema.pages.c.page_number)
            ).all()
        # Building the models again runs their rules again: a page whose blocks no longer
        # match its text would fail here instead of being handed on.
        return Document(
            document_id=row.document_id,
            collection=row.collection,
            title=row.title,
            source_name=row.source_name,
            media_type=row.media_type,
            sha256=row.sha256,
            parser=row.parser,
            pages=[Page.model_validate({**p.layout, "text": p.text}) for p in page_rows],
            metadata=row._mapping["metadata"],
            created_at=row.created_at,
        )

    def list_documents(self, *, collection: str | None = None) -> list[DocumentSummary]:
        d = schema.documents.c
        query = sa.select(
            d.document_id,
            d.collection,
            d.title,
            d.source_name,
            d.media_type,
            d.sha256,
            d.page_count,
            d.created_at,
        ).order_by(d.created_at, d.document_id)
        if collection is not None:
            query = query.where(d.collection == collection)
        with self._engine.connect() as conn:
            return [DocumentSummary(**row._mapping) for row in conn.execute(query)]

    def delete_document(self, document_id: str) -> bool:
        with self._engine.begin() as conn:
            found = conn.execute(
                sa.select(schema.documents.c.document_id).where(
                    schema.documents.c.document_id == document_id
                )
            ).first()
            if found is None:
                return False
            # An answer that quotes this document would be left pointing at text that is
            # gone. It goes with the document.
            conn.execute(
                sa.delete(schema.answers).where(
                    schema.answers.c.answer_id.in_(
                        sa.select(schema.answer_sources.c.answer_id).where(
                            schema.answer_sources.c.document_id == document_id
                        )
                    )
                )
            )
            self._keyword_remove_document(conn, document_id)
            # Pages, chunks and (through the chunks) vectors go by ON DELETE CASCADE.
            conn.execute(
                sa.delete(schema.documents).where(schema.documents.c.document_id == document_id)
            )
        return True

    # ---------------------------------------------------------------------------- chunks

    def get_chunks(self, chunk_ids: Sequence[str]) -> list[Chunk]:
        found: dict[str, Chunk] = {}
        with self._engine.connect() as conn:
            for batch in batched(list(dict.fromkeys(chunk_ids))):
                rows = conn.execute(
                    sa.select(schema.chunks.c.text, schema.chunks.c.body).where(
                        schema.chunks.c.chunk_id.in_(batch)
                    )
                )
                for row in rows:
                    chunk = Chunk.model_validate({**row.body, "text": row.text})
                    found[chunk.chunk_id] = chunk
        return [found[cid] for cid in chunk_ids if cid in found]

    def chunks_of(self, document_id: str) -> list[Chunk]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(schema.chunks.c.text, schema.chunks.c.body)
                .where(schema.chunks.c.document_id == document_id)
                .order_by(schema.chunks.c.ordinal)
            ).all()
        return [Chunk.model_validate({**row.body, "text": row.text}) for row in rows]

    # --------------------------------------------------------------------------- answers

    def save_answer(self, answer: Answer) -> None:
        sources: dict[str, str] = {}  # chunk id -> document id, for every chunk the answer shows
        for claim in [*answer.claims, *answer.dropped]:
            for evidence in claim.evidence:
                sources[evidence.chunk_id] = evidence.document_id
        for hit in answer.retrieved:
            sources[hit.chunk.chunk_id] = hit.chunk.document_id
        with self._engine.begin() as conn:
            conn.execute(
                sa.delete(schema.answers).where(schema.answers.c.answer_id == answer.answer_id)
            )
            conn.execute(
                sa.insert(schema.answers),
                [
                    {
                        "answer_id": answer.answer_id,
                        "question": answer.question,
                        "support": answer.support.value,
                        "abstained": answer.abstained,
                        "created_at": answer.created_at,
                        "body": answer.model_dump(mode="json"),
                    }
                ],
            )
            if sources:
                conn.execute(
                    sa.insert(schema.answer_sources),
                    [
                        {"answer_id": answer.answer_id, "chunk_id": cid, "document_id": did}
                        for cid, did in sources.items()
                    ],
                )

    def get_answer(self, answer_id: str) -> Answer | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(schema.answers.c.body).where(schema.answers.c.answer_id == answer_id)
            ).first()
        return None if row is None else Answer.model_validate(row.body)

    # ----------------------------------------------------------------------------- other

    def counts(self) -> dict[str, int]:
        """How many rows of each kind the store holds. Used by the tests that prove "no
        duplicates" and "delete takes everything along", and handy when something looks off."""
        with self._engine.connect() as conn:
            found = {
                table.name: conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
                for table in schema.SHARED_TABLES
            }
            found["keyword_entries"] = self._keyword_count(conn)
            found["vectors"] = self._vector_count(conn)
        return found

    def close(self) -> None:
        self._engine.dispose()

    # ------------------------------------------------------------------ shared machinery

    @staticmethod
    def _refuse_unsound(document: Document, chunks: Sequence[Chunk]) -> None:
        problems: list[str] = []
        ids = [chunk.chunk_id for chunk in chunks]
        if len(set(ids)) != len(ids):
            problems.append("two chunks have the same id")
        for chunk in chunks:
            if chunk.document_id != document.document_id:
                problems.append(f"chunk {chunk.chunk_id} belongs to another document")
            else:
                problems.extend(chunk_problems(chunk, document))
        if problems:
            more = f" (and {len(problems) - 3} more)" if len(problems) > 3 else ""
            raise ValueError("refused to save: " + "; ".join(problems[:3]) + more)

    @staticmethod
    def _chunk_row(chunk: Chunk) -> dict[str, Any]:
        return {
            "chunk_id": chunk.chunk_id,
            "document_id": chunk.document_id,
            "ordinal": chunk.ordinal,
            "kind": chunk.kind.value,
            "text": chunk.text,
            "heading": HEADING_JOIN.join(chunk.heading_path),
            "body": chunk.model_dump(mode="json", exclude={"text"}),
            "content_hash": chunk_hash(chunk),
        }

    def _delete_chunks(self, conn: sa.Connection, chunk_ids: Sequence[str]) -> None:
        """Remove chunks with everything that hangs on them: answers that show them, their
        keyword entries, their vectors."""
        for batch in batched(list(chunk_ids)):
            conn.execute(
                sa.delete(schema.answers).where(
                    schema.answers.c.answer_id.in_(
                        sa.select(schema.answer_sources.c.answer_id).where(
                            schema.answer_sources.c.chunk_id.in_(batch)
                        )
                    )
                )
            )
            self._keyword_remove_chunks(conn, batch)
            conn.execute(sa.delete(schema.chunks).where(schema.chunks.c.chunk_id.in_(batch)))

    def _index_add(
        self, chunks: Sequence[Chunk], collection: str, *, vectors: np.ndarray | None
    ) -> None:
        """Shared by both indexes: check the chunks are stored, then write index entries."""
        if not chunks:
            return
        unit = None if vectors is None else unit_vectors(vectors, len(chunks), self.dimension)
        ids = [chunk.chunk_id for chunk in chunks]
        with self._engine.begin() as conn:
            stored: dict[str, str] = {}
            for batch in batched(ids):
                stored.update(
                    conn.execute(
                        sa.select(schema.chunks.c.chunk_id, schema.documents.c.collection)
                        .join_from(schema.chunks, schema.documents)
                        .where(schema.chunks.c.chunk_id.in_(batch))
                    ).all()
                )
            missing = [cid for cid in ids if cid not in stored]
            if missing:
                raise ValueError(
                    f"{len(missing)} chunk(s) are not in the store (first: {missing[0]}). "
                    "Save the document with save_document() before indexing its chunks."
                )
            elsewhere = [cid for cid in ids if stored[cid] != collection]
            if elsewhere:
                raise ValueError(
                    f"chunk {elsewhere[0]} is stored in collection {stored[elsewhere[0]]!r}, "
                    f"not {collection!r}"
                )
            if unit is None:
                self._keyword_remove_chunks(conn, ids)
                self._keyword_write(conn, chunks)
            else:
                self._vector_write(conn, ids, unit)

    @staticmethod
    def _filter_sql(where: SearchFilter, params: dict[str, Any]) -> str:
        """The extra WHERE lines for a search filter. `c` is `chunks`, `d` is `documents`."""
        sql = ""
        if where.collection is not None:
            sql += " AND d.collection = :collection"
            params["collection"] = where.collection
        if where.document_ids is not None:
            sql += " AND c.document_id IN :document_ids"
            params["document_ids"] = list(where.document_ids) or [""]
        return sql

    @staticmethod
    def _with_filter(statement: str, where: SearchFilter) -> sa.TextClause:
        """Turn SQL text into a statement, telling SQLAlchemy that `:document_ids` is a list."""
        clause = sa.text(statement)
        if where.document_ids is not None:
            clause = clause.bindparams(sa.bindparam("document_ids", expanding=True))
        return clause

    # ------------------------------------------------- what each back end must fill in

    def _keyword_write(self, conn: sa.Connection, chunks: Sequence[Chunk]) -> None:
        raise NotImplementedError

    def _keyword_remove_chunks(self, conn: sa.Connection, chunk_ids: Sequence[str]) -> None:
        raise NotImplementedError

    def _keyword_remove_document(self, conn: sa.Connection, document_id: str) -> None:
        raise NotImplementedError

    def _keyword_search(
        self, conn: sa.Connection, words: Sequence[str], top_k: int, where: SearchFilter
    ) -> list[IndexHit]:
        raise NotImplementedError

    def _keyword_count(self, conn: sa.Connection) -> int:
        raise NotImplementedError

    def _vector_write(
        self, conn: sa.Connection, chunk_ids: Sequence[str], unit: np.ndarray
    ) -> None:
        raise NotImplementedError

    def _vector_remove_document(self, conn: sa.Connection, document_id: str) -> None:
        raise NotImplementedError

    def _vector_search(
        self, conn: sa.Connection, query: np.ndarray, top_k: int, where: SearchFilter
    ) -> list[IndexHit]:
        raise NotImplementedError

    def _vector_count(self, conn: sa.Connection) -> int:
        raise NotImplementedError
