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
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, FastAPI, Path, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

import prooflayer_cloud
from prooflayer.api.app import RequestIdMiddleware
from prooflayer_cloud import schemas as s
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

# Who did what, for a person reading the log later. Never a password, never a token.
audit = logging.getLogger("prooflayer_cloud.audit")

REFRESH_COOKIE = "pl_refresh"
# The browser sends the refresh cookie to these paths only, so it does not travel with
# every ordinary request.
AUTH_PATH = "/v1/auth"

DESCRIPTION = """ProofLayer Cloud: accounts, ownership and jobs around the ProofLayer engine.

Sign in at `POST /v1/auth/sign-in`, then send `Authorization: Bearer <access token>`.
Every error has one body: `{"error": {"code", "message", "details", "request_id"}}`.
"""

IdPath = Annotated[str, Path(pattern=s.ID_PATTERN, description="32 hexadecimal characters")]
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
        db.close()

    app = FastAPI(
        title="ProofLayer Cloud API",
        version=prooflayer_cloud.__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
    )
    app.state.db = db
    app.state.settings = settings

    # The LAST one added is the OUTERMOST: a request passes request id, then security
    # headers, then CORS, then the body limit, then the routes.
    app.add_middleware(BodyLimitMiddleware, limit=settings.max_body_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.cors_origin],  # one named origin, never "*"
        allow_credentials=True,  # the refresh cookie
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )
    app.add_middleware(
        SecurityHeadersMiddleware, https=settings.cookie_secure, docs_enabled=settings.docs_enabled
    )
    app.add_middleware(RequestIdMiddleware)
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
        if not db.delete_document(me.user_id, document_id):
            raise not_found("document")
        audit.info("document deleted user=%s document=%s", me.user_id, document_id)

    @signed.post(
        "/ask",
        tags=["answers"],
        status_code=202,
        response_model=s.AskAccepted,
        responses=error_responses(404, 429),
        summary="Ask a question of my documents (recorded as a queued job)",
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
        )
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

    app.include_router(public)
    app.include_router(signed)
    app.include_router(admin)
    return app


def _expired_cookie(secure: bool) -> str:
    """A `Set-Cookie` value that makes the browser forget the refresh cookie."""
    return f"{REFRESH_COOKIE}=; Max-Age=0; Path={AUTH_PATH}; HttpOnly; SameSite=strict" + (
        "; Secure" if secure else ""
    )
