"""Tracing and logs of the web service and the worker: where spans go, and what a log line holds.

The engine describes its work as spans (`prooflayer.tracing`). This file is the other half:

- `install(...)` sets the process up ONCE: which exporters receive the finished spans.
  Printed on the error stream as one JSON line each, always (unless switched off). Sent to an
  OpenTelemetry collector when an endpoint is set. Sent to Langfuse when its two keys are set.
  Written to the `usage_spans` table, which is what the cost and latency screen reads.
- `TraceMiddleware` opens one trace per HTTP request; `job_trace` opens one per job.
- `JsonLogFormatter` writes each log line as one JSON object that carries the trace id, so a
  line in the log and a span in the trace viewer can be matched by copying one value.

`serve` and `worker` call `install`. `create_app` does NOT: a test, or another runner, builds
many applications in one process, and the place spans go can be set only once per process
(that is OpenTelemetry's rule, not ours). Without `install`, the middleware still runs and
simply has no trace id to hand out.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from opentelemetry import baggage, context, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.trace import SpanKind, Status, StatusCode
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from prooflayer_cloud.settings import CloudSettings

log = logging.getLogger("prooflayer_cloud.telemetry")
access = logging.getLogger("prooflayer_cloud.access")

TRACER_NAME = "prooflayer_cloud"
TRACE_HEADER = "X-Trace-ID"

# Attributes this file writes. The first two are copied onto EVERY span of a job (see
# `OwnerOnEverySpan`), so a model call can be charged to a user without looking at its parent.
ATTR_OWNER = "prooflayer.owner_id"
ATTR_JOB = "prooflayer.job_id"
ATTR_USAGE_KIND = "prooflayer.usage_kind"  # "request" or "job": a row of the usage table
ATTR_REQUEST_ID = "prooflayer.request_id"
ATTR_JOB_KIND = "prooflayer.job.kind"
ATTR_JOB_ATTEMPT = "prooflayer.job.attempt"
ATTR_JOB_STATUS = "prooflayer.job.status"
_COPIED_FROM_BAGGAGE = (ATTR_OWNER, ATTR_JOB)

# Langfuse takes OpenTelemetry traces over HTTP at this path, signed in with its two keys as
# an HTTP Basic login. From Langfuse's documentation; NOT run against a Langfuse server here.
LANGFUSE_PATH = "/api/public/otel/v1/traces"
LANGFUSE_DEFAULT_HOST = "https://cloud.langfuse.com"


def hex_trace_id(span: trace.Span | ReadableSpan) -> str:
    """A span's trace id as 32 hex characters, the way every trace viewer shows it."""
    found = span.get_span_context()
    return format(found.trace_id, "032x") if found is not None and found.is_valid else ""


# --------------------------------------------------------------------------- logs


class JsonLogFormatter(logging.Formatter):
    """One log line = one JSON object on one line.

    Why JSON: a log collector can filter on `level` or `trace_id` without a pattern that
    breaks when a message changes. `trace_id` and `span_id` are ALWAYS present: filled in when
    the line was written inside a request or a job, empty text otherwise (a start-up line, the
    idle worker loop). A caller that knows the trace id but is no longer inside the span (the
    handler for an unexpected error) passes it with `extra={"trace_id": ...}`.
    """

    def format(self, record: logging.LogRecord) -> str:
        found = trace.get_current_span().get_span_context()
        inside = found.is_valid
        line: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": getattr(record, "trace_id", "")
            or (format(found.trace_id, "032x") if inside else ""),
            "span_id": format(found.span_id, "016x") if inside else "",
        }
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False)


def span_as_line(span: ReadableSpan) -> str:
    """A finished span as one JSON line, in the same stream and shape as the log lines."""
    start, end = span.start_time or 0, span.end_time or 0
    parent = span.parent
    line = {
        "ts": datetime.fromtimestamp(start / 1e9, UTC).isoformat(timespec="milliseconds"),
        "kind": "span",
        "service": str(span.resource.attributes.get("service.name", "")),
        "name": span.name,
        "trace_id": hex_trace_id(span),
        "span_id": format(span.get_span_context().span_id, "016x"),
        "parent_id": format(parent.span_id, "016x") if parent is not None else "",
        "seconds": round((end - start) / 1e9, 6),
        "status": "error" if span.status.status_code is StatusCode.ERROR else "ok",
        "attributes": dict(span.attributes or {}),
    }
    return json.dumps(line, ensure_ascii=False) + "\n"


def _started(one: Mapping[str, Any]) -> str:
    return one["ts"]


