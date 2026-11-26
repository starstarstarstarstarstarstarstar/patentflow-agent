"""The SQLite back end: one file, no server, nothing to set up.

- Keyword search: an FTS5 table. FTS5 is SQLite's built-in full-text index; its `bm25()`
  function ranks rows by BM25, the standard keyword ranking.
- Vectors: each one is stored as its raw bytes (384 float32 numbers = 1,536 bytes). A search
  loads the vectors that pass the filter and multiplies them with the query vector in numpy.
  That is exact and simple, and it reads EVERY vector on every search: fine for the thousands
  of chunks of local use and of the tests, not for millions. The PostgreSQL back end has a
  real vector index for that.

There are no migrations for SQLite. A file remembers the layout version it was made with and
is refused when the code expects another: for a local file the fix is to ingest again.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import sqlalchemy as sa
from sqlalchemy.pool import StaticPool

from prooflayer.models import Chunk, IndexHit, SearchFilter
from prooflayer.store import schema
from prooflayer.store.base import HEADING_JOIN, SqlStore, batched

# Tables only SQLite has. They get their own MetaData so that the shared one stays exactly
# what both back ends have in common.
_sqlite_only = sa.MetaData()

store_meta = sa.Table(
    "store_meta",
    _sqlite_only,
    sa.Column("key", sa.String(50), primary_key=True),
    sa.Column("value", sa.String(200), nullable=False),
)

# `porter` reduces words to their stem ("sintered", "sintering" -> "sinter"), so a question
# and a passage need not use the same form of a word. `unicode61` splits on anything that is
# not a letter or a digit and folds accents. Columns marked UNINDEXED are stored, not searched.
_CREATE_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
    chunk_id UNINDEXED,
    document_id UNINDEXED,
    heading,
    text,
    tokenize = 'porter unicode61 remove_diacritics 2'
)
"""

# A virtual table cannot be the target of a foreign key, so the vectors hang on `chunks`
# (which can) and the FTS rows are removed by hand in the same transaction.
_CREATE_VECTORS = """
CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id VARCHAR(64) PRIMARY KEY REFERENCES chunks (chunk_id) ON DELETE CASCADE,
    vector BLOB NOT NULL
)
"""


