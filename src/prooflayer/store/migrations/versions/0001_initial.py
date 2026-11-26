"""The first layout: documents, pages, chunks, answers, keyword and vector indexes.

Revision ID: 0001
Revises:
Create Date: 2026-11-26

A migration is a frozen record of what was done to the database on that day. It spells every
column out and does NOT import the table definitions from `schema.py`: if it did, changing
`schema.py` next month would silently change what "migration 0001" means for a new database,
while old databases keep the old layout.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# Length of every vector: BAAI/bge-small-en-v1.5 (decision D4). Changing the embedding model
# to one of another length needs a new migration and every vector worked out again.
VECTOR_DIMENSION = 384


def upgrade() -> None:
    # Needs a database role that may create extensions (the local container's role may).
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "documents",
        sa.Column("document_id", sa.String(64), primary_key=True),
        sa.Column("collection", sa.String(200), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("source_name", sa.Text, nullable=False),
        sa.Column("media_type", sa.String(200), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("parser", sa.String(100), nullable=False),
        sa.Column("page_count", sa.Integer, nullable=False),
        sa.Column("metadata", postgresql.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_documents_collection", "documents", ["collection"])

    op.create_table(
        "pages",
        sa.Column(
            "document_id",
            sa.String(64),
            sa.ForeignKey("documents.document_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("page_number", sa.Integer, primary_key=True),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("layout", postgresql.JSONB, nullable=False),
    )

    op.create_table(
        "chunks",
        sa.Column("chunk_id", sa.String(64), primary_key=True),
        sa.Column(
            "document_id",
            sa.String(64),
            sa.ForeignKey("documents.document_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("heading", sa.Text, nullable=False),
        sa.Column("body", postgresql.JSONB, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        # The keyword index. NULL means "this chunk is not in the keyword index".
        sa.Column("search", postgresql.TSVECTOR, nullable=True),
    )
    op.create_index("ix_chunks_document_id", "chunks", ["document_id"])
    # GIN is the index kind PostgreSQL uses to find the rows that hold a given word.
    op.create_index("ix_chunks_search", "chunks", ["search"], postgresql_using="gin")

    op.create_table(
        "answers",
        sa.Column("answer_id", sa.String(64), primary_key=True),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("support", sa.String(30), nullable=False),
        sa.Column("abstained", sa.Boolean, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("body", postgresql.JSONB, nullable=False),
    )

    op.create_table(
        "answer_sources",
        sa.Column(
            "answer_id",
            sa.String(64),
            sa.ForeignKey("answers.answer_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("chunk_id", sa.String(64), primary_key=True),
        sa.Column("document_id", sa.String(64), nullable=False),
    )
    op.create_index("ix_answer_sources_document_id", "answer_sources", ["document_id"])

    # The vector column is written as SQL text: its type comes from the pgvector extension,
    # which SQLAlchemy does not know without one more Python package.
    op.execute(
        f"""
        CREATE TABLE chunk_vectors (
            chunk_id VARCHAR(64) PRIMARY KEY REFERENCES chunks (chunk_id) ON DELETE CASCADE,
            embedding vector({VECTOR_DIMENSION}) NOT NULL
        )
        """
    )
    # HNSW: a graph index for "nearest vectors". `vector_cosine_ops` = compare by direction.
    op.execute(
        "CREATE INDEX ix_chunk_vectors_embedding ON chunk_vectors "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    for table in ("chunk_vectors", "answer_sources", "answers", "chunks", "pages", "documents"):
        op.drop_table(table)
    # The extension is left in place: another database object may use it.
