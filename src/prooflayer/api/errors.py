"""One shape for every error the API returns.

Whatever goes wrong (a missing document, a field that fails validation, a file that is too
large, a bug) the body is:

    {"error": {"code": "...", "message": "...", "details": [...], "request_id": "..."}}

`code` is a short fixed word a program can test for. `message` is for a person. `details` is a
list, empty unless there is something to list (for a validation error: one entry per field).
`request_id` is also in the `X-Request-ID` response header, so a log line can be found.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("prooflayer.api")


class ErrorDetail(BaseModel):
    field: str = Field("", description="Where the problem is, for example `body.query`")
    problem: str = Field(description="What is wrong there")


class ErrorInfo(BaseModel):
    code: str = Field(description="A fixed word for the kind of error", examples=["not_found"])
    message: str = Field(description="One sentence for a person")
    details: list[ErrorDetail] = Field(default_factory=list)
    request_id: str = Field("", description="The same value as the `X-Request-ID` header")
    # Left out of the body (not sent as an empty text) when the application runs without
    # tracing, so an application that never set tracing up answers exactly as before.
    trace_id: str | None = Field(
        None, description="The trace of this request, when the application traces requests"
    )


class ErrorBody(BaseModel):
    """The body of every response whose status is 400 or above."""

    error: ErrorInfo


class ApiError(Exception):
    """Raised anywhere in the API to end the request with a status and an error body."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: list[ErrorDetail] | None = None,
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.details = details or []


def not_found(what: str, identifier: str) -> ApiError:
    return ApiError(404, f"{what}_not_found", f"There is no {what} with the id {identifier!r}.")


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    details: list[ErrorDetail] | None = None,
) -> JSONResponse:
    body = ErrorBody(
        error=ErrorInfo(
            code=code,
            message=message,
            details=details or [],
            request_id=getattr(request.state, "request_id", ""),
            trace_id=getattr(request.state, "trace_id", "") or None,
        )
    )
    return JSONResponse(body.model_dump(mode="json", exclude_none=True), status_code=status)


# Starlette raises its own errors for an unknown path or a wrong method. They get the same
# body as everything else; this maps the status to a code word.
_STATUS_CODES = {404: "not_found", 405: "method_not_allowed"}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, error: ApiError) -> JSONResponse:
        return error_response(request, error.status, error.code, error.message, error.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, error: RequestValidationError) -> JSONResponse:
        # Pydantic reports each bad field as a location (a tuple such as ("body", "query")) and
        # a message. The input itself is NOT echoed back: it may be large, and it may be private.
        details = [
            ErrorDetail(field=".".join(str(part) for part in e.get("loc", ())), problem=e["msg"])
            for e in error.errors()
        ]
        return error_response(
            request, 422, "validation_error", "The request is not valid.", details
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, error: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(error.status_code, "http_error")
        return error_response(request, error.status_code, code, str(error.detail))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, error: Exception) -> JSONResponse:
        # A bug. The traceback goes to the log with the request id; the client gets no
        # internals (a file path or a line of SQL in an error body helps an attacker).
        log.exception("unhandled error, request %s", getattr(request.state, "request_id", ""))
        return error_response(
            request, 500, "internal_error", "The server failed while handling the request."
        )


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """For a route's `responses=`: says in the OpenAPI page which errors the route can return."""
    names = {
        400: "The request cannot be used as sent",
        403: "Switched off on this server",
        404: "Nothing has that id",
        413: "The file is larger than the limit",
        415: "The file is not a PDF, XML or UTF-8 text",
        422: "A field failed validation, or the document could not be parsed",
        503: "A model this request needs is not installed",
    }
    return {s: {"model": ErrorBody, "description": names.get(s, "Error")} for s in statuses}
