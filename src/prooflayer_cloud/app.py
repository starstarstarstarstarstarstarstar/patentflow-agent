"""The web service: sign-up, sign-in, and every route behind a check of who is asking.

Three groups of routes, and the group decides the check, so a new route cannot forget it:

    public    /health and /v1/auth/*      no token needed
    signed    /v1/*                       the router itself requires a valid access token
    admin     /v1/admin/*                 the router itself requires the role `admin`

A test walks the route table and fails when a route outside the public list answers without
a token. Read `docs/cloud/SPEC.md` (threat model) before changing this file.

No `from __future__ import annotations` here: FastAPI reads the type hints of the route
functions when the app is built, and with that import the names defined inside `create_app`
would be plain text it cannot look up.
"""

import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, FastAPI, Path, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool

import prooflayer_cloud
from prooflayer.api.app import RequestIdMiddleware, read_limited
from prooflayer.api.service import ACCEPTED_CONTENT, clean_source_name, detect_media_type
from prooflayer.ids import document_id_for, sha256_hex
from prooflayer_cloud import dashboard as d
from prooflayer_cloud import schemas as s
from prooflayer_cloud import usage as u
from prooflayer_cloud.db import CloudDb, Principal, RefreshRefused, head_revision
from prooflayer_cloud.errors import (
    CloudError,
    error_responses,
    install_error_handlers,
    not_found,
    not_signed_in,
)
from prooflayer_cloud.middleware import (
    BodyLimitMiddleware,
    SecurityHeadersMiddleware,
    security_headers,
)
from prooflayer_cloud.security import (
    ACCESS_PREFIX,
    REFRESH_PREFIX,
    Passwords,
    email_key,
    new_token,
)
from prooflayer_cloud.settings import OFFSET_MAX, PAGE_SIZE_DEFAULT, PAGE_SIZE_MAX, CloudSettings
from prooflayer_cloud.storage import remove_upload, save_upload
from prooflayer_cloud.telemetry import TRACE_HEADER, TraceMiddleware, note_job
from prooflayer_cloud.worker import collection_of

# Who did what, for a person reading the log later. Never a password, never a token.
audit = logging.getLogger("prooflayer_cloud.audit")

REFRESH_COOKIE = "pl_refresh"
# The browser sends the refresh cookie to these paths only, so it does not travel with
# every ordinary request.
AUTH_PATH = "/v1/auth"
UPLOAD_ROUTE = ("POST", "/v1/documents")
TITLE_MAX_CHARS = 300

DESCRIPTION = """ProofLayer Cloud: accounts, ownership and jobs around the ProofLayer engine.

Sign in at `POST /v1/auth/sign-in`, then send `Authorization: Bearer <access token>`.
Every error has one body: `{"error": {"code", "message", "details", "request_id", "trace_id"}}`.
"""

IdPath = Annotated[str, Path(pattern=s.ID_PATTERN, description="32 hexadecimal characters")]
RunId = Annotated[str, Path(pattern=d.RUN_ID_PATTERN, description="An EvalBench run id")]
RunIdQuery = Annotated[str, Query(pattern=d.RUN_ID_PATTERN, description="An EvalBench run id")]
RetrieverQuery = Annotated[
    str | None,
    Query(pattern=d.RETRIEVER_PATTERN, description="Compare this retriever of the run"),
]
Limit = Annotated[int, Query(ge=1, le=PAGE_SIZE_MAX, description="How many to return")]
Offset = Annotated[int, Query(ge=0, le=OFFSET_MAX, description="How many to skip")]


def utc_now() -> datetime:
    return datetime.now(UTC)