def _draw(children: Mapping[str, list], parent: str, depth: int, out: list[str]) -> None:
    """Add the spans under `parent` to `out`, oldest first, each followed by its own children."""
    for one in sorted(children.get(parent, []), key=_started):
        shown = "  ".join(f"{k}={v}" for k, v in sorted(one["attributes"].items()))
        flag = "" if one["status"] == "ok" else "  [ERROR]"
        out.append(
            f"{'  ' * depth}{one['name']}  {one['seconds'] * 1000:.1f} ms{flag}"
            + (f"  {shown}" if shown else "")
        )
        _draw(children, one["span_id"], depth + 1, out)


def trace_as_text(spans: list[Mapping[str, Any]]) -> str:
    """Draw spans (as `span_as_line` wrote them) as an indented tree, one trace after another.

    For a person reading a terminal or a report: the same facts a trace viewer shows, with no
    viewer installed.
    """
    out: list[str] = []
    by_trace: dict[str, list[Mapping[str, Any]]] = {}
    for one in spans:
        by_trace.setdefault(one["trace_id"], []).append(one)
    for trace_id, members in sorted(by_trace.items(), key=lambda kv: min(s["ts"] for s in kv[1])):
        ids = {s["span_id"] for s in members}
        children: dict[str, list[Mapping[str, Any]]] = {}
        for one in members:
            # A span whose parent was not captured is shown at the top, not lost.
            parent = one["parent_id"] if one["parent_id"] in ids else ""
            children.setdefault(parent, []).append(one)
        out.append(f"trace {trace_id}")
        _draw(children, "", 1, out)
    return "\n".join(out)


# ------------------------------------------------------------------- where spans go


class OwnerOnEverySpan(SpanProcessor):
    """Copies "whose work is this" from the surrounding context onto each new span.

    The worker says once, at the start of a job, who the owner is (`job_trace`). A span
    started three function calls deeper, inside the engine, knows nothing about owners. This
    processor sees every span as it starts and writes the owner and the job id on it. The
    carrier is OpenTelemetry's "baggage": values that travel with the context, made for this.
    """

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        for key in _COPIED_FROM_BAGGAGE:
            value = baggage.get_baggage(key, parent_context)
            if value:
                span.set_attribute(key, str(value))


def langfuse_exporter(environ: Mapping[str, str]) -> OTLPSpanExporter | None:
    """An exporter to Langfuse when BOTH of its keys are set; None otherwise.

    Nothing is sent anywhere, and no account is needed, unless the operator sets the keys.
    """
    public, secret = environ.get("LANGFUSE_PUBLIC_KEY", ""), environ.get("LANGFUSE_SECRET_KEY", "")
    if not public or not secret:
        return None
    host = (environ.get("LANGFUSE_HOST") or LANGFUSE_DEFAULT_HOST).rstrip("/")
    login = base64.b64encode(f"{public}:{secret}".encode()).decode()
    return OTLPSpanExporter(
        endpoint=host + LANGFUSE_PATH, headers={"Authorization": f"Basic {login}"}
    )


def otlp_endpoint(settings: CloudSettings, environ: Mapping[str, str]) -> str:
    """The collector's address for traces, or "" when none is configured.

    Our own setting wins; otherwise OpenTelemetry's standard variable is honoured, with the
    `/v1/traces` path added the way the standard says.
    """
    if settings.otlp_endpoint:
        return settings.otlp_endpoint
    standard = environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").rstrip("/")
    return f"{standard}/v1/traces" if standard else ""


def exporters_for(
    settings: CloudSettings, environ: Mapping[str, str] | None = None
) -> dict[str, SpanExporter]:
    """Which exporters the settings ask for, by name. Builds them; sends nothing."""
    environ = os.environ if environ is None else environ
    chosen: dict[str, SpanExporter] = {}
    if settings.trace_console:
        chosen["console"] = ConsoleSpanExporter(out=sys.stderr, formatter=span_as_line)
    endpoint = otlp_endpoint(settings, environ)
    if endpoint:
        chosen["otlp"] = OTLPSpanExporter(endpoint=endpoint)
    langfuse = langfuse_exporter(environ)
    if langfuse is not None:
        chosen["langfuse"] = langfuse
    return chosen


def build_provider(
    service_name: str,
    exporters: Mapping[str, SpanExporter],
    *,
    usage: SpanExporter | None = None,
    batch: bool = True,
) -> TracerProvider:
    """A tracer provider that feeds the given exporters. Does NOT make it the process default.

    `batch=True`: spans for the network and the database are collected and sent by a
    background thread every few seconds, so a slow collector cannot slow a request down. The
    console is always written at once (a person watching the terminal wants the line now).
    Tests pass `batch=False` to see everything immediately.
    """
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(OwnerOnEverySpan())
    for name, exporter in exporters.items():
        direct = name == "console" or not batch
        provider.add_span_processor(
            SimpleSpanProcessor(exporter) if direct else BatchSpanProcessor(exporter)
        )
    if usage is not None:
        provider.add_span_processor(
            BatchSpanProcessor(usage) if batch else SimpleSpanProcessor(usage)
        )
    return provider