class SqliteStore(SqlStore):
    """A store in one SQLite file. `SqliteStore(":memory:")` keeps it in memory for a test."""

    def __init__(
        self, path: str | Path, *, dimension: int = schema.DEFAULT_VECTOR_DIMENSION
    ) -> None:
        if dimension < 1:
            raise ValueError("the vector dimension must be at least 1")
        in_memory = str(path) == ":memory:"
        if in_memory:
            # An in-memory database lives inside ONE connection. StaticPool makes SQLAlchemy
            # hand out that same connection every time, instead of a fresh empty database.
            engine = sa.create_engine(
                "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
            )
        else:
            engine = sa.create_engine(f"sqlite:///{Path(path)}")

        @sa.event.listens_for(engine, "connect")
        def _switch_on(connection: Any, _record: Any) -> None:
            cursor = connection.cursor()
            # SQLite ignores foreign keys unless this is said on every new connection. Without
            # it, deleting a document would leave its pages and chunks behind.
            cursor.execute("PRAGMA foreign_keys = ON")
            if not in_memory:
                # Write-ahead logging: a reader is not blocked while something is being saved.
                cursor.execute("PRAGMA journal_mode = WAL")
            cursor.close()

        super().__init__(engine, dimension)
        with engine.begin() as conn:
            schema.metadata.create_all(conn)
            _sqlite_only.create_all(conn)
            conn.execute(sa.text(_CREATE_FTS))
            conn.execute(sa.text(_CREATE_VECTORS))
            self._check_or_write_meta(conn, "schema_version", str(schema.STORE_SCHEMA_VERSION))
            self._check_or_write_meta(conn, "vector_dimension", str(dimension))

    @staticmethod
    def _check_or_write_meta(conn: sa.Connection, key: str, expected: str) -> None:
        found = conn.execute(
            sa.select(store_meta.c.value).where(store_meta.c.key == key)
        ).scalar_one_or_none()
        if found is None:
            conn.execute(sa.insert(store_meta), [{"key": key, "value": expected}])
        elif found != expected:
            raise ValueError(
                f"this store file was made with {key} = {found}, the code expects {expected}. "
                "Use a new file and ingest the documents again."
            )

    # ---------------------------------------------------------------------------- keywords

    def _keyword_write(self, conn: sa.Connection, chunks: Sequence[Chunk]) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO chunk_fts (chunk_id, document_id, heading, text) "
                "VALUES (:chunk_id, :document_id, :heading, :text)"
            ),
            [
                {
                    "chunk_id": c.chunk_id,
                    "document_id": c.document_id,
                    "heading": HEADING_JOIN.join(c.heading_path),
                    "text": c.text,
                }
                for c in chunks
            ],
        )

    def _keyword_remove_chunks(self, conn: sa.Connection, chunk_ids: Sequence[str]) -> None:
        statement = sa.text("DELETE FROM chunk_fts WHERE chunk_id IN :ids").bindparams(
            sa.bindparam("ids", expanding=True)
        )
        for batch in batched(list(chunk_ids)):
            conn.execute(statement, {"ids": batch})

    def _keyword_remove_document(self, conn: sa.Connection, document_id: str) -> None:
        conn.execute(sa.text("DELETE FROM chunk_fts WHERE document_id = :d"), {"d": document_id})

    def _keyword_search(
        self, conn: sa.Connection, words: Sequence[str], top_k: int, where: SearchFilter
    ) -> list[IndexHit]:
        # "any of these words": each word in double quotes is a plain word to FTS5, never an
        # operator. `query_words` has already removed every character that is not a letter,
        # a digit or an underscore, so no word can hold a quote mark.
        params: dict[str, Any] = {"match": " OR ".join(f'"{w}"' for w in words), "k": top_k}
        # bm25() gives a smaller (more negative) number for a better match. The interface
        # promises "higher is better", so the sign is turned. The four numbers are one weight
        # per column: the two id columns do not count, heading and text count the same.
        statement = (
            "SELECT chunk_fts.chunk_id AS chunk_id, "
            "-bm25(chunk_fts, 0.0, 0.0, 1.0, 1.0) AS score "
            "FROM chunk_fts "
            "JOIN chunks c ON c.chunk_id = chunk_fts.chunk_id "
            "JOIN documents d ON d.document_id = c.document_id "
            "WHERE chunk_fts MATCH :match"
            + self._filter_sql(where, params)
            + " ORDER BY score DESC, chunk_fts.chunk_id LIMIT :k"
        )
        rows = conn.execute(self._with_filter(statement, where), params)
        return [IndexHit(chunk_id=row.chunk_id, score=float(row.score)) for row in rows]

    def _keyword_count(self, conn: sa.Connection) -> int:
        return conn.execute(sa.text("SELECT count(*) FROM chunk_fts")).scalar_one()

    # ----------------------------------------------------------------------------- vectors

    def _vector_write(
        self, conn: sa.Connection, chunk_ids: Sequence[str], unit: np.ndarray
    ) -> None:
        conn.execute(
            sa.text("INSERT OR REPLACE INTO chunk_vectors (chunk_id, vector) VALUES (:id, :v)"),
            [{"id": cid, "v": row.tobytes()} for cid, row in zip(chunk_ids, unit)],
        )

    def _vector_remove_document(self, conn: sa.Connection, document_id: str) -> None:
        conn.execute(
            sa.text(
                "DELETE FROM chunk_vectors WHERE chunk_id IN "
                "(SELECT chunk_id FROM chunks WHERE document_id = :d)"
            ),
            {"d": document_id},
        )

    def _vector_search(
        self, conn: sa.Connection, query: np.ndarray, top_k: int, where: SearchFilter
    ) -> list[IndexHit]:
        params: dict[str, Any] = {}
        statement = (
            "SELECT v.chunk_id AS chunk_id, v.vector AS vector FROM chunk_vectors v "
            "JOIN chunks c ON c.chunk_id = v.chunk_id "
            "JOIN documents d ON d.document_id = c.document_id WHERE 1 = 1"
            + self._filter_sql(where, params)
        )
        rows = conn.execute(self._with_filter(statement, where), params).all()
        if not rows:
            return []
        # One row of the matrix per stored vector. Every vector has length 1, so matrix times
        # query gives every cosine similarity in one step.
        matrix = np.frombuffer(b"".join(row.vector for row in rows), dtype=np.float32)
        scores = matrix.reshape(len(rows), self.dimension) @ query
        # Best first; equal scores in id order, so the same search always gives the same list.
        order = sorted(range(len(rows)), key=lambda i: (-float(scores[i]), rows[i].chunk_id))
        return [IndexHit(chunk_id=rows[i].chunk_id, score=float(scores[i])) for i in order[:top_k]]

    def _vector_count(self, conn: sa.Connection) -> int:
        return conn.execute(sa.text("SELECT count(*) FROM chunk_vectors")).scalar_one()