def create_app(
    settings: CloudSettings | None = None,
    *,
    clock: Callable[[], datetime] = utc_now,
) -> FastAPI:
    """Build the application. `clock` is replaced in tests to move time without waiting."""
    settings = settings or CloudSettings()
    db = CloudDb(settings.database_url)
    at, head = db.current_revision(), head_revision()
    if at != head:
        db.close()
        raise RuntimeError(
            f"the database is at migration {at!r} and the code needs {head!r}; "
            "run: python -m prooflayer_cloud migrate"
        )
    passwords = Passwords(
        memory_kib=settings.argon2_memory_kib,
        time_cost=settings.argon2_time_cost,
        parallelism=settings.argon2_parallelism,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        # Set by `serve`: sends the spans still waiting (the usage rows among them) while the
        # database is still open.
        if app.state.before_db_close is not None:
            app.state.before_db_close()
        if app.state.engine_store is not None:
            app.state.engine_store.close()
        db.close()

    app = FastAPI(
        title="ProofLayer Cloud API",
        version=prooflayer_cloud.__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        # This FastAPI version traces requests by itself as soon as the process has tracing
        # set up. Its span is switched OFF here, because it believes two headers any caller
        # can send: `traceparent` (the request is hung under a trace id the caller chose)
        # and `baggage` (values the caller wrote travel into our spans, and "who is the
        # owner" travels that way inside a job). `TraceMiddleware` below opens the one span
        # of a request from an empty context instead. `docs/cloud/DEBUGGING-NOTES.md` note 28.
        telemetry={"tracing": False},
    )
    app.state.db = db
    app.state.settings = settings
    app.state.engine_store = None
    app.state.before_db_close = None
    eval_folder = d.EvalFolder(settings.eval_dir)
    prices = u.Prices(settings.prices_file)  # read once; a broken price file stops the start
    engine_store_lock = threading.Lock()

    def engine_store() -> Any:
        """The engine's tables, opened the first time a document is deleted.

        The web process does not ingest or search (the worker does), but deleting a document
        must also remove its chunks, and that should not wait for a worker to be running.
        """
        with engine_store_lock:
            if app.state.engine_store is None:
                from prooflayer.store.postgres import PostgresStore

                app.state.engine_store = PostgresStore(settings.database_url)
            return app.state.engine_store

    # The LAST one added is the OUTERMOST: a request passes request id, then security
    # headers, then CORS, then the body limit, then the routes.
    app.add_middleware(
        BodyLimitMiddleware,
        limit=settings.max_body_bytes,
        overrides={UPLOAD_ROUTE: settings.max_upload_bytes},
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.cors_origin],  # one named origin, never "*"
        allow_credentials=True,  # the refresh cookie
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", TRACE_HEADER, "Retry-After"],
        max_age=600,
    )
    app.add_middleware(
        SecurityHeadersMiddleware, https=settings.cookie_secure, docs_enabled=settings.docs_enabled
    )
    app.add_middleware(RequestIdMiddleware)
    # Outermost of all: the trace covers everything the request passes through, and its id is
    # known to every layer inside (the body limit's own error body among them).
    app.add_middleware(TraceMiddleware)
    install_error_handlers(app, security_headers(https=settings.cookie_secure))

    # ------------------------------------------------------------ helpers

    def address_of(request: Request) -> str:
        # The address of whoever opened the connection. This function does not read
        # `X-Forwarded-For` (anybody can type that header), but the SERVER in front of it
        # may rewrite `request.client` from it: uvicorn does so by default for callers on
        # this machine. `python -m prooflayer_cloud serve` switches that off
        # (`__main__.server_config`); another way of running the app must do the same.
        return request.client.host if request.client else "unknown"

    def limit(name: str, key: str, allowed: int) -> None:
        """Count one request for `key`; raise 429 when it is over `allowed` in this window."""
        window = settings.rate_window_s
        seconds = int(clock().timestamp())
        start = seconds - seconds % window
        count = db.hit(f"{name}:{key}", datetime.fromtimestamp(start, UTC))
        if count > allowed:
            audit.warning("rate limit: %s (%s in %ss, allowed %s)", name, count, window, allowed)
            raise CloudError(
                429,
                "rate_limited",
                "Too many requests. Try again later.",
                headers={"Retry-After": str(max(1, start + window - seconds))},
            )

    def issue(response: Response, user: dict[str, Any], *, rotate_from: str | None) -> s.TokenOut:
        """Make a token pair for `user`: a new session, or the next pair of an old one."""
        access, refresh = new_token(ACCESS_PREFIX), new_token(REFRESH_PREFIX)
        ttl = (settings.access_ttl_s, settings.refresh_ttl_s)
        if rotate_from is None:
            if db.open_session(user["user_id"], access, refresh, clock(), *ttl) is None:
                # Switched off between the password check and this line.
                raise CloudError(401, "invalid_credentials", "The email or the password is wrong.")
        else:
            user = db.rotate(
                rotate_from, access, refresh, clock(), *ttl, settings.session_max_age_s
            )
        response.set_cookie(
            REFRESH_COOKIE,
            refresh,
            max_age=settings.refresh_ttl_s,
            path=AUTH_PATH,
            httponly=True,  # page scripts cannot read it, so a script injection cannot steal it
            secure=settings.cookie_secure,
            samesite="strict",  # never sent on a request that another site started
        )
        return s.TokenOut(
            access_token=access, expires_in=settings.access_ttl_s, user=s.UserOut(**user)
        )

    def same_origin_or_no_browser(request: Request) -> None:
        """For the routes that act on the COOKIE alone (refresh, sign-out).

        A browser always says which page started a POST (the `Origin` header). If that page
        is not our front end, refuse. A program that is not a browser sends no `Origin` and
        has no cookie jar another site could abuse, so it passes.
        """
        origin = request.headers.get("origin")
        if origin is not None and origin != settings.cors_origin:
            raise CloudError(403, "origin_not_allowed", "This origin may not use this route.")

    bearer = HTTPBearer(auto_error=False, description="The access token from sign-in")

    def current(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Principal:
        if credentials is None or not credentials.credentials.startswith(ACCESS_PREFIX):
            raise not_signed_in()
        principal = db.principal_for(credentials.credentials, clock())
        if principal is None:
            raise not_signed_in()
        request.state.principal = principal
        return principal

    Signed = Annotated[Principal, Depends(current)]  # noqa: N806  (reads as a type below)

    def require_admin(principal: Signed) -> Principal:
        if not principal.is_admin:
            raise CloudError(403, "admin_only", "This route is for administrators.")
        return principal

    Admin = Annotated[Principal, Depends(require_admin)]  # noqa: N806

    public = APIRouter()
    signed = APIRouter(
        prefix="/v1", dependencies=[Depends(current)], responses=error_responses(401, 422)
    )
    admin = APIRouter(
        prefix="/v1/admin",
        tags=["admin"],
        dependencies=[Depends(require_admin)],
        responses=error_responses(401, 403, 422),
    )

    # ------------------------------------------------------------- public

    @public.get("/health", tags=["health"], response_model=s.Health, responses=error_responses(503))
    def health() -> s.Health:
        try:
            at = db.current_revision()
        except sa.exc.OperationalError as error:
            raise CloudError(503, "not_ready", "The database cannot be reached.") from error
        return s.Health(status="ok", version=prooflayer_cloud.__version__, migration=at or "none")

    @public.post(
        "/v1/auth/sign-up",
        tags=["auth"],
        status_code=201,
        response_model=s.UserOut,
        responses=error_responses(409, 422, 429),
    )
    def sign_up(body: s.SignUpIn, request: Request) -> s.UserOut:
        limit("signup:addr", address_of(request), settings.signup_per_address)
        # Everybody who signs up is a `user`. There is no field to ask for another role;
        # an admin is made on the server (`python -m prooflayer_cloud create-admin`).
        made = db.create_user(
            body.email, passwords.hash(body.password.get_secret_value()), "user", clock()
        )
        if made is None:
            raise CloudError(409, "email_taken", "There is already an account with this email.")
        audit.info("sign-up user=%s", made["user_id"])
        return s.UserOut(**made)

    @public.post(
        "/v1/auth/sign-in",
        tags=["auth"],
        response_model=s.TokenOut,
        responses=error_responses(401, 422, 429),
    )
    def sign_in(body: s.SignInIn, request: Request, response: Response) -> s.TokenOut:
        # Counted BEFORE the password is looked at, whether or not the account exists: so
        # guessing is slowed for one address and for one account, and the limit itself does
        # not reveal which emails have an account.
        limit("signin:addr", address_of(request), settings.signin_per_address)
        limit("signin:email", email_key(body.email), settings.signin_per_email)
        user = db.user_by_email(body.email)
        password = body.password.get_secret_value()
        ok = passwords.verify(user["password_hash"] if user else None, password)
        if not ok or user is None or not user["is_active"]:
            audit.info("sign-in refused email_key=%s", email_key(body.email))
            # One answer for "no such account", "wrong password" and "switched off".
            raise CloudError(401, "invalid_credentials", "The email or the password is wrong.")
        if passwords.needs_rehash(user["password_hash"]):
            # The cost settings were raised since this hash was made. This is the one moment
            # the server holds the password, so the stronger hash is made now.
            db.set_password_hash(user["user_id"], passwords.hash(password))
        audit.info("sign-in user=%s", user["user_id"])
        return issue(response, user, rotate_from=None)

    @public.post(
        "/v1/auth/refresh",
        tags=["auth"],
        response_model=s.TokenOut,
        responses=error_responses(401, 403, 429),
        dependencies=[Depends(same_origin_or_no_browser)],
    )
    def refresh(request: Request, response: Response) -> s.TokenOut:
        limit("refresh:addr", address_of(request), settings.refresh_per_address)
        token = request.cookies.get(REFRESH_COOKIE, "")
        try:
            if not token.startswith(REFRESH_PREFIX):
                raise RefreshRefused("missing")
            return issue(response, {}, rotate_from=token)
        except RefreshRefused as refused:
            # The reason goes to the log. The caller gets one answer and loses the cookie.
            audit.warning("refresh refused: %s", refused.reason)
            error = not_signed_in()
            error.headers["Set-Cookie"] = _expired_cookie(settings.cookie_secure)
            raise error from refused

    @public.post(
        "/v1/auth/sign-out",
        tags=["auth"],
        status_code=204,
        responses=error_responses(403),
        dependencies=[Depends(same_origin_or_no_browser)],
    )
    def sign_out(
        request: Request,
        response: Response,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> None:
        # Ends the session of the refresh cookie AND the session of the access token. They
        # are usually the same one. They differ when two accounts are open in two tabs of
        # one browser (one cookie, two tokens); ending only the cookie's session would
        # leave the caller's own token alive after "sign out".
        # Signing out twice, or with nothing valid, is still a 204: the caller IS signed out.
        ended = {db.session_of_refresh(request.cookies.get(REFRESH_COOKIE, ""))}
        if credentials is not None:
            principal = db.principal_for(credentials.credentials, clock())
            ended.add(principal.session_id if principal else None)
        for session_id in sorted(ended - {None}):
            db.end_sessions(clock(), "sign_out", session_id=session_id)
            audit.info("sign-out session=%s", session_id)
        response.delete_cookie(REFRESH_COOKIE, path=AUTH_PATH)

    # ------------------------------------------------------------- signed

    @signed.post(
        "/auth/sign-out-all", tags=["auth"], status_code=204, summary="End every session of mine"
    )
    def sign_out_all(me: Signed, response: Response) -> None:
        ended = db.end_sessions(clock(), "sign_out_all", user_id=me.user_id)
        audit.info("sign-out-all user=%s sessions=%s", me.user_id, ended)
        response.delete_cookie(REFRESH_COOKIE, path=AUTH_PATH)

    @signed.get("/me", tags=["auth"], response_model=s.UserOut)
    def read_me(me: Signed) -> s.UserOut:
        user = db.admin_get_user(me.user_id)  # my own row, by my own id
        assert user is not None
        return s.UserOut(**user)

    @signed.get("/documents", tags=["documents"], response_model=list[s.DocumentOut])
    def list_documents(
        me: Signed, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> list[dict[str, Any]]:
        return db.list_documents(me.user_id, limit, offset)

    @signed.get(
        "/documents/{document_id}",
        tags=["documents"],
        response_model=s.DocumentOut,
        responses=error_responses(404),
    )
    def read_document(document_id: IdPath, me: Signed) -> dict[str, Any]:
        found = db.get_document(me.user_id, document_id)
        if found is None:
            raise not_found("document")
        return found

    @signed.delete(
        "/documents/{document_id}",
        tags=["documents"],
        status_code=204,
        responses=error_responses(404),
    )
    def delete_document(document_id: IdPath, me: Signed) -> None:
        # The record goes first, in one transaction with the cancelling of its job. From
        # that moment the document is gone for every route and for every later question.
        # The chunks and the file follow; if one of those steps fails, what is left behind
        # can no longer be reached (a search only reads documents that have a record).
        gone = db.delete_document(me.user_id, document_id, clock())
        if gone is None:
            raise not_found("document")
        if gone["sha256"] and db.document_by_sha256(me.user_id, gone["sha256"]) is None:
            # (Unless the same file was uploaded again in this very moment: then the file
            # and the chunks are the new document's.) The engine's id is worked out from
            # the owner and the bytes, not read from the record: a try that saved chunks and
            # failed later leaves the record without an id and the chunks in place.
            engine_id = document_id_for(collection_of(me.user_id), gone["sha256"])
            engine_store().delete_document(engine_id)
            remove_upload(settings.upload_dir, me.user_id, gone["sha256"])
        elif gone["engine_document_id"] and not gone["sha256"]:
            engine_store().delete_document(gone["engine_document_id"])
        audit.info("document deleted user=%s document=%s", me.user_id, document_id)

    def store_upload(
        me: Principal, data: bytes, filename: str | None, title: str | None, response: Response
    ) -> dict[str, Any]:
        # The kind of file is read from the BYTES. The name is whatever the sender typed.
        media_type = detect_media_type(data)
        digest = sha256_hex(data)
        source_name = clean_source_name(filename)
        shown = "".join(ch for ch in (title or "") if ch.isprintable()).strip()[:TITLE_MAX_CHARS]
        if db.document_by_sha256(me.user_id, digest) is None:
            used = db.storage_used(me.user_id)
            if used + len(data) > settings.user_storage_bytes:
                raise CloudError(
                    413,
                    "storage_quota_exceeded",
                    f"Your files take {used} bytes and this one {len(data)}; the limit for one "
                    f"account is {settings.user_storage_bytes} bytes. Delete a document first.",
                )
        # The file first, the record second. A file without a record is invisible and is
        # overwritten by the next upload of the same bytes; a record without a file would be
        # a job that can only fail.
        save_upload(settings.upload_dir, me.user_id, digest, data)
        document, job, created = db.create_upload(
            me.user_id,
            title=shown or source_name,
            source_name=source_name,
            sha256=digest,
            size_bytes=len(data),
            media_type=media_type,
            now=clock(),
            max_attempts=settings.job_max_attempts,
        )
        response.status_code = 201 if created else 200
        audit.info(
            "upload user=%s document=%s bytes=%s new=%s",
            me.user_id,
            document["document_id"],
            len(data),
            created,
        )
        note_job(job["job_id"] if job else None)
        return {
            "document": document,
            "job_id": job["job_id"] if job else None,
            "duplicate": not created,
        }

    @signed.post(
        "/documents",
        tags=["documents"],
        status_code=201,
        response_model=s.UploadOut,
        responses={
            200: {"model": s.UploadOut, "description": "You already had this exact file"},
            **error_responses(400, 413, 415, 429),
        },
        summary="Upload a file (the raw bytes as the body) and queue its ingest",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    kind: {"schema": {"type": "string", "format": "binary"}}
                    for kind in [*ACCEPTED_CONTENT, "application/octet-stream"]
                },
            }
        },
    )
    async def upload_document(
        request: Request,
        response: Response,
        me: Signed,
        filename: Annotated[
            str | None, Query(max_length=300, description="Shown back to you; never used as a path")
        ] = None,
        title: Annotated[str | None, Query(max_length=TITLE_MAX_CHARS)] = None,
    ) -> dict[str, Any]:
        """The body is the file itself: PDF, XML or UTF-8 text, at most the server's limit.

        `async def`, unlike the other routes: reading the body piece by piece has to be
        awaited. Everything that talks to the database or the disk is then run on a worker
        thread (`run_in_threadpool`), so one slow upload does not hold up every other request.
        The caller is known before a single byte of the body is read (`me` comes first).
        """
        await run_in_threadpool(limit, "upload:user", me.user_id, settings.upload_per_user)
        data = await read_limited(request, settings.max_upload_bytes)
        return await run_in_threadpool(store_upload, me, data, filename, title, response)

    @signed.get(
        "/documents/{document_id}/status",
        tags=["documents"],
        response_model=s.DocumentStatusOut,
        responses=error_responses(404),
        summary="Where a document's ingest stands, with its newest job",
    )
    def document_status(document_id: IdPath, me: Signed) -> dict[str, Any]:
        found = db.get_document(me.user_id, document_id)
        if found is None:
            raise not_found("document")
        return {"document": found, "job": db.latest_job(me.user_id, document_id)}

    @signed.get(
        "/documents/{document_id}/passages",
        tags=["documents"],
        response_model=s.DocumentPassagesOut,
        responses=error_responses(404, 409),
        summary="The text of a document, passage by passage, with page numbers",
    )
    def document_passages(
        document_id: IdPath, me: Signed, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> dict[str, Any]:
        # The owner is checked in the SQL of this read; the engine id comes from the
        # owner's OWN record, never from the request, so no id typed into the address bar
        # can reach another person's chunks.
        found = db.get_document(me.user_id, document_id)
        if found is None:
            raise not_found("document")
        if found["status"] != "done" or not found.get("engine_document_id"):
            raise CloudError(
                409, "document_not_ready", f"The document is {found['status']}, not done."
            )
        # All chunks are read and then cut to the page asked for. Simple, and fine for the
        # 25 MiB a file may have; a much larger limit would want the cut made in the SQL.
        chunks = engine_store().chunks_of(found["engine_document_id"])
        chunks.sort(key=lambda chunk: chunk.ordinal)
        return {
            "document": found,
            "total": len(chunks),
            "passages": [
                {
                    "chunk_id": chunk.chunk_id,
                    "ordinal": chunk.ordinal,
                    "kind": chunk.kind.value,
                    "text": chunk.text,
                    "heading_path": chunk.heading_path,
                    "pages": sorted({span.page_number for span in chunk.spans}),
                }
                for chunk in chunks[offset : offset + limit]
            ],
        }

    @signed.post(
        "/ask",
        tags=["answers"],
        status_code=202,
        response_model=s.AskAccepted,
        responses=error_responses(404, 429),
        summary="Ask a question of my documents (a queued job; the worker answers it)",
    )
    def ask(body: s.AskIn, request: Request, me: Signed) -> s.AskAccepted:
        limit("ask:user", me.user_id, settings.ask_per_user)
        limit("ask:addr", address_of(request), settings.ask_per_address)
        # A document id in the body is checked like one in the path: somebody else's
        # document and a document that does not exist get the same answer.
        if body.document_ids and db.documents_not_owned(me.user_id, body.document_ids):
            raise not_found("document")
        answer, job = db.create_question(
            me.user_id,
            body.question,
            {"mode": body.mode, "document_ids": body.document_ids},
            clock(),
            settings.job_max_attempts,
        )
        note_job(job["job_id"])
        return s.AskAccepted(
            answer_id=answer["answer_id"], job_id=job["job_id"], status=job["status"]
        )

    @signed.get("/answers", tags=["answers"], response_model=list[s.AnswerOut])
    def list_answers(
        me: Signed, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> list[dict[str, Any]]:
        return db.list_answers(me.user_id, limit, offset)

    @signed.get(
        "/answers/{answer_id}",
        tags=["answers"],
        response_model=s.AnswerOut,
        responses=error_responses(404),
    )
    def read_answer(answer_id: IdPath, me: Signed) -> dict[str, Any]:
        found = db.get_answer(me.user_id, answer_id)
        if found is None:
            raise not_found("answer")
        return found

    def finished_answer(me: Principal, answer_id: str) -> dict[str, Any]:
        found = db.get_answer(me.user_id, answer_id)
        if found is None:
            raise not_found("answer")
        if found["status"] != "done" or found["body"] is None:
            why = f" ({found['error']})" if found.get("error") else ""
            raise CloudError(
                409, "answer_not_ready", f"The answer is {found['status']}, not done{why}."
            )
        return found

    @signed.get(
        "/answers/{answer_id}/claims",
        tags=["answers"],
        response_model=s.ClaimsOut,
        responses=error_responses(404, 409),
        summary="The claims of a finished answer, each with its quotes and its verdict",
    )
    def answer_claims(answer_id: IdPath, me: Signed) -> dict[str, Any]:
        found = finished_answer(me, answer_id)
        # The stored body carries the ENGINE's own answer id; the id of this route wins.
        return {**found["body"], "answer_id": answer_id, "question": found["question"]}

    @signed.get(
        "/answers/{answer_id}/evidence",
        tags=["answers"],
        response_model=s.EvidenceOut,
        responses=error_responses(404, 409),
        summary="The source passages the claims of a finished answer quote",
    )
    def answer_evidence(answer_id: IdPath, me: Signed) -> dict[str, Any]:
        return {"answer_id": answer_id, "passages": passages_of(finished_answer(me, answer_id))}

    @signed.get("/jobs", tags=["jobs"], response_model=list[s.JobOut])
    def list_jobs(
        me: Signed, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> list[dict[str, Any]]:
        return db.list_jobs(me.user_id, limit, offset)

    @signed.get(
        "/jobs/{job_id}", tags=["jobs"], response_model=s.JobOut, responses=error_responses(404)
    )
    def read_job(job_id: IdPath, me: Signed) -> dict[str, Any]:
        found = db.get_job(me.user_id, job_id)
        if found is None:
            raise not_found("job")
        return found

    @signed.post(
        "/jobs/{job_id}/cancel",
        tags=["jobs"],
        response_model=s.JobOut,
        responses=error_responses(404, 409),
        summary="Cancel a job that is queued or running",
    )
    def cancel_job(job_id: IdPath, me: Signed) -> dict[str, Any]:
        found = db.cancel_job(me.user_id, job_id, clock())
        if found is None:
            raise not_found("job")
        job, changed = found
        if not changed:
            raise CloudError(409, "job_already_ended", f"The job is already {job['status']}.")
        audit.info("job cancelled user=%s job=%s", me.user_id, job_id)
        return job

    # -------------------------------------------------------------- admin

    def admin_item(what: str, item_id: str, who: Principal) -> dict[str, Any]:
        found = db.admin_get(what, item_id)
        if found is None:
            raise not_found(what)
        # Reading another person's data is allowed to an admin and is written down.
        audit.info(
            "admin read admin=%s %s=%s owner=%s", who.user_id, what, item_id, found["owner_id"]
        )
        return found

    @admin.get("/users", response_model=list[s.UserOut])
    def admin_users(
        who: Admin, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> list[dict[str, Any]]:
        audit.info("admin list admin=%s what=%s", who.user_id, "users")
        return db.admin_list_users(limit, offset)

    @admin.patch("/users/{user_id}", response_model=s.UserOut, responses=error_responses(404, 409))
    def admin_update_user(user_id: IdPath, body: s.UserPatch, who: Admin) -> dict[str, Any]:
        if user_id == who.user_id:
            # An admin who demotes or switches off their own account could leave the service
            # with no admin at all. Another admin has to do it.
            raise CloudError(409, "not_on_yourself", "Another admin has to change your account.")
        updated = db.admin_update_user(user_id, body.model_dump(exclude_none=True))
        if updated is None:
            raise not_found("user")
        if body.is_active is False:
            db.end_sessions(clock(), "deactivated", user_id=user_id)
        audit.info(
            "admin change admin=%s user=%s %s",
            who.user_id,
            user_id,
            body.model_dump(exclude_none=True),
        )
        return updated

    @admin.get("/documents", response_model=list[s.AdminDocumentOut])
    def admin_documents(
        who: Admin, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> list[dict[str, Any]]:
        audit.info("admin list admin=%s what=%s", who.user_id, "documents")
        return db.admin_list("document", limit, offset)

    @admin.get(
        "/documents/{document_id}",
        response_model=s.AdminDocumentOut,
        responses=error_responses(404),
    )
    def admin_document(document_id: IdPath, who: Admin) -> dict[str, Any]:
        return admin_item("document", document_id, who)

    @admin.get("/answers", response_model=list[s.AdminAnswerOut])
    def admin_answers(
        who: Admin, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> list[dict[str, Any]]:
        audit.info("admin list admin=%s what=%s", who.user_id, "answers")
        return db.admin_list("answer", limit, offset)

    @admin.get(
        "/answers/{answer_id}", response_model=s.AdminAnswerOut, responses=error_responses(404)
    )
    def admin_answer(answer_id: IdPath, who: Admin) -> dict[str, Any]:
        return admin_item("answer", answer_id, who)

    @admin.get("/jobs", response_model=list[s.AdminJobOut])
    def admin_jobs(
        who: Admin, limit: Limit = PAGE_SIZE_DEFAULT, offset: Offset = 0
    ) -> list[dict[str, Any]]:
        audit.info("admin list admin=%s what=%s", who.user_id, "jobs")
        return db.admin_list("job", limit, offset)

    @admin.get("/jobs/{job_id}", response_model=s.AdminJobOut, responses=error_responses(404))
    def admin_job(job_id: IdPath, who: Admin) -> dict[str, Any]:
        return admin_item("job", job_id, who)

    # ---- the evaluation dashboard: admin only, read only, nothing of any user's ----
    # These three routes read EvalBench's result files, never the database. They are under
    # /v1/admin because the files say how well the system does, which is the operator's to see.

    @admin.get("/eval/runs", response_model=d.RunsOut, responses=error_responses(409))
    def eval_runs(who: Admin) -> d.RunsOut:
        audit.info("admin list admin=%s what=%s", who.user_id, "eval runs")
        return d.list_runs(eval_folder)

    @admin.get("/eval/runs/{run_id}", response_model=d.RunOut, responses=error_responses(404, 409))
    def eval_run(run_id: RunId, who: Admin) -> d.RunOut:
        audit.info("admin read admin=%s eval_run=%s", who.user_id, run_id)
        return d.read_run(eval_folder, run_id)

    @admin.get(
        "/eval/compare", response_model=d.ComparisonOut, responses=error_responses(404, 409, 422)
    )
    def eval_compare(
        a: RunIdQuery,
        b: RunIdQuery,
        who: Admin,
        retriever_a: RetrieverQuery = None,
        retriever_b: RetrieverQuery = None,
    ) -> d.ComparisonOut:
        audit.info("admin read admin=%s eval_compare=%s,%s", who.user_id, a, b)
        return d.compare_runs(eval_folder, a, b, retriever_a, retriever_b)

    # Cost and latency, from the table the tracing writes (`usage.py`).

    @admin.get("/usage", response_model=u.UsageOut)
    def usage(
        who: Admin,
        days: Annotated[int, Query(ge=1, le=90, description="How many UTC days back")] = 7,
        recent: Annotated[int, Query(ge=0, le=200, description="How many latest rows")] = 50,
    ) -> u.UsageOut:
        audit.info("admin read admin=%s what=%s", who.user_id, "usage")
        return u.usage_report(db, prices, now=clock(), days=days, recent=recent)

    app.include_router(public)
    app.include_router(signed)
    app.include_router(admin)
    return app


def _expired_cookie(secure: bool) -> str:
    """A `Set-Cookie` value that makes the browser forget the refresh cookie."""
    return f"{REFRESH_COOKIE}=; Max-Age=0; Path={AUTH_PATH}; HttpOnly; SameSite=strict" + (
        "; Secure" if secure else ""
    )


def passages_of(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """The passages a stored answer's claims quote, with who quotes them.

    Built only from what the worker stored with the answer, so it shows the text the model
    was actually given, even if the document was ingested again or deleted since.
    """
    body = answer["body"]
    shown = {hit["chunk"]["chunk_id"]: hit["chunk"] for hit in body.get("retrieved", [])}
    owned = body.get("documents", {})
    passages: dict[str, dict[str, Any]] = {}
    for kept, claims in ((True, body.get("claims", [])), (False, body.get("dropped", []))):
        for claim in claims:
            for evidence in claim.get("evidence", []):
                chunk = shown.get(evidence["chunk_id"])
                mine = owned.get(evidence["document_id"], {})
                passage = passages.setdefault(
                    evidence["chunk_id"],
                    {
                        "chunk_id": evidence["chunk_id"],
                        "document_id": mine.get("document_id"),
                        "title": mine.get("title"),
                        "shown_to_model": chunk is not None,
                        "text": chunk["text"] if chunk else None,
                        "heading_path": chunk["heading_path"] if chunk else [],
                        "spans": chunk["spans"] if chunk else [],
                        "cited_by": [],
                        "quotes": [],
                    },
                )
                if claim["claim_id"] not in passage["cited_by"]:
                    passage["cited_by"].append(claim["claim_id"])
                passage["quotes"].append(
                    {
                        "claim_id": claim["claim_id"],
                        "claim_kept": kept,
                        "support": claim["support"],
                        "quote": evidence["quote"],
                        # No span: the quote was NOT found in the passage it names.
                        "found_in_source": bool(evidence.get("spans")),
                        "spans": evidence.get("spans", []),
                    }
                )
    return list(passages.values())
