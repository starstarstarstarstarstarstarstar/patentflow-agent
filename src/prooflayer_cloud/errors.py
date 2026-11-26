"""Errors of the web service: the engine's one error body, plus response headers.

The body is the engine's (`prooflayer.api.errors`):

    {"error": {"code": "...", "message": "...", "details": [...], "request_id": "..."}}

Two answers need a header as well: 401 says how to sign in (`WWW-Authenticate`) and 429
says when to come back (`Retry-After`). `CloudError` carries them.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from prooflayer.api.errors import ApiError, ErrorBody, ErrorDetail, error_response
from prooflayer.api.errors import install_error_handlers as install_engine_handlers

log = logging.getLogger("prooflayer_cloud")

_STATUS_CODES = {
    401: "not_signed_in",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    413: "body_too_large",
}


class CloudError(ApiError):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: list[ErrorDetail] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status, code, message, details)
        self.headers = headers or {}


def not_signed_in() -> CloudError:
    # ONE answer for "no token", "token ran out", "signed out" and "account switched off":
    # the caller learns that it must sign in, and nothing about why.
    return CloudError(
        401,
        "not_signed_in",
        "Sign in to use this route.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def not_found(what: str) -> CloudError:
    # The same answer whether the id does not exist or belongs to somebody else. A 403 for
    # "exists, not yours" would confirm to a stranger that the id is real.
    return CloudError(404, f"{what}_not_found", f"There is no {what} with that id.")


def install_error_handlers(app: FastAPI, extra_headers: dict[str, str]) -> None:
    """The engine's handlers, with headers added. `extra_headers` go on a 500 answer."""
    install_engine_handlers(app)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, error: ApiError) -> JSONResponse:
        response = error_response(request, error.status, error.code, error.message, error.details)
        response.headers.update(getattr(error, "headers", {}))
        return response

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, error: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(error.status_code, "http_error")
        response = error_response(request, error.status_code, code, str(error.detail))
        response.headers.update(error.headers or {})
        return response

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, error: Exception) -> JSONResponse:
        # A bug. The traceback goes to the log with the request id; the client gets no
        # internals. This answer is sent from OUTSIDE the middleware (that is how Starlette
        # treats an unhandled error), so the headers the middleware would add are put on here.
        request_id = getattr(request.state, "request_id", "")
        # This handler runs after the request's span has ended, so the log line would have no
        # trace id of its own: it is handed over by name.
        trace_id = getattr(request.state, "trace_id", "")
        log.exception("unhandled error, request %s", request_id, extra={"trace_id": trace_id})
        response = error_response(
            request, 500, "internal_error", "The server failed while handling the request."
        )
        response.headers.update({**extra_headers, "X-Request-ID": request_id})
        if trace_id:
            response.headers["X-Trace-ID"] = trace_id
        return response


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """For a route's `responses=`: says in the OpenAPI page which errors the route can return."""
    names = {
        401: "Not signed in, or the token ran out",
        403: "Signed in, but not allowed",
        404: "Nothing of yours has that id",
        409: "The request conflicts with what is stored",
        413: "The body is larger than the limit",
        422: "A field failed validation",
        429: "Too many requests; see the Retry-After header",
        503: "The database cannot be reached",
    }
    return {s: {"model": ErrorBody, "description": names.get(s, "Error")} for s in statuses}