def install(
    settings: CloudSettings, service_name: str, *, usage: SpanExporter | None = None
) -> TracerProvider:
    """Set tracing up for this process. Call once, before the first request or job.

    Returns the provider: call its `shutdown()` before the process ends, or the spans still
    waiting in the background thread are lost.
    """
    chosen = exporters_for(settings)
    provider = build_provider(service_name, chosen, usage=usage)
    trace.set_tracer_provider(provider)
    log.info(
        "tracing: spans go to %s%s",
        ", ".join(chosen) or "no exporter",
        " and the usage table" if usage is not None else "",
    )
    return provider


# ------------------------------------------------------------- one trace per request


class TraceMiddleware:
    """Opens a span around each HTTP request and tells the client its trace id.

    The trace id is put in three places: the `X-Trace-ID` response header, `scope["state"]`
    (where the error handlers read it for the error body) and, through the current span,
    every log line written while the request runs.

    A `traceparent` header sent by the caller is NOT followed: this is a public API, and a
    caller must not be able to hang its requests under a trace id of its choosing. Each
    request starts its own trace.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope["method"]
        tracer = trace.get_tracer(TRACER_NAME)
        started = time.perf_counter()
        status = 0
        # `context=Context()` = an empty context: the span has no parent, so it is the root of
        # a new trace whatever was going on in this task before.
        with tracer.start_as_current_span(
            f"HTTP {method}",
            context=Context(),
            kind=SpanKind.SERVER,
            attributes={
                "http.request.method": method,
                "url.path": scope["path"],
                ATTR_USAGE_KIND: "request",
            },
        ) as span:
            trace_id = hex_trace_id(span)
            state = scope.setdefault("state", {})
            state["trace_id"] = trace_id

            async def send_with_trace(message: Message) -> None:
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                    if trace_id:
                        MutableHeaders(scope=message)[TRACE_HEADER] = trace_id
                await send(message)

            try:
                await self.app(scope, receive, send_with_trace)
            except Exception:
                # An unexpected error: Starlette answers 500 from OUTSIDE every middleware,
                # so the status never passes `send_with_trace`. Written here instead.
                status = 500
                raise
            finally:
                # The route is known only after routing. Its TEMPLATE is used for the name
                # ("/v1/documents/{document_id}", not the id itself), so that all requests to
                # one route share a name and can be counted together.
                template = getattr(scope.get("route"), "path", "")
                if template:
                    span.update_name(f"{method} {template}")
                    span.set_attribute("http.route", template)
                span.set_attribute("http.response.status_code", status)
                span.set_attribute(ATTR_REQUEST_ID, str(state.get("request_id", "")))
                principal = state.get("principal")
                if principal is not None:
                    span.set_attribute(ATTR_OWNER, principal.user_id)
                if status >= 500:
                    span.set_status(Status(StatusCode.ERROR, f"HTTP {status}"))
                access.info(
                    "%s %s -> %s in %.1f ms",
                    method,
                    template or scope["path"],
                    status,
                    (time.perf_counter() - started) * 1000,
                )


def note_job(job_id: str | None) -> None:
    """Write on the current request's span which job the request queued.

    The job runs later, in the worker, in a trace of its own. This attribute is the bridge:
    search the traces for the same `prooflayer.job_id` to get from one to the other.
    """
    if job_id:
        trace.get_current_span().set_attribute(ATTR_JOB, job_id)


# ----------------------------------------------------------------- one trace per job


@contextmanager
def job_trace(job: Mapping[str, Any]) -> Iterator[trace.Span]:
    """Run one job inside a trace of its own, with its owner known to every span in it."""
    carried = baggage.set_baggage(ATTR_OWNER, job["owner_id"], Context())
    carried = baggage.set_baggage(ATTR_JOB, job["job_id"], carried)
    token = context.attach(carried)
    try:
        tracer = trace.get_tracer(TRACER_NAME)
        with tracer.start_as_current_span(
            f"job {job['kind']}",
            kind=SpanKind.CONSUMER,
            attributes={
                ATTR_USAGE_KIND: "job",
                ATTR_JOB_KIND: job["kind"],
                ATTR_JOB_ATTEMPT: job["attempts"],
            },
        ) as span:
            yield span
    finally:
        context.detach(token)


def end_job(span: trace.Span, status: str) -> None:
    """Write how the job ended on its span. `failed` marks the span as an error; `queued`
    (it will be tried again) and `cancelled` do not: nothing is broken yet."""
    span.set_attribute(ATTR_JOB_STATUS, status)
    if status == "failed":
        span.set_status(Status(StatusCode.ERROR, "the job failed"))
