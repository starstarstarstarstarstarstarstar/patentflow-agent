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
        """Record a document for its owner. The upload route of step 18 calls this."""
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

    def delete_document(self, owner_id: str, document_id: str) -> bool:
        docs = t.user_documents
        with self._engine.begin() as conn:
            done = conn.execute(
                sa.delete(docs).where(
                    docs.c.document_id == document_id, docs.c.owner_id == owner_id
                )
            )
        return done.rowcount == 1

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
        self, owner_id: str, question: str, request: Row, now: datetime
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
        job = {
            "job_id": new_id(),
            "owner_id": owner_id,
            "kind": "ask",
            "status": "queued",
            "subject_id": answer["answer_id"],
            "attempts": 0,
            "error": None,
            "created_at": now,
            "updated_at": now,
        }
        with self._engine.begin() as conn:
            conn.execute(sa.insert(t.user_answers).values(answer))
            conn.execute(sa.insert(t.jobs).values(job))
        return answer, job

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
