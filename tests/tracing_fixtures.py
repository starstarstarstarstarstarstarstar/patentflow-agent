"""Tracing for the tests: every finished span is kept in memory, where a test can read it.

OpenTelemetry lets a process choose ONCE where spans go. So the choice is made here, for the
whole test run, before the first test: a provider built by the service's own `build_provider`
with an in-memory exporter. Every test therefore runs with tracing ON, as the service does
when it is started with `serve`; a test that wants to look asks for the `spans` fixture.
"""

from __future__ import annotations

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


class Spans:
    """The spans finished since the test began (or since `clear()`)."""

    def __init__(self, provider: TracerProvider, memory: InMemorySpanExporter) -> None:
        self.provider, self.memory = provider, memory

    def clear(self) -> None:
        self.memory.clear()

    def all(self) -> list[ReadableSpan]:
        return list(self.memory.get_finished_spans())

    def named(self, name: str) -> list[ReadableSpan]:
        return [s for s in self.all() if s.name == name]

    def one(self, name: str) -> ReadableSpan:
        found = self.named(name)
        assert len(found) == 1, f"{len(found)} spans named {name!r}: {[s.name for s in self.all()]}"
        return found[0]

    def in_trace_of(self, span: ReadableSpan) -> list[ReadableSpan]:
        return [s for s in self.all() if s.context.trace_id == span.context.trace_id]

    def parent_of(self, span: ReadableSpan) -> ReadableSpan | None:
        if span.parent is None:
            return None
        return next((s for s in self.all() if s.context.span_id == span.parent.span_id), None)


@pytest.fixture(scope="session", autouse=True)
def tracing_for_the_whole_run() -> Spans:
    from prooflayer_cloud.telemetry import build_provider

    memory = InMemorySpanExporter()
    # batch=False: a span is in `memory` the moment it ends, with no background thread.
    provider = build_provider("prooflayer-tests", {"memory": memory}, batch=False)
    trace.set_tracer_provider(provider)
    return Spans(provider, memory)


@pytest.fixture
def spans(tracing_for_the_whole_run: Spans) -> Spans:
    tracing_for_the_whole_run.clear()
    return tracing_for_the_whole_run
