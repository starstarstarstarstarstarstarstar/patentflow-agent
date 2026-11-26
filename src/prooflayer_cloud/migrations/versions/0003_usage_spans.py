"""Cost and latency: the table `usage_spans`.

Revision ID: c0003
Revises: c0002
Create Date: 2026-11-26

What each column is for is written in `schema.py`. Here they are only spelled out, as a frozen
record of what was done to the database (a test compares the result with `schema.py`).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c0003"
down_revision = "c0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "usage_spans",
        sa.Column("trace_id", sa.String(32), primary_key=True),
        sa.Column("span_id", sa.String(16), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "owner_id",
            sa.String(32),
            sa.ForeignKey("users.user_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("job_id", sa.String(32), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("seconds", sa.Float, nullable=False),
        sa.Column("model", sa.String(200), nullable=True),
        sa.Column("model_where", sa.String(12), nullable=True),
        sa.Column("tokens_in", sa.Integer, nullable=True),
        sa.Column("tokens_out", sa.Integer, nullable=True),
        sa.Column("retries", sa.Integer, nullable=True),
        sa.Column("model_seconds", sa.Float, nullable=True),
        sa.Column("api_cost_usd", sa.Numeric(14, 6), nullable=True),
        sa.Column("price_note", sa.Text, nullable=True),
        sa.Column("prices_version", sa.String(40), nullable=False),
        sa.CheckConstraint("kind IN ('request', 'job', 'llm_call')", name="usage_spans_kind_known"),
    )
    op.create_index("usage_spans_by_day", "usage_spans", ["started_at"])
    op.create_index("usage_spans_by_owner", "usage_spans", ["owner_id", "started_at"])


def downgrade() -> None:
    op.drop_table("usage_spans")
