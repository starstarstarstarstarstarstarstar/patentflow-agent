"""The tables both back ends share, written once with SQLAlchemy.

In plain words. A table definition here is a Python description of a database table. SQLAlchemy
turns it into the right SQL for SQLite or for PostgreSQL, so the code that saves and loads is
written one time and runs on both (`docs/DECISIONS.md` entry 12).

What is NOT here, because the two databases do it differently:

- the keyword index (SQLite: an FTS5 table; PostgreSQL: a `tsvector` column on `chunks`),
- the vectors (SQLite: bytes; PostgreSQL: a pgvector column).

Those live in `sqlite.py` and in the migration `migrations/versions/0001_initial.py`.

How a document is laid out in rows:

    documents      one row per document: the facts about it
      pages        one row per page: the page text, and its blocks and tables as JSON
      chunks       one row per chunk: its text, and its spans and the rest as JSON
    answers        one row per stored answer, as JSON
      answer_sources   which chunks (of which documents) an answer shows

`pages` and `chunks` point at their document with ON DELETE CASCADE: the database itself
removes them when the document row goes. That is what "delete cascades" means.
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import TypeDecorator

# Bumped when a table changes shape. A SQLite file written by another version is refused when
# it is opened; PostgreSQL is moved forward by an Alembic migration instead.
STORE_SCHEMA_VERSION = 1

# The length of every vector in the store. 384 is what the embedding model named in decision
# D4 gives (BAAI/bge-small-en-v1.5). pgvector needs the number fixed in the column type to
# build an index, so it is fixed here and in migration 0001.
DEFAULT_VECTOR_DIMENSION = 384

ID_LENGTH = 64


class UtcDateTime(TypeDecorator):
    """A date and time that always comes back with its time zone (UTC).

    Why this exists: SQLite has no date type and forgets the time zone, so a time saved as
    "10:00 UTC" came back as a bare "10:00" and no longer compared equal to what was saved.
    This wrapper puts UTC back on the way out.
    """

    impl = sa.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: sa.Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("a time without a time zone cannot be stored: which zone is it in?")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: sa.Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


# JSON as text in SQLite, as binary JSON (JSONB) in PostgreSQL.
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

metadata = sa.MetaData()

documents = sa.Table(
    "documents",
    metadata,
    sa.Column("document_id", sa.String(ID_LENGTH), primary_key=True),
    sa.Column("collection", sa.String(200), nullable=False, index=True),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("source_name", sa.Text, nullable=False),
    sa.Column("media_type", sa.String(200), nullable=False),
    sa.Column("sha256", sa.String(64), nullable=False),
    sa.Column("parser", sa.String(100), nullable=False),
    sa.Column("page_count", sa.Integer, nullable=False),
    sa.Column("metadata", JSON_TYPE, nullable=False),
    sa.Column("created_at", UtcDateTime, nullable=False),
)

pages = sa.Table(
    "pages",
    metadata,
    sa.Column(
        "document_id",
        sa.String(ID_LENGTH),
        sa.ForeignKey("documents.document_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("page_number", sa.Integer, primary_key=True),
    # The page text is the ruler every position is measured on. It is its own column so that
    # a span can be read back with plain SQL: substr(text, char_start + 1, length).
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("layout", JSON_TYPE, nullable=False),  # blocks, tables, width, height
)

chunks = sa.Table(
    "chunks",
    metadata,
    sa.Column("chunk_id", sa.String(ID_LENGTH), primary_key=True),
    sa.Column(
        "document_id",
        sa.String(ID_LENGTH),
        sa.ForeignKey("documents.document_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    sa.Column("ordinal", sa.Integer, nullable=False),
    sa.Column("kind", sa.String(20), nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("heading", sa.Text, nullable=False),  # the heading path as one line, for search
    sa.Column("body", JSON_TYPE, nullable=False),  # everything else about the chunk
    # A checksum of the whole chunk. Saving a document again compares checksums to find the
    # chunks that did not change, so their vectors do not have to be worked out again.
    sa.Column("content_hash", sa.String(64), nullable=False),
)

answers = sa.Table(
    "answers",
    metadata,
    sa.Column("answer_id", sa.String(ID_LENGTH), primary_key=True),
    sa.Column("question", sa.Text, nullable=False),
    sa.Column("support", sa.String(30), nullable=False),
    sa.Column("abstained", sa.Boolean, nullable=False),
    sa.Column("created_at", UtcDateTime, nullable=False),
    sa.Column("body", JSON_TYPE, nullable=False),
)

answer_sources = sa.Table(
    "answer_sources",
    metadata,
    sa.Column(
        "answer_id",
        sa.String(ID_LENGTH),
        sa.ForeignKey("answers.answer_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("chunk_id", sa.String(ID_LENGTH), primary_key=True),
    # No foreign key to `documents` on purpose: an answer may name a chunk that was never in
    # the store (the verifier calls that an invalid citation, and the record of it is kept).
    sa.Column("document_id", sa.String(ID_LENGTH), nullable=False, index=True),
)

SHARED_TABLES = (documents, pages, chunks, answers, answer_sources)
