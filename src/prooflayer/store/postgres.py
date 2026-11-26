"""The PostgreSQL back end: what the web service runs on (decision D2).

- Keyword search: a `tsvector` column on `chunks` with a GIN index. A tsvector is PostgreSQL's
  prepared form of a text for word search (words reduced to their stem, with positions).
  **The ranking is `ts_rank`, which is NOT BM25.** PostgreSQL has no BM25 built in: `ts_rank`
  counts how often the query words occur and does not know that a rare word says more than
  a common one. So the two back ends can put the same hits in a different order.
  `ts_rank` was chosen over `ts_rank_cd` on a count, not on taste: see `RANK_SQL` below and
  `docs/prooflayer/STORE.md`. Which back end retrieves better for real questions has not
  been measured (that is for the retrieval step, through EvalBench).
- Vectors: a pgvector column of fixed length with an HNSW index, searched by cosine distance.
  HNSW is approximate: on a large table it can miss a true neighbour in exchange for speed.

The tables are made by Alembic (`migrations/versions/0001_initial.py`), never by this class:
`upgrade(url)` moves a database to the newest layout, and opening a store on a database that
is behind is refused with the command to run.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from prooflayer.models import Chunk, IndexHit, SearchFilter
from prooflayer.store.base import HEADING_JOIN, SqlStore, batched

MIGRATIONS = Path(__file__).parent / "migrations"

# pgvector 0.8 added "iterative scans": with a filter (one collection, a few documents) the
# index keeps looking until it has enough rows that pass. Before 0.8 a filtered search could
# come back with fewer rows than asked for.
MIN_PGVECTOR = (0, 8)


def _alembic_config(connection: sa.Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    if connection is not None:
        # `migrations/env.py` looks here first and uses this connection as it is.
        config.attributes["connection"] = connection
    return config


def head_revision() -> str:
    """The id of the newest migration in the code."""
    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    assert head is not None, "no migration found"
    return head


def upgrade(url: str) -> str:
    """Bring the database at `url` to the newest layout. Returns the revision it is now at.

    Safe to run again: a database that is already up to date is left alone.
    """
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            command.upgrade(_alembic_config(conn), "head")
    finally:
        engine.dispose()
    return head_revision()


def vector_text(vector: np.ndarray) -> str:
    """A vector written the way pgvector reads it: `[0.1,0.2,...]`.

    Nine significant digits are enough to write any float32 and read the same float32 back.
    """
    return "[" + ",".join(f"{float(x):.9g}" for x in vector) + "]"


class PostgresStore(SqlStore):
    """A store in PostgreSQL with pgvector. `url` looks like
    `postgresql+psycopg://user:password@host:port/database`."""

    # How a keyword hit is scored. `c.search` is the chunk's tsvector, `q.query` the query.
    # The four weights are for the labels D, C, B, A in that order: heading words (B) and
    # body words (A) both count 1.0. The last argument, 1, divides the rank by
    # 1 + log(length of the text), so a long chunk does not win just by being long.
    #
    # Why `ts_rank` and not `ts_rank_cd`: step 10 stored three sample papers and searched for
    # 202 phrases, each copied out of one chunk. The chunk came back first 180 times with
    # this line, 98 times with `ts_rank_cd` (SQLite's BM25: 190). That is a check by
    # construction on three papers, not a retrieval quality figure.
    # It is a class attribute so that `benchmarks/prooflayer/pg_rank_variants.py` can try
    # the other variants again.
    RANK_SQL = "ts_rank('{0.1, 0.2, 1.0, 1.0}', c.search, q.query, 1)"

    def __init__(self, url: str) -> None:
        engine = sa.create_engine(url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                has_versions = conn.execute(
                    sa.text("SELECT to_regclass('alembic_version') IS NOT NULL")
                ).scalar_one()
                current = (
                    conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
                    if has_versions
                    else None
                )
                if current != head_revision():
                    raise RuntimeError(
                        f"the database is at layout {current!r}, the code needs "
                        f"{head_revision()!r}. Run: python -m prooflayer.store upgrade"
                    )
                installed = conn.execute(
                    sa.text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                ).scalar_one()
                if tuple(int(n) for n in installed.split(".")[:2]) < MIN_PGVECTOR:
                    raise RuntimeError(f"pgvector {installed} is too old: 0.8 or newer is needed")
                # For a pgvector column, PostgreSQL keeps the length in the column's type
                # modifier. Reading it from the database means the code cannot disagree
                # with the table about the dimension.
                dimension = conn.execute(
                    sa.text(
                        "SELECT atttypmod FROM pg_attribute "
                        "WHERE attrelid = 'chunk_vectors'::regclass AND attname = 'embedding'"
                    )
                ).scalar_one()
        except BaseException:
            engine.dispose()
            raise
        super().__init__(engine, int(dimension))

    # ---------------------------------------------------------------------------- keywords

    def _keyword_write(self, conn: sa.Connection, chunks: Sequence[Chunk]) -> None:
        # Heading words get weight B and body words weight A, so that the ranking can tell
        # them apart. Today both count the same (see `_keyword_search`).
        conn.execute(
            sa.text(
                "UPDATE chunks SET search = "
                "setweight(to_tsvector('english', :heading), 'B') || "
                "setweight(to_tsvector('english', :text), 'A') "
                "WHERE chunk_id = :chunk_id"
            ),
            [
                {
                    "chunk_id": c.chunk_id,
                    "heading": HEADING_JOIN.join(c.heading_path),
                    "text": c.text,
                }
                for c in chunks
            ],
        )

    def _keyword_remove_chunks(self, conn: sa.Connection, chunk_ids: Sequence[str]) -> None:
        statement = sa.text("UPDATE chunks SET search = NULL WHERE chunk_id IN :ids").bindparams(
            sa.bindparam("ids", expanding=True)
        )
        for batch in batched(list(chunk_ids)):
            conn.execute(statement, {"ids": batch})

    def _keyword_remove_document(self, conn: sa.Connection, document_id: str) -> None:
        conn.execute(
            sa.text("UPDATE chunks SET search = NULL WHERE document_id = :d"), {"d": document_id}
        )

    def _keyword_search(
        self, conn: sa.Connection, words: Sequence[str], top_k: int, where: SearchFilter
    ) -> list[IndexHit]:
        # "any of these words". `query_words` leaves only letters, digits and underscores, so
        # a word cannot hold a quote mark or an operator of the tsquery language.
        params: dict[str, Any] = {"query": " | ".join(f"'{w}'" for w in words), "k": top_k}
        statement = (
            "SELECT c.chunk_id AS chunk_id, "
            f"{self.RANK_SQL} AS score "
            "FROM chunks c JOIN documents d ON d.document_id = c.document_id, "
            "to_tsquery('english', :query) AS q(query) "
            "WHERE c.search @@ q.query"
            + self._filter_sql(where, params)
            + " ORDER BY score DESC, c.chunk_id LIMIT :k"
        )
        rows = conn.execute(self._with_filter(statement, where), params)
        return [IndexHit(chunk_id=row.chunk_id, score=float(row.score)) for row in rows]

    def _keyword_count(self, conn: sa.Connection) -> int:
        return conn.execute(
            sa.text("SELECT count(*) FROM chunks WHERE search IS NOT NULL")
        ).scalar_one()

    # ----------------------------------------------------------------------------- vectors

    def _vector_write(
        self, conn: sa.Connection, chunk_ids: Sequence[str], unit: np.ndarray
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO chunk_vectors (chunk_id, embedding) "
                "VALUES (:id, CAST(:v AS vector)) "
                "ON CONFLICT (chunk_id) DO UPDATE SET embedding = EXCLUDED.embedding"
            ),
            [{"id": cid, "v": vector_text(row)} for cid, row in zip(chunk_ids, unit)],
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
        params: dict[str, Any] = {"v": vector_text(query), "k": top_k}
        # Only for this transaction: keep scanning the index until `k` rows pass the filter.
        conn.execute(sa.text("SET LOCAL hnsw.iterative_scan = 'strict_order'"))
        # `<=>` is pgvector's cosine DISTANCE (0 = same direction). Similarity = 1 - distance.
        statement = (
            "SELECT v.chunk_id AS chunk_id, "
            "1 - (v.embedding <=> CAST(:v AS vector)) AS score "
            "FROM chunk_vectors v "
            "JOIN chunks c ON c.chunk_id = v.chunk_id "
            "JOIN documents d ON d.document_id = c.document_id WHERE 1 = 1"
            + self._filter_sql(where, params)
            + " ORDER BY v.embedding <=> CAST(:v AS vector), v.chunk_id LIMIT :k"
        )
        rows = conn.execute(self._with_filter(statement, where), params)
        return [IndexHit(chunk_id=row.chunk_id, score=float(row.score)) for row in rows]

    def _vector_count(self, conn: sa.Connection) -> int:
        return conn.execute(sa.text("SELECT count(*) FROM chunk_vectors")).scalar_one()
