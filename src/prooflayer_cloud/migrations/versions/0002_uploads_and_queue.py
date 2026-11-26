"""Uploads and the job queue: file columns on documents, queue columns on jobs.

Revision ID: c0002
Revises: c0001
Create Date: 2026-11-26

What each new column is for is written in `schema.py`. Here they are only spelled out, as a
frozen record of what was done to the database (a test compares the result with `schema.py`).

The new columns of `jobs` that may not be empty get a `server_default` for the moment of the
change only: rows that already exist need SOME value. The default is removed again at the
end, so that afterwards the code has to give a value and cannot forget one silently.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c0002"
down_revision = "c0001"
branch_labels = None
depends_on = None

TIME = sa.DateTime(timezone=True)

DOCUMENT_COLUMNS = (
    sa.Column("sha256", sa.String(64), nullable=True),
    sa.Column("size_bytes", sa.BigInteger, nullable=True),
    sa.Column("media_type", sa.String(50), nullable=True),
    sa.Column("error", sa.Text, nullable=True),
    sa.Column("pages", sa.Integer, nullable=True),
    sa.Column("chunks", sa.Integer, nullable=True),
    sa.Column("vectors", sa.Integer, nullable=True),
)
JOB_COLUMNS = (
    sa.Column("locked_by", sa.String(100), nullable=True),
    sa.Column("lock_token", sa.String(32), nullable=True),
    sa.Column("locked_at", TIME, nullable=True),
    sa.Column("heartbeat_at", TIME, nullable=True),
    sa.Column("stage", sa.String(20), nullable=True),
    sa.Column("started_at", TIME, nullable=True),
    sa.Column("finished_at", TIME, nullable=True),
)


def upgrade() -> None:
    for column in DOCUMENT_COLUMNS:
        op.add_column("user_documents", column)
    op.create_index(
        "user_documents_owner_sha256", "user_documents", ["owner_id", "sha256"], unique=True
    )
    op.add_column("user_answers", sa.Column("error", sa.Text, nullable=True))

    op.add_column(
        "jobs", sa.Column("run_after", TIME, nullable=False, server_default=sa.func.now())
    )
    op.add_column("jobs", sa.Column("max_attempts", sa.Integer, nullable=False, server_default="3"))
    op.alter_column("jobs", "run_after", server_default=None)
    op.alter_column("jobs", "max_attempts", server_default=None)
    for column in JOB_COLUMNS:
        op.add_column("jobs", column)
    op.create_index("jobs_queue", "jobs", ["status", "run_after"])
    op.create_index("jobs_subject", "jobs", ["subject_id"])


def downgrade() -> None:
    op.drop_index("jobs_subject", "jobs")
    op.drop_index("jobs_queue", "jobs")
    for column in (*JOB_COLUMNS, sa.Column("max_attempts"), sa.Column("run_after")):
        op.drop_column("jobs", column.name)
    op.drop_column("user_answers", "error")
    op.drop_index("user_documents_owner_sha256", "user_documents")
    for column in DOCUMENT_COLUMNS:
        op.drop_column("user_documents", column.name)
