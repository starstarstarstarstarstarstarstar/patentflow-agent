"""Everything the service reads from or writes to PostgreSQL.

The routes never write SQL. They call a method here, and every method that reads something
a user owns takes `owner_id` and puts it in the `WHERE`. So "can this user see this row" is
decided in one file, by the database, and not by an `if` somebody has to remember in each
route. The methods whose name starts with `admin_` are the only ones that read across owners.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects.postgresql import insert as pg_insert

from prooflayer_cloud import schema as t
from prooflayer_cloud.security import token_hash

MIGRATIONS = Path(__file__).parent / "migrations"
VERSION_TABLE = "cloud_alembic_version"  # the same name as in migrations/env.py

Row = dict[str, Any]


def new_id() -> str:
    # 122 random bits: an id cannot be guessed or counted up from another one.
    return uuid.uuid4().hex


def _alembic_config(connection: sa.Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def head_revision() -> str:
    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    assert head is not None, "no migration found"
    return head


def upgrade(url: str) -> str:
    """Bring the service's tables at `url` to the newest layout. Safe to run again."""
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            command.upgrade(_alembic_config(conn), "head")
    finally:
        engine.dispose()
    return head_revision()


@dataclass(frozen=True)
class Principal:
    """Who is making the request, as read from the database for THIS request."""

    user_id: str
    email: str
    role: str
    session_id: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class RefreshRefused(Exception):
    """A refresh token that cannot be exchanged. `reason` goes to the log, not the client."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class CloudDb:
    def __init__(self, url: str) -> None:
        # pool_pre_ping: test a pooled connection before using it, so a database restart
        # costs one reconnect and not a failed request.
        # hide_parameters: when a statement fails, SQLAlchemy's error text (which ends up in
        # the log) names the statement but NOT the values, which may be an email or a hash.
        self._engine = sa.create_engine(url, pool_pre_ping=True, hide_parameters=True)

    def close(self) -> None:
        self._engine.dispose()

    def current_revision(self) -> str | None:
        """The migration the database is at, or None when the tables were never made."""
        with self._engine.connect() as conn:
            if not sa.inspect(conn).has_table(VERSION_TABLE):
                return None
            return conn.execute(sa.text(f"SELECT version_num FROM {VERSION_TABLE}")).scalar()

    # ------------------------------------------------------------------ users

    def create_user(self, email: str, password_hash: str, role: str, now: datetime) -> Row | None:
        """The new user, or None when the email is taken."""
        row = {
            "user_id": new_id(),
            "email": email,
            "password_hash": password_hash,
            "role": role,
            "is_active": True,
            "created_at": now,
        }
        # ON CONFLICT DO NOTHING lets the database decide who was first when two sign-ups
        # with one email arrive together. "Look first, insert after" would let both through.
        statement = pg_insert(t.users).values(row).on_conflict_do_nothing().returning(t.users)
        with self._engine.begin() as conn:
            made = conn.execute(statement).mappings().first()
        return dict(made) if made else None

    def user_by_email(self, email: str) -> Row | None:
        with self._engine.connect() as conn:
            found = conn.execute(sa.select(t.users).where(t.users.c.email == email))
            row = found.mappings().first()
        return dict(row) if row else None

    def set_password_hash(self, user_id: str, password_hash: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(t.users)
                .where(t.users.c.user_id == user_id)
                .values(password_hash=password_hash)
            )

    # --------------------------------------------------------------- sessions

    def _add_token(
        self, conn: sa.Connection, session_id: str, kind: str, token: str, now: datetime, ttl_s: int
    ) -> None:
        conn.execute(
            sa.insert(t.session_tokens).values(
                token_hash=token_hash(token),
                session_id=session_id,
                kind=kind,
                issued_at=now,
                expires_at=now + timedelta(seconds=ttl_s),
            )
        )

    def open_session(
        self,
        user_id: str,
        access: str,
        refresh: str,
        now: datetime,
        access_ttl_s: int,
        refresh_ttl_s: int,
    ) -> str | None:
        """Open a session and store its first pair. None when the account is switched off."""
        session_id = new_id()
        with self._engine.begin() as conn:
            # Sign-in checked the account a moment ago, and an admin may have switched it off
            # since. FOR SHARE holds the user row until this transaction ends, so the admin's
            # change either came before (seen here: no session) or comes after (and then ends
            # the session made here). A session can no longer slip in between the two.
            active = conn.execute(
                sa.select(t.users.c.is_active)
                .where(t.users.c.user_id == user_id)
                .with_for_update(read=True)
            ).scalar()
            if not active:
                return None
            conn.execute(
                sa.insert(t.sessions).values(session_id=session_id, user_id=user_id, created_at=now)
            )
            self._add_token(conn, session_id, "access", access, now, access_ttl_s)
            self._add_token(conn, session_id, "refresh", refresh, now, refresh_ttl_s)
            # Housekeeping in passing: tokens that ran out more than a day ago are of no use
            # to anybody. (A used refresh token is kept until it runs out: it is the evidence
            # that makes a second use detectable.)
            conn.execute(
                sa.delete(t.session_tokens).where(
                    t.session_tokens.c.expires_at < now - timedelta(days=1)
                )
            )
        return session_id

    def principal_for(self, access: str, now: datetime) -> Principal | None:
        """Who holds this access token, or None. One query, on every signed-in request.

        All four conditions are in the SQL: the token exists and is an access token, it has
        not run out, its session was not ended, and the account is still active. So signing
        out, or an admin switching an account off, takes effect on the very next request.
        """
        statement = (
            sa.select(t.users.c.user_id, t.users.c.email, t.users.c.role, t.sessions.c.session_id)
            .select_from(
                t.session_tokens.join(t.sessions).join(
                    t.users, t.users.c.user_id == t.sessions.c.user_id
                )
            )
            .where(
                t.session_tokens.c.token_hash == token_hash(access),
                t.session_tokens.c.kind == "access",
                t.session_tokens.c.expires_at > now,
                t.sessions.c.revoked_at.is_(None),
                t.users.c.is_active.is_(True),
            )
        )
        with self._engine.connect() as conn:
            row = conn.execute(statement).first()
        return Principal(*row) if row else None

    def rotate(
        self,
        refresh: str,
        new_access: str,
        new_refresh: str,
        now: datetime,
        access_ttl_s: int,
        refresh_ttl_s: int,
        session_max_age_s: int,
    ) -> Row:
        """Exchange a refresh token for a new pair. Returns the user row.

        A refresh token works ONCE. If one arrives a second time, somebody copied it: either
        the thief is using it now or the owner is and the thief already did. The server
        cannot tell which, so it ends the whole session and both have to sign in again.
        There is no "a moment ago is fine" exception: an earlier version had one and it let
        a thief who was first keep the session (docs/cloud/DEBUGGING-NOTES.md note 3).

        A session also has a maximum age. Without it, a session refreshed every few days
        would never end, and neither would a stolen one.
        """
        tok, ses = t.session_tokens, t.sessions
        with self._engine.begin() as conn:
            found = conn.execute(
                sa.select(
                    tok.c.session_id,
                    tok.c.expires_at,
                    ses.c.revoked_at,
                    ses.c.user_id,
                    ses.c.created_at,
                )
                .select_from(tok.join(ses))
                .where(tok.c.token_hash == token_hash(refresh), tok.c.kind == "refresh")
            ).first()
            if found is None:
                raise RefreshRefused("unknown")
            if found.revoked_at is not None:
                raise RefreshRefused("session_ended")
            if found.expires_at <= now:
                raise RefreshRefused("expired")
            too_old = now - found.created_at > timedelta(seconds=session_max_age_s)
            claimed = None
            if not too_old:
                # The check and the mark are ONE statement ("set used_at where it is still
                # empty"). Two requests with the same token arriving together cannot both
                # get a row back: PostgreSQL lets one update win and the other finds nothing.
                claimed = conn.execute(
                    sa.update(tok)
                    .where(tok.c.token_hash == token_hash(refresh), tok.c.used_at.is_(None))
                    .values(used_at=now)
                    .returning(tok.c.session_id)
                ).first()
            if claimed is not None:
                # The access token that came with the old refresh token ends here too.
                conn.execute(
                    sa.delete(tok).where(
                        tok.c.session_id == found.session_id, tok.c.kind == "access"
                    )
                )
                self._add_token(conn, found.session_id, "access", new_access, now, access_ttl_s)
                self._add_token(conn, found.session_id, "refresh", new_refresh, now, refresh_ttl_s)
                user = (
                    conn.execute(
                        sa.select(t.users).where(
                            t.users.c.user_id == found.user_id, t.users.c.is_active.is_(True)
                        )
                    )
                    .mappings()
                    .first()
                )
                if user is None:
                    # Raising inside `begin()` rolls the whole exchange back.
                    raise RefreshRefused("account_inactive")
                return dict(user)
        # Reached for a second use or for a session past its maximum age. The `with` block
        # above has ended, so ending the session is its own transaction and is not rolled
        # back by the refusal below.
        reason = "too_old" if too_old else "refresh_reused"
        self.end_sessions(now, reason, session_id=found.session_id)
        raise RefreshRefused(reason)

    def end_sessions(
        self,
        now: datetime,
        reason: str,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
    ) -> int:
        """End one session, or all sessions of a user. Returns how many were ended."""
        assert (session_id is None) != (user_id is None), "name a session or a user, not both"
        ses = t.sessions
        which = ses.c.session_id == session_id if session_id else ses.c.user_id == user_id
        with self._engine.begin() as conn:
            done = conn.execute(
                sa.update(ses)
                .where(which, ses.c.revoked_at.is_(None))
                .values(revoked_at=now, revoked_reason=reason)
            )
        return done.rowcount

    def session_of_refresh(self, refresh: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.select(t.session_tokens.c.session_id).where(
                    t.session_tokens.c.token_hash == token_hash(refresh),
                    t.session_tokens.c.kind == "refresh",
                )
            ).scalar()

    # ------------------------------------------------------------ rate limits

    def hit(self, key: str, window_start: datetime) -> int:
        """Count one request for `key` in the window that began at `window_start`.

        Returns the count including this request. The counter is in PostgreSQL and not in
        this process's memory, so two server processes share one count and a restart does
        not reset it (docs/DECISIONS.md entry 25).
        """
        rc = t.rate_counters
        statement = (
            pg_insert(rc)
            .values(key=key, window_start=window_start, count=1)
            .on_conflict_do_update(
                index_elements=[rc.c.key, rc.c.window_start], set_={"count": rc.c.count + 1}
            )
            .returning(rc.c.count)
        )
        with self._engine.begin() as conn:
            count = conn.execute(statement).scalar_one()
            if count == 1:
                # First request of a new window for this key. Every limit uses the same
                # window length, so ANY row of an earlier window is over, whatever its key.
                # (Deleting only this key's old rows left a row behind for every made-up
                # email that never came back.)
                conn.execute(sa.delete(rc).where(rc.c.window_start < window_start))
        return count

    # ------------------------------------------- what a user owns (owner in SQL)

    def _owned(self, table: sa.Table, id_column: sa.Column, owner_id: str | None) -> sa.Select:
        # `owner_id=None` means "any owner" and is passed only by the admin_ methods below.
        query = sa.select(table)
        return query if owner_id is None else query.where(table.c.owner_id == owner_id)

    def _get(
        self, table: sa.Table, id_column: sa.Column, item_id: str, owner_id: str | None
    ) -> Row | None:
        query = self._owned(table, id_column, owner_id).where(id_column == item_id)
        with self._engine.connect() as conn:
            row = conn.execute(query).mappings().first()
        return dict(row) if row else None

    def _list(
        self, table: sa.Table, id_column: sa.Column, owner_id: str | None, limit: int, offset: int
    ) -> list[Row]:
        query = (
            self._owned(table, id_column, owner_id)
            .order_by(table.c.created_at.desc(), id_column)
            .limit(limit)
            .offset(offset)
        )
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(query).mappings()]

    def get_document(self, owner_id: str, document_id: str) -> Row | None:
        return self._get(t.user_documents, t.user_documents.c.document_id, document_id, owner_id)

    def list_documents(self, owner_id: str, limit: int, offset: int) -> list[Row]:
        return self._list(t.user_documents, t.user_documents.c.document_id, owner_id, limit, offset)

    def get_answer(self, owner_id: str, answer_id: str) -> Row | None:
        return self._get(t.user_answers, t.user_answers.c.answer_id, answer_id, owner_id)

    def list_answers(self, owner_id: str, limit: int, offset: int) -> list[Row]:
        return self._list(t.user_answers, t.user_answers.c.answer_id, owner_id, limit, offset)

    def get_job(self, owner_id: str, job_id: str) -> Row | None:
        return self._get(t.jobs, t.jobs.c.job_id, job_id, owner_id)

    def list_jobs(self, owner_id: str, limit: int, offset: int) -> list[Row]:
        return self._list(t.jobs, t.jobs.c.job_id, owner_id, limit, offset)

    def create_document(self, owner_id: str, title: str, source_name: str, now: datetime) -> Row:
        """Record a document with no file behind it. The upload route uses `create_upload`."""
        row = {
            "document_id": new_id(),
            "owner_id": owner_id,
            "title": title,
            "source_name": source_name,
            "status": "queued",
            "engine_document_id": None,
            "created_at": now,
        }
        with self._engine.begin() as conn:
            conn.execute(sa.insert(t.user_documents).values(row))
        return row

    def storage_used(self, owner_id: str) -> int:
        """How many bytes this owner's files take, by the sizes recorded at upload."""
        docs = t.user_documents
        with self._engine.connect() as conn:
            return conn.execute(
                sa.select(sa.func.coalesce(sa.func.sum(docs.c.size_bytes), 0)).where(
                    docs.c.owner_id == owner_id
                )
            ).scalar_one()

    def document_by_sha256(self, owner_id: str, sha256: str) -> Row | None:
        docs = t.user_documents
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.select(docs).where(docs.c.owner_id == owner_id, docs.c.sha256 == sha256)
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def create_upload(self, owner_id: str, **file: Any) -> tuple[Row, Row | None, bool]:
        """`_create_upload`, tried again when the duplicate it found vanished under it."""
        for _ in range(3):
            try:
                return self._create_upload(owner_id, **file)
            except _Vanished:
                continue
        raise RuntimeError("an upload kept racing a delete of the same file")

    def _create_upload(
        self,
        owner_id: str,
        *,
        title: str,
        source_name: str,
        sha256: str,
        size_bytes: int,
        media_type: str,
        now: datetime,
        max_attempts: int,
    ) -> tuple[Row, Row | None, bool]:
        """Record an uploaded file and queue its ingest job: (document, job, was it new).

        Duplicate detection is the unique index on (owner, sha256), not a look-up before the
        insert: two uploads of the same file arriving together both find "nothing there yet"
        when they look, and only the database can let exactly one of them in.

        The same bytes again: the document that exists is returned and nothing is queued,
        unless its last ingest failed or was cancelled; then a new job is queued for it.
        """
        docs, row = t.user_documents, None
        new = {
            "document_id": new_id(),
            "owner_id": owner_id,
            "title": title,
            "source_name": source_name,
            "status": "queued",
            "engine_document_id": None,
            "created_at": now,
            "sha256": sha256,
            "size_bytes": size_bytes,
            "media_type": media_type,
        }
        with self._engine.begin() as conn:
            made = conn.execute(
                pg_insert(docs)
                .values(new)
                .on_conflict_do_nothing(index_elements=[docs.c.owner_id, docs.c.sha256])
                .returning(docs)
            ).mappings()
            row = made.first()
            if row is not None:
                job = self._add_job(conn, owner_id, "ingest", row["document_id"], now, max_attempts)
                return dict(row), job, True
            # FOR UPDATE: two repeats of a failed upload must not both queue a new job.
            existing = (
                conn.execute(
                    sa.select(docs)
                    .where(docs.c.owner_id == owner_id, docs.c.sha256 == sha256)
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            if existing is None:
                # The row that made the insert do nothing was deleted a moment later.
                # `create_upload` tries the whole thing once more.
                raise _Vanished
            existing = dict(existing)
            if existing["status"] in ("failed", "cancelled"):
                conn.execute(
                    sa.update(docs)
                    .where(docs.c.document_id == existing["document_id"])
                    .values(status="queued", error=None)
                )
                existing.update(status="queued", error=None)
                job = self._add_job(
                    conn, owner_id, "ingest", existing["document_id"], now, max_attempts
                )
                return existing, job, False
            return existing, self._latest_job(conn, owner_id, existing["document_id"]), False

    def delete_document(self, owner_id: str, document_id: str, now: datetime) -> Row | None:
        """Remove a document's record; returns the removed row (None when it is not theirs).

        A job still working on it is cancelled in the same transaction, so the worker's
        result, when it comes, is refused (see `finish_job`) and the worker cleans up.
        """
        docs, j = t.user_documents, t.jobs
        mine = sa.and_(docs.c.document_id == document_id, docs.c.owner_id == owner_id)
        with self._engine.begin() as conn:
            # A plain look first (it locks nothing): is it theirs at all?
            if conn.execute(sa.select(docs.c.document_id).where(mine)).first() is None:
                return None
            # Then the JOB before the DOCUMENT. Every write of the worker takes them in that
            # order too (job row, then its subject). Two transactions that lock the same two
            # rows in opposite orders can each end up waiting for the other: a deadlock.
            conn.execute(
                sa.update(j)
                .where(j.c.subject_id == document_id, j.c.status.in_(LIVE))
                .values(status="cancelled", finished_at=now, updated_at=now, **_UNLOCKED)
            )
            gone = conn.execute(sa.delete(docs).where(mine).returning(docs)).mappings().first()
            if gone is None:
                return None  # another request deleted it in between
        return dict(gone)

    def documents_not_owned(self, owner_id: str, document_ids: list[str]) -> list[str]:
        """Of `document_ids`, the ones this owner does not have (missing or somebody else's)."""
        docs = t.user_documents
        with self._engine.connect() as conn:
            own = set(
                conn.execute(
                    sa.select(docs.c.document_id).where(
                        docs.c.owner_id == owner_id, docs.c.document_id.in_(document_ids)
                    )
                ).scalars()
            )
        return [d for d in document_ids if d not in own]

    def create_question(
        self, owner_id: str, question: str, request: Row, now: datetime, max_attempts: int = 3
    ) -> tuple[Row, Row]:
        """Record a question and the job that will answer it, together or not at all."""
        answer = {
            "answer_id": new_id(),
            "owner_id": owner_id,
            "question": question,
            "status": "queued",
            "request": request,
            "body": None,
            "created_at": now,
        }
        with self._engine.begin() as conn:
            conn.execute(sa.insert(t.user_answers).values(answer))
            job = self._add_job(conn, owner_id, "ask", answer["answer_id"], now, max_attempts)
        return answer, job

    def documents_of(self, owner_id: str, document_ids: list[str] | None) -> list[Row]:
        """This owner's documents (all of them, or the named ones), whatever their state."""
        docs = t.user_documents
        query = sa.select(docs).where(docs.c.owner_id == owner_id)
        if document_ids is not None:
            query = query.where(docs.c.document_id.in_(document_ids))
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(query).mappings()]

    # ----------------------------------------------------------- the job queue
    #
    # The queue is the `jobs` table. A job goes  queued -> running -> done | failed,  back to
    # `queued` when a try failed and tries are left, and to `cancelled` from queued or running.
    # The document or answer a job works on (its "subject") is moved in the SAME transaction
    # as the job, so the two can never tell different stories.

    def _add_job(
        self,
        conn: sa.Connection,
        owner_id: str,
        kind: str,
        subject_id: str,
        now: datetime,
        max_attempts: int,
    ) -> Row:
        job = {
            "job_id": new_id(),
            "owner_id": owner_id,
            "kind": kind,
            "status": "queued",
            "subject_id": subject_id,
            "attempts": 0,
            "error": None,
            "created_at": now,
            "updated_at": now,
            "run_after": now,
            "max_attempts": max_attempts,
        }
        conn.execute(sa.insert(t.jobs).values(job))
        return job

    def _latest_job(self, conn: sa.Connection, owner_id: str, subject_id: str) -> Row | None:
        j = t.jobs
        row = (
            conn.execute(
                sa.select(j)
                .where(j.c.owner_id == owner_id, j.c.subject_id == subject_id)
                .order_by(j.c.created_at.desc(), j.c.job_id)
                .limit(1)
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def latest_job(self, owner_id: str, subject_id: str) -> Row | None:
        """The newest job for one of this owner's documents or answers."""
        with self._engine.connect() as conn:
            return self._latest_job(conn, owner_id, subject_id)

    @staticmethod
    def _set_subject(conn: sa.Connection, job: Any, **values: Any) -> int:
        """Move the job's document or answer along with the job. Returns rows changed (0 or 1)."""
        if job["kind"] == "ingest":
            table, column = t.user_documents, t.user_documents.c.document_id
        else:
            table, column = t.user_answers, t.user_answers.c.answer_id
        done = conn.execute(sa.update(table).where(column == job["subject_id"]).values(**values))
        return done.rowcount

    def claim_job(self, worker: str, now: datetime) -> Row | None:
        """Take the oldest job that is due, or None. Safe with any number of workers.

        Returns the job row; its `lock_token` is the worker's proof that the job is its own
        and has to be handed back with every later write.
        """
        with self._engine.begin() as conn:
            row = conn.execute(claim_statement(worker, new_id(), now)).mappings().first()
            if row is None:
                return None
            self._set_subject(conn, row, status="running", error=None)
        return dict(row)

    def heartbeat(self, job_id: str, lock_token: str, now: datetime, stage: str) -> bool:
        """ "Still working, now at `stage`." False: the job is no longer this worker's
        (cancelled, or taken back by the sweeper) and the worker should stop."""
        j = t.jobs
        with self._engine.begin() as conn:
            done = conn.execute(
                sa.update(j)
                .where(_held(job_id, lock_token))
                .values(heartbeat_at=now, updated_at=now, stage=stage)
            )
        return done.rowcount == 1

    def finish_job(self, job_id: str, lock_token: str, now: datetime, subject: Row) -> bool:
        """Mark the job done and write `subject` (the result) onto its document or answer.

        False, with NOTHING written, when the job is no longer this worker's: it was
        cancelled, its document was deleted, or the sweeper gave it to somebody else.
        """
        j = t.jobs
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.update(j)
                    .where(_held(job_id, lock_token))
                    .values(status="done", finished_at=now, updated_at=now, error=None, **_UNLOCKED)
                    .returning(j)
                )
                .mappings()
                .first()
            )
            if row is None:
                return False
            if self._set_subject(conn, row, status="done", error=None, **subject) == 0:
                # The document or answer vanished without its job being cancelled. Do not
                # leave a `done` job that points at nothing.
                conn.execute(sa.update(j).where(j.c.job_id == job_id).values(status="cancelled"))
                return False
        return True

    def fail_job(
        self,
        job_id: str,
        lock_token: str,
        now: datetime,
        error: str,
        *,
        retry: bool,
        backoff_base_s: float,
        backoff_cap_s: float,
    ) -> Row | None:
        """Record a failed try. The job after it (queued again, or failed), or None when the
        job is no longer this worker's.

        With `retry` and tries left, the job is queued again for LATER: after the first
        failure it waits `backoff_base_s`, then twice that, then four times, never more than
        `backoff_cap_s`. Trying again at once would hit the same broken thing again, and a
        hundred jobs doing so would keep it broken. The message is stored either way, so
        the owner can see why the job is waiting.
        """
        j = t.jobs
        message = clean_error(error)
        with self._engine.begin() as conn:
            row = (
                conn.execute(sa.select(j).where(_held(job_id, lock_token)).with_for_update())
                .mappings()
                .first()
            )
            if row is None:
                return None
            if retry and row["attempts"] < row["max_attempts"]:
                wait = min(backoff_base_s * 2 ** (row["attempts"] - 1), backoff_cap_s)
                values = {"status": "queued", "run_after": now + timedelta(seconds=wait)}
            else:
                values = {"status": "failed", "finished_at": now}
            values.update(error=message, updated_at=now, **_UNLOCKED)
            after = (
                conn.execute(sa.update(j).where(j.c.job_id == job_id).values(**values).returning(j))
                .mappings()
                .one()
            )
            self._set_subject(conn, after, status=after["status"], error=message)
        return dict(after)

    def sweep_stuck(self, now: datetime, stuck_after_s: float) -> list[Row]:
        """Take back every `running` job whose worker gave no sign of life for `stuck_after_s`.

        A worker that crashes cannot say so. What is left behind is a job that says `running`
        for ever. This finds those and queues them again, or fails them when their tries are
        used up (the claim already counted the try, so a job that crashes its worker every
        time cannot go round for ever). Returns the jobs as they are afterwards.
        """
        j = t.jobs
        cutoff = now - timedelta(seconds=stuck_after_s)
        swept: list[Row] = []
        with self._engine.begin() as conn:
            stuck = (
                conn.execute(
                    sa.select(j)
                    .where(j.c.status == "running", j.c.heartbeat_at < cutoff)
                    .order_by(j.c.job_id)
                    # Two sweepers at once: each takes the rows the other has not locked.
                    .with_for_update(skip_locked=True)
                )
                .mappings()
                .all()
            )
            for row in stuck:
                tries = f"try {row['attempts']} of {row['max_attempts']}"
                if row["attempts"] >= row["max_attempts"]:
                    values = {"status": "failed", "finished_at": now}
                    message = f"The worker stopped while running this job ({tries}). Given up."
                else:
                    values = {"status": "queued", "run_after": now}
                    message = f"The worker stopped while running this job ({tries}). Queued again."
                values.update(error=message, updated_at=now, **_UNLOCKED)
                after = (
                    conn.execute(
                        sa.update(j)
                        .where(j.c.job_id == row["job_id"])
                        .values(**values)
                        .returning(j)
                    )
                    .mappings()
                    .one()
                )
                self._set_subject(conn, after, status=after["status"], error=message)
                swept.append(dict(after))
        return swept

    def cancel_job(self, owner_id: str, job_id: str, now: datetime) -> tuple[Row, bool] | None:
        """Cancel one of this owner's jobs: (the job afterwards, whether this call changed it).

        None when the job is not theirs. A job that already ended is returned unchanged.
        A queued job simply never starts. A RUNNING job is marked cancelled at once and its
        lock token is cleared: the worker is not interrupted (it is one process doing one
        thing), but it finds out at its next sign of life, and whatever it tries to write
        after this moment is refused.
        """
        j = t.jobs
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.select(j)
                    .where(j.c.job_id == job_id, j.c.owner_id == owner_id)
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            if row["status"] not in LIVE:
                return dict(row), False
            after = (
                conn.execute(
                    sa.update(j)
                    .where(j.c.job_id == job_id)
                    .values(status="cancelled", finished_at=now, updated_at=now, **_UNLOCKED)
                    .returning(j)
                )
                .mappings()
                .one()
            )
            self._set_subject(conn, after, status="cancelled")
        return dict(after), True

    def queue_counts(self) -> dict[str, int]:
        """How many jobs are in each state (for the worker's log line and for an admin)."""
        j = t.jobs
        with self._engine.connect() as conn:
            found = conn.execute(sa.select(j.c.status, sa.func.count()).group_by(j.c.status))
            return {status: count for status, count in found}

    # ------------------------------------------------ admin only (any owner)

    def admin_list_users(self, limit: int, offset: int) -> list[Row]:
        query = sa.select(t.users).order_by(t.users.c.created_at, t.users.c.user_id)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query.limit(limit).offset(offset)).mappings()]

    def admin_get_user(self, user_id: str) -> Row | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.select(t.users).where(t.users.c.user_id == user_id))
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def admin_update_user(self, user_id: str, changes: Row) -> Row | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.update(t.users)
                    .where(t.users.c.user_id == user_id)
                    .values(**changes)
                    .returning(t.users)
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    # ------------------------------------------------ cost and latency

    def record_usage(self, rows: list[Row]) -> None:
        """Write rows of `usage_spans`. A span written before (same two ids) is left alone.

        `ON CONFLICT DO NOTHING` is what makes a second delivery harmless: an exporter that is
        not sure its last batch arrived sends it again.
        """
        columns = [c.name for c in t.usage_spans.columns]
        full = [{name: row.get(name) for name in columns} for row in rows]
        for row in full:
            row["name"] = str(row["name"])[:200]
            row["model"] = row["model"][:200] if row["model"] else row["model"]
            row["status"] = str(row["status"])[:20]
        with self._engine.begin() as conn:
            conn.execute(pg_insert(t.usage_spans).on_conflict_do_nothing(), full)

    def admin_usage_by_day(self, since: datetime) -> list[Row]:
        """One row per UTC day and user: counts, latency percentiles, tokens, charges.

        All of it is ONE `GROUP BY` query; PostgreSQL does the adding up. `FILTER (WHERE ...)`
        lets one pass over the rows count requests, jobs and model calls side by side.
        """
        u = t.usage_spans
        day = sa.cast(sa.func.timezone("UTC", u.c.started_at), sa.Date).label("day")
        is_call = u.c.kind == "llm_call"

        def count_of(*conditions: Any) -> Any:
            return sa.func.count().filter(*conditions)

        def percentile(share: float, kind: str) -> Any:
            # `percentile_cont` skips empty values, so "only rows of this kind" is said by
            # making every other row's value empty.
            only = sa.case((u.c.kind == kind, u.c.seconds))
            return sa.func.percentile_cont(share).within_group(only)

        def seconds_where(where: str) -> Any:
            return sa.func.sum(u.c.model_seconds).filter(u.c.model_where == where)

        query = (
            sa.select(
                day,
                u.c.owner_id,
                t.users.c.email,
                count_of(u.c.kind == "request").label("requests"),
                percentile(0.5, "request").label("request_p50_s"),
                percentile(0.95, "request").label("request_p95_s"),
                count_of(u.c.kind == "job").label("jobs"),
                percentile(0.5, "job").label("job_p50_s"),
                percentile(0.95, "job").label("job_p95_s"),
                count_of(is_call).label("model_calls"),
                count_of(is_call, u.c.model_where == "api").label("api_calls"),
                count_of(is_call, u.c.model_where == "unknown").label("unpriced_calls"),
                sa.func.sum(u.c.tokens_in).label("tokens_in"),
                sa.func.sum(u.c.tokens_out).label("tokens_out"),
                sa.func.sum(u.c.retries).label("retries"),
                seconds_where("local-gpu").label("gpu_seconds"),
                seconds_where("local-cpu").label("local_cpu_seconds"),
                sa.func.sum(u.c.api_cost_usd).label("api_cost_usd"),
            )
            .select_from(u.outerjoin(t.users, t.users.c.user_id == u.c.owner_id))
            .where(u.c.started_at >= since)
            .group_by(day, u.c.owner_id, t.users.c.email)
            .order_by(day.desc(), t.users.c.email.nulls_last(), u.c.owner_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings()]

    def admin_usage_recent(self, limit: int) -> list[Row]:
        u = t.usage_spans
        query = (
            sa.select(u, t.users.c.email)
            .select_from(u.outerjoin(t.users, t.users.c.user_id == u.c.owner_id))
            .order_by(u.c.started_at.desc(), u.c.span_id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings()]

    def admin_get(self, what: str, item_id: str) -> Row | None:
        table, column = _ADMIN_TABLES[what]
        return self._get(table, column, item_id, None)

    def admin_list(self, what: str, limit: int, offset: int) -> list[Row]:
        table, column = _ADMIN_TABLES[what]
        return self._list(table, column, None, limit, offset)


_ADMIN_TABLES = {
    "document": (t.user_documents, t.user_documents.c.document_id),
    "answer": (t.user_answers, t.user_answers.c.answer_id),
    "job": (t.jobs, t.jobs.c.job_id),
}


class _Vanished(Exception):
    """A duplicate document that was there for the insert and gone for the select."""


# A job that is still to do or being done. Everything else is an end state.
LIVE = ("queued", "running")
# What "nobody has this job" looks like. Written whenever a job leaves `running`.
_UNLOCKED: dict[str, Any] = {"locked_by": None, "lock_token": None, "stage": None}
ERROR_MAX_CHARS = 1000


def _held(job_id: str, lock_token: str) -> sa.ColumnElement[bool]:
    """ "This job, still running, still mine." The condition on every write by a worker."""
    j = t.jobs
    return sa.and_(j.c.job_id == job_id, j.c.lock_token == lock_token, j.c.status == "running")


def clean_error(text: str) -> str:
    """An error message fit to store and to show: no control characters, not too long.

    The text comes from an exception, and an exception about a broken file can carry bytes of
    that file. PostgreSQL refuses a zero byte in text, and then the write that should record
    the failure would itself fail.
    """
    cleaned = "".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in text).strip()
    return cleaned[:ERROR_MAX_CHARS] or "The job failed and gave no message."


def claim_statement(
    worker: str, lock_token: str, now: datetime, *, skip_locked: bool = True
) -> sa.Update:
    """ONE statement that takes the oldest due job, built so that two workers cannot both get it.

    The inner SELECT picks the job and LOCKS its row (`FOR UPDATE`). `SKIP LOCKED` adds: "a
    row somebody else has locked does not exist for me, give me the next one". So a second
    worker asking at the same instant neither waits for the first nor gets the same row. The
    outer UPDATE then marks the picked job `running`, in the same statement.

    The try is counted HERE (`attempts + 1`), not when the job ends: a worker that dies
    mid-job never reaches the end, and its try must count all the same.

    `skip_locked=False` exists for one test only, which shows what happens without it.
    """
    j = t.jobs
    due = (
        sa.select(j.c.job_id)
        .where(j.c.status == "queued", j.c.run_after <= now)
        .order_by(j.c.run_after, j.c.created_at, j.c.job_id)
        .limit(1)
        .with_for_update(skip_locked=skip_locked)
        .scalar_subquery()
    )
    return (
        sa.update(j)
        .where(j.c.job_id == due)
        .values(
            status="running",
            attempts=j.c.attempts + 1,
            locked_by=worker,
            lock_token=lock_token,
            locked_at=now,
            heartbeat_at=now,
            started_at=now,
            finished_at=None,
            updated_at=now,
            stage="claimed",
        )
        .returning(j)
    )
