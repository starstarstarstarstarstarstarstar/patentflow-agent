"""The service's own tables, in the same PostgreSQL database as the engine's.

    users            one row per account: email, password hash (argon2id), role, active or not
    sessions         one row per sign-in. Signing out marks the row revoked.
    session_tokens   the access and refresh tokens of a session, stored as SHA-256 only
    user_documents   a document a user owns (the engine's own `documents` table has no owner)
    user_answers     a question a user asked and, later, its answer
    jobs             a piece of background work a user owns, and the queue the worker takes from
    rate_counters    how many requests one key made in one time window

Every row a user can read carries `owner_id`, and every read puts the owner in the SQL
`WHERE`. The names avoid the engine's (`documents`, `answers`) on purpose: both sets of
tables live in one database and each has its own Alembic history.
"""

from __future__ import annotations

import sqlalchemy as sa

from prooflayer.store.schema import JSON_TYPE, UtcDateTime

ID_LENGTH = 32  # uuid4().hex
ROLES = ("user", "admin")
TOKEN_KINDS = ("access", "refresh")
JOB_KINDS = ("ingest", "ask")
JOB_STATES = ("queued", "running", "done", "failed", "cancelled")

metadata = sa.MetaData()


def _owner() -> sa.Column:
    # ON DELETE CASCADE: removing an account removes what it owns. Indexed: every read
    # filters on it.
    return sa.Column(
        "owner_id",
        sa.String(ID_LENGTH),
        sa.ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


users = sa.Table(
    "users",
    metadata,
    sa.Column("user_id", sa.String(ID_LENGTH), primary_key=True),
    # Stored lower-case, so "A@x.org" and "a@x.org" cannot be two accounts.
    sa.Column("email", sa.String(254), nullable=False, unique=True),
    sa.Column("password_hash", sa.Text, nullable=False),
    sa.Column("role", sa.String(20), nullable=False),
    sa.Column("is_active", sa.Boolean, nullable=False),
    sa.Column("created_at", UtcDateTime, nullable=False),
    sa.CheckConstraint("role IN ('user', 'admin')", name="users_role_known"),
)

sessions = sa.Table(
    "sessions",
    metadata,
    sa.Column("session_id", sa.String(ID_LENGTH), primary_key=True),
    sa.Column(
        "user_id",
        sa.String(ID_LENGTH),
        sa.ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    sa.Column("created_at", UtcDateTime, nullable=False),
    sa.Column("revoked_at", UtcDateTime, nullable=True),
    # Why it ended: "sign_out", "sign_out_all", "refresh_reused", "deactivated".
    sa.Column("revoked_reason", sa.String(30), nullable=True),
)

session_tokens = sa.Table(
    "session_tokens",
    metadata,
    # SHA-256 of the token, in hex. The token itself is never stored: someone who reads this
    # table (a leaked backup) cannot sign in with what they find.
    sa.Column("token_hash", sa.String(64), primary_key=True),
    sa.Column(
        "session_id",
        sa.String(ID_LENGTH),
        sa.ForeignKey("sessions.session_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    sa.Column("kind", sa.String(10), nullable=False),
    sa.Column("issued_at", UtcDateTime, nullable=False),
    sa.Column("expires_at", UtcDateTime, nullable=False, index=True),
    # Set the moment a refresh token is exchanged. A refresh token arriving with this
    # already set has been used twice: one of the two senders stole it.
    sa.Column("used_at", UtcDateTime, nullable=True),
    sa.CheckConstraint("kind IN ('access', 'refresh')", name="session_tokens_kind_known"),
)

user_documents = sa.Table(
    "user_documents",
    metadata,
    sa.Column("document_id", sa.String(ID_LENGTH), primary_key=True),
    _owner(),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("source_name", sa.Text, nullable=False),
    sa.Column("status", sa.String(20), nullable=False),
    # The id the engine gave the document once the worker ingested it.
    sa.Column("engine_document_id", sa.String(64), nullable=True),
    sa.Column("created_at", UtcDateTime, nullable=False),
    # The file as it arrived: SHA-256 of its bytes (also its name on disk), its size, and the
    # kind the BYTES say it is (never the name the sender typed).
    sa.Column("sha256", sa.String(64), nullable=True),
    sa.Column("size_bytes", sa.BigInteger, nullable=True),
    sa.Column("media_type", sa.String(50), nullable=True),
    # Why ingest failed, in words a user can read. Empty while all is well.
    sa.Column("error", sa.Text, nullable=True),
    # What ingest made of it.
    sa.Column("pages", sa.Integer, nullable=True),
    sa.Column("chunks", sa.Integer, nullable=True),
    sa.Column("vectors", sa.Integer, nullable=True),
    # Duplicate detection: one owner cannot hold the same bytes twice. The database enforces
    # it, so two uploads of one file arriving together cannot both get in. (Rows without a
    # checksum do not collide: PostgreSQL treats every NULL as different from every other.)
    sa.Index("user_documents_owner_sha256", "owner_id", "sha256", unique=True),
)

user_answers = sa.Table(
    "user_answers",
    metadata,
    sa.Column("answer_id", sa.String(ID_LENGTH), primary_key=True),
    _owner(),
    sa.Column("question", sa.Text, nullable=False),
    sa.Column("status", sa.String(20), nullable=False),
    # What was asked for (mode, which documents) and, once the job ran, the engine's answer.
    sa.Column("request", JSON_TYPE, nullable=False),
    sa.Column("body", JSON_TYPE, nullable=True),
    sa.Column("created_at", UtcDateTime, nullable=False),
    # Why the job that should have answered it failed. Empty while all is well.
    sa.Column("error", sa.Text, nullable=True),
)

jobs = sa.Table(
    "jobs",
    metadata,
    sa.Column("job_id", sa.String(ID_LENGTH), primary_key=True),
    _owner(),
    sa.Column("kind", sa.String(20), nullable=False),
    sa.Column("status", sa.String(20), nullable=False, index=True),
    # The document or the answer the job works on.
    sa.Column("subject_id", sa.String(ID_LENGTH), nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.Column("error", sa.Text, nullable=True),
    sa.Column("created_at", UtcDateTime, nullable=False),
    sa.Column("updated_at", UtcDateTime, nullable=False),
    # ---- the queue (migration c0002) ----
    # Not before this moment. A new job: now. A job waiting for its next try: now + backoff.
    sa.Column("run_after", UtcDateTime, nullable=False),
    # After this many tries the job is `failed` for good. Copied from the settings when the
    # job is made, so changing the setting does not change jobs that already wait.
    sa.Column("max_attempts", sa.Integer, nullable=False),
    # Who has the job: the worker's name (for a person reading the table) and a random token
    # made new at every claim. Every write by a worker says "where lock_token is mine", so a
    # worker whose job was taken away (cancelled, or given up for dead) cannot write a late
    # result over the newer state.
    sa.Column("locked_by", sa.String(100), nullable=True),
    sa.Column("lock_token", sa.String(32), nullable=True),
    sa.Column("locked_at", UtcDateTime, nullable=True),
    # The last sign of life from the worker. The sweeper takes a `running` job back when this
    # is older than the limit: that worker crashed or hangs.
    sa.Column("heartbeat_at", UtcDateTime, nullable=True),
    # Which part of the work is going on (parsing, chunking, saving, embedding, answering).
    sa.Column("stage", sa.String(20), nullable=True),
    sa.Column("started_at", UtcDateTime, nullable=True),
    sa.Column("finished_at", UtcDateTime, nullable=True),
    sa.CheckConstraint("kind IN ('ingest', 'ask')", name="jobs_kind_known"),
    sa.CheckConstraint(
        "status IN ('queued', 'running', 'done', 'failed', 'cancelled')", name="jobs_status_known"
    ),
    # The claim query reads "queued and due, oldest first": this index serves it.
    sa.Index("jobs_queue", "status", "run_after"),
    sa.Index("jobs_subject", "subject_id"),
)

rate_counters = sa.Table(
    "rate_counters",
    metadata,
    # For example "signin:addr:203.0.113.9". A key built from an email holds its SHA-256,
    # not the address itself.
    sa.Column("key", sa.String(200), primary_key=True),
    sa.Column("window_start", UtcDateTime, primary_key=True),
    sa.Column("count", sa.Integer, nullable=False),
)

usage_spans = sa.Table(
    "usage_spans",
    metadata,
    # ---- cost and latency (migration c0003) ----
    # One row per finished span of three kinds: an HTTP request, one try of a job, one model
    # call. The two ids are the span's own, as every trace viewer shows them, so a row can be
    # looked up in the traces, and writing the same span twice changes nothing.
    sa.Column("trace_id", sa.String(32), primary_key=True),
    sa.Column("span_id", sa.String(16), primary_key=True),
    sa.Column("kind", sa.String(10), nullable=False),
    # request: "GET /v1/documents/{document_id}" (the route, never the id). job: "job ask".
    # llm_call: the model's name.
    sa.Column("name", sa.String(200), nullable=False),
    # request: the HTTP status. job: how the try ended. llm_call: "ok" or the kind of failure.
    sa.Column("status", sa.String(20), nullable=False),
    # Whose work it was. Empty for a request made without signing in. ON DELETE SET NULL and
    # not CASCADE: removing an account must not remove what its use cost.
    sa.Column(
        "owner_id",
        sa.String(ID_LENGTH),
        sa.ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    ),
    # No foreign key: a job's row may be deleted with its document; the cost stays.
    sa.Column("job_id", sa.String(ID_LENGTH), nullable=True),
    sa.Column("started_at", UtcDateTime, nullable=False),
    sa.Column("seconds", sa.Float, nullable=False),
    # ---- filled for a model call only ----
    sa.Column("model", sa.String(200), nullable=True),
    # local-gpu, local-cpu, api, or unknown (no price for it).
    sa.Column("model_where", sa.String(12), nullable=True),
    sa.Column("tokens_in", sa.Integer, nullable=True),
    sa.Column("tokens_out", sa.Integer, nullable=True),
    sa.Column("retries", sa.Integer, nullable=True),
    # Seconds inside the HTTP requests to the model server (without the waits between tries).
    sa.Column("model_seconds", sa.Float, nullable=True),
    # NUMERIC, not a float: money is added up over many rows. Empty = the price is not known,
    # which is not the same as 0.
    sa.Column("api_cost_usd", sa.Numeric(14, 6), nullable=True),
    sa.Column("price_note", sa.Text, nullable=True),
    # Which price file was in force when the row was written.
    sa.Column("prices_version", sa.String(40), nullable=False),
    sa.CheckConstraint("kind IN ('request', 'job', 'llm_call')", name="usage_spans_kind_known"),
    sa.Index("usage_spans_by_day", "started_at"),
    sa.Index("usage_spans_by_owner", "owner_id", "started_at"),
)

TABLE_NAMES = frozenset(table.name for table in metadata.sorted_tables)
