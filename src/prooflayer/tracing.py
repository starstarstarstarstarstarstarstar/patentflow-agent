"""Spans: a timed, named record of one piece of work, for whoever runs the engine.

A TRACE is the story of one request or one job. It is made of SPANS: "retrieve took 40 ms and
found 8 chunks", "the model call took 3.1 s, 2,300 tokens in, 180 out, 1 retry". Spans nest:
the model call sits inside the answer, the answer inside the job.

The engine only DESCRIBES its work, through the OpenTelemetry API package. That package alone
does nothing: with no SDK set up by the application, `span(...)` costs a few function calls and
records nothing. The application decides where spans go (`prooflayer_cloud.telemetry` prints
them, sends them to a collector and writes the cost table). So a script that imports the engine
needs no tracing setup and gets no output it did not ask for.

Span names and attribute names used by the engine are constants here, so a test, a dashboard
query and the code cannot drift apart by a typing mistake.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

TRACER_NAME = "prooflayer"

# ---- span names ----
SPAN_ANSWER = "prooflayer.answer"
SPAN_RETRIEVE = "prooflayer.retrieve"
SPAN_RERANK = "prooflayer.rerank"
SPAN_LLM_CALL = "prooflayer.llm.call"
SPAN_VERIFY = "prooflayer.verify"

# ---- attributes of a model call ----
# The four `gen_ai.*` names are OpenTelemetry's own names for a model call (its "GenAI semantic
# conventions"), so tools that know them (Langfuse among them) show tokens without set-up.
ATTR_MODEL = "gen_ai.request.model"
ATTR_OPERATION = "gen_ai.operation.name"
ATTR_TOKENS_IN = "gen_ai.usage.input_tokens"
ATTR_TOKENS_OUT = "gen_ai.usage.output_tokens"
ATTR_SERVER = "server.address"
# Extra requests made because one failed (0 = the first request was answered).
ATTR_RETRIES = "prooflayer.llm.retries"
# Seconds spent INSIDE the HTTP requests to the model server, all tries added up. The span's
# own length is longer when there were retries: it also holds the waits between tries.
ATTR_REQUEST_SECONDS = "prooflayer.llm.request_seconds"
# "ok", or why the call failed: transport, timeout, output, context, other.
ATTR_OUTCOME = "prooflayer.llm.outcome"

# ---- attributes of the other spans ----
ATTR_RETRIEVER = "prooflayer.retriever"
ATTR_TOP_K = "prooflayer.top_k"
ATTR_RESULTS = "prooflayer.results"
ATTR_CLAIMS = "prooflayer.claims"


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[Span]:
    """Run the `with` block inside a span called `name`.

    An exception that leaves the block is written on the span (its type and message) and the
    span is marked as failed; the exception itself goes on to the caller unchanged.
    The tracer is looked up at each call, not once at import: the application may set tracing
    up after this module was imported.
    """
    tracer = trace.get_tracer(TRACER_NAME)
    with tracer.start_as_current_span(name, attributes=_clean(attributes)) as current:
        yield current


def mark_failed(current: Span, reason: str) -> None:
    """Mark a span as failed when no exception leaves it (the engine often returns an
    abstention where another program would raise)."""
    current.set_status(Status(StatusCode.ERROR, reason))


def current_trace_id() -> str:
    """The id of the trace this code runs in, as 32 hex characters; "" outside any trace."""
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else ""


def _clean(attributes: dict[str, Any]) -> dict[str, Any]:
    # A span attribute may be text, a number or a truth value. `None` is not allowed, so a
    # value that is not known is left out instead of being written as the text "None".
    return {key: value for key, value in attributes.items() if value is not None}
