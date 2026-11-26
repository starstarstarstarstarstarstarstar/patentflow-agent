"""The two small model calls the agent adds: write search queries, and rewrite one that failed.

Neither call produces anything that reaches the answer. A query only decides WHICH passages are
read. Every claim still has to carry a quote, and every quote is still looked up by the
verifier. So a bad plan can waste a round; it cannot put an unchecked sentence in the answer.

The output models are tiny and carry no `maxLength` or `pattern`: either one silently switches
structured output off in the local model (see `prooflayer.generate.client.grammar_safe_schema`).
The list keeps its `maxItems`, which is what stops it from running on.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from prooflayer.generate.client import ModelClient
from prooflayer.models import Claim, Usage

PLAN_PROMPT_VERSION = "plan/1"
MAX_PLAN_QUERIES = 2
MAX_FAILED_SHOWN = 4

PLAN_SYSTEM = f"""\
You prepare a search over a collection of patent documents. You do not answer the question.

Split the question into the separate things that have to be looked up, and write one search
query for each: at most {MAX_PLAN_QUERIES} queries. A query is a short phrase of the words a
document that holds the answer would use (materials, process steps, properties, units). It is
not a sentence and not a question. Do not repeat the whole question as a query. If the question
asks for one thing only, return one query.
"""

REWRITE_SYSTEM = """\
You repair a search over a collection of patent documents. You do not answer the question.

A search was run and passages were read, but the statements drafted from them did not hold up
against the text, or no statement could be drafted. You are shown the question, the queries
already tried, and what went wrong. Write ONE new search query that could find passages which
state the missing facts in so many words. Use different words from the queries already tried:
synonyms, the name of the measured property, the unit, the process step. A short phrase, not a
sentence.
"""


class PlanDraft(BaseModel):
    # max_length on a LIST becomes `maxItems` in the schema, which the grammar understands.
    queries: list[str] = Field(max_length=MAX_PLAN_QUERIES)


class RewriteDraft(BaseModel):
    query: str = Field(description="One new search query, a short phrase.")


@runtime_checkable
class Planner(Protocol):
    """What the agent needs from a planner. `QueryPlanner` fits; so does a test's stand-in.

    Both methods may raise `LLMError`. The agent then falls back (see `graph.py`) and says so
    in the trace; a planner that fails never fails the whole run.
    `last_usage` is what the most recent call cost.
    """

    name: str
    last_usage: Usage

    def plan(self, question: str) -> list[str]: ...

    def rewrite(
        self, question: str, tried: Sequence[str], failed: Sequence[Claim], problem: str
    ) -> str: ...


def clean_queries(queries: Sequence[str], *, not_these: Sequence[str] = ()) -> list[str]:
    """Strip, drop the empty ones and the repeats. Repeats are compared without case."""
    used = {" ".join(q.lower().split()) for q in not_these}
    out: list[str] = []
    for query in queries:
        text = " ".join(query.split())
        key = text.lower()
        if text and key not in used:
            used.add(key)
            out.append(text)
    return out


class QueryPlanner:
    """Writes the search queries with the same model client the generator uses."""

    def __init__(self, client: ModelClient, *, max_tokens: int = 300) -> None:
        self.client = client
        self.max_tokens = max_tokens
        self.name = f"query-planner/{PLAN_PROMPT_VERSION}:{client.model}"
        self.last_usage = Usage(model=client.model)

    def _totals(self) -> tuple[int, int, int]:
        c = self.client
        return (
            int(getattr(c, "calls", 0)),
            int(getattr(c, "prompt_tokens", 0)),
            int(getattr(c, "completion_tokens", 0)),
        )

    def _call(self, system: str, user: str, answer_model: type[BaseModel]) -> BaseModel:
        # The client keeps running totals. What THIS call cost is the difference, and it is
        # written down even when the call fails (`finally`), because a failed call took time.
        before, started = self._totals(), time.monotonic()
        try:
            return self.client.complete(system, user, answer_model, self.max_tokens)
        finally:
            calls, prompt, completion = self._totals()
            self.last_usage = Usage(
                model=self.client.model,
                model_calls=max(0, calls - before[0]),
                prompt_tokens=max(0, prompt - before[1]),
                completion_tokens=max(0, completion - before[2]),
                latency_s=max(0.0, time.monotonic() - started),
            )

    def plan(self, question: str) -> list[str]:
        draft = self._call(PLAN_SYSTEM, f"Question: {question}", PlanDraft)
        assert isinstance(draft, PlanDraft)
        return clean_queries(draft.queries)[:MAX_PLAN_QUERIES]

    def rewrite(
        self, question: str, tried: Sequence[str], failed: Sequence[Claim], problem: str
    ) -> str:
        parts = [f"Question: {question}", "", "Queries already tried:"]
        parts += [f"- {q}" for q in tried]
        parts += ["", f"What went wrong: {problem}"]
        if failed:
            parts += ["", "Statements that did not hold up:"]
            parts += [f"- {c.statement}" for c in failed[:MAX_FAILED_SHOWN]]
        draft = self._call(REWRITE_SYSTEM, "\n".join(parts), RewriteDraft)
        assert isinstance(draft, RewriteDraft)
        return " ".join(draft.query.split())
