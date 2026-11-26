"""Two small wrappers around the whole application: security headers and a body size limit.

Both are plain ASGI middleware, like the engine's request-id one: a callable that sees each
request before the routes do and each response on its way out.
"""

from __future__ import annotations

import json

from fastapi import HTTPException
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# This API returns JSON, never a page. So the browser is told: load nothing, run nothing,
# and never show this inside a frame of another site.
STRICT_CSP = "default-src 'none'; frame-ancestors 'none'"
DOCS_PATHS = ("/docs", "/redoc")


def security_headers(*, https: bool) -> dict[str, str]:
    headers = {
        # Do not guess a content type other than the one sent (stops a JSON answer from
        # being run as a script by an old browser).
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": STRICT_CSP,
        # Answers hold tokens and private documents: no browser or proxy may keep a copy.
        "Cache-Control": "no-store",
        "Cross-Origin-Resource-Policy": "same-site",
    }
    if https:
        # "For the next year, talk to this host over HTTPS only." Browsers ignore it on
        # plain http, and it is not sent when the service is set up for plain http.
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, https: bool, docs_enabled: bool) -> None:
        self.app = app
        self.headers = security_headers(https=https)
        self.docs_enabled = docs_enabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # The interactive docs page needs a script from another site; when it is switched
        # on, those two paths alone go without the content policy.
        relaxed = self.docs_enabled and scope["path"].startswith(DOCS_PATHS)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                for name, value in self.headers.items():
                    if not (relaxed and name == "Content-Security-Policy"):
                        out[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodyLimitMiddleware:
    """Refuses a request body larger than `limit` bytes with 413.

    Two checks, because the first can be wrong: `Content-Length` is what the sender SAYS the
    size is, and it can be left out. So the bytes are also counted as they arrive.
    """

    def __init__(
        self, app: ASGIApp, *, limit: int, overrides: dict[tuple[str, str], int] | None = None
    ) -> None:
        self.app = app
        self.default_limit = limit
        # (method, path) -> its own limit. The upload route is the one entry: a file is
        # allowed to be larger than a JSON request, and ONLY there.
        self.overrides = overrides or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.overrides.get((scope["method"], scope["path"]), self.default_limit)
        message = f"The request body is larger than {limit} bytes."
        declared = dict(scope["headers"]).get(b"content-length", b"").decode("latin-1")
        if declared.isdigit() and int(declared) > limit:
            request_id = scope.get("state", {}).get("request_id", "")
            body = json.dumps(
                {
                    "error": {
                        "code": "body_too_large",
                        "message": message,
                        "details": [],
                        "request_id": request_id,
                    }
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        seen = 0

        async def counting_receive() -> Message:
            nonlocal seen
            got = await receive()
            if got["type"] == "http.request":
                seen += len(got.get("body", b""))
                if seen > limit:
                    # Raised while the route is reading the body, so the usual error
                    # handler turns it into the usual error body.
                    raise HTTPException(413, message)
            return got

        await self.app(scope, counting_receive, send)
