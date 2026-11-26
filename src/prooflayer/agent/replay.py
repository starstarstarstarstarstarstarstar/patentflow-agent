"""Run a recorded agent run again, without a model and without a search index.

A trace keeps what the three outside parts returned: the planner's queries, the chunks each
search brought, and the generator's drafts. `replay` plays those back in the recorded order
through the SAME graph, while the checker and the decide rule run for real.

What that is good for:
- Inspecting a run from yesterday on a machine with no graphics card.
- Asking "what would this run have done with a stricter checker, or with one extra round
  less?" without paying for the model again.
- A regression test: with nothing changed, a replay must take the same path and give the same
  claims. If it does not, the checker or the decide rule changed.

What it cannot do: go where the recording did not go. If a changed setting sends the graph
into a round that was never recorded, `ReplayError` is raised. It does not make something up.
"""

from __future__ import annotations

from collections.abc import Sequence

from prooflayer.agent.graph import run_agent
from prooflayer.agent.state import AgentResult, AgentTrace
from prooflayer.generate.client import LLMError
from prooflayer.interfaces import Verifier
from prooflayer.models import Answer, Claim, RetrievalQuery, RetrievedChunk, SearchFilter, Usage


class ReplayError(RuntimeError):
    """The graph asked for something the recording does not hold."""


class _Tape:
    """Hands out recorded items one by one, and says clearly when it has run out."""

    def __init__(self, what: str, items: Sequence[object]) -> None:
        self.what = what
        self.items = list(items)
        self.position = 0

    def next(self) -> object:
        if self.position >= len(self.items):
            raise ReplayError(
                f"the recording holds {len(self.items)} {self.what} and the graph asked for "
                "one more: with these settings the run leaves the recorded path"
            )
        item = self.items[self.position]
        self.position += 1
        return item


class _RecordedRetriever:
    def __init__(self, trace: AgentTrace) -> None:
        self.name = trace.settings.retriever or "replay"
        self._tape = _Tape("searches", [b.hits for r in trace.rounds for b in r.batches])

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        hits = self._tape.next()
        assert isinstance(hits, list)
        return hits


class _RecordedGenerator:
    def __init__(self, trace: AgentTrace) -> None:
        self.name = trace.settings.generator or "replay"
        # A search that brought nothing has no draft: the model was not asked then, and it is
        # not asked in the replay either.
        drafts = [b.draft for r in trace.rounds for b in r.batches if b.draft is not None]
        self._tape = _Tape("drafts", drafts)

    def generate(self, question: str, context: Sequence[RetrievedChunk]) -> Answer:
        draft = self._tape.next()
        assert isinstance(draft, Answer)
        return draft


class _RecordedPlanner:
    def __init__(self, trace: AgentTrace) -> None:
        self.name = trace.settings.planner or "replay"
        self.last_usage = Usage()
        self._plan = trace.plan_reply
        self._rewrites = _Tape("rewrites", trace.rewrite_replies)

    def plan(self, question: str) -> list[str]:
        if self._plan is None:
            raise LLMError("the recorded plan call failed", kind="other")
        return list(self._plan)

    def rewrite(
        self, question: str, tried: Sequence[str], failed: Sequence[Claim], problem: str
    ) -> str:
        reply = self._rewrites.next()
        if reply is None:
            raise LLMError("the recorded rewrite failed or repeated a query", kind="other")
        assert isinstance(reply, str)
        return reply


def replay(
    trace: AgentTrace,
    *,
    verifier: Verifier,
    max_extra_rounds: int | None = None,
    keep_partial: bool | None = None,
) -> AgentResult:
    """Run the recorded run again. Settings left as None are the recorded ones.

    The result's usage counts only what the recorded drafts carried (the generator's calls);
    it is not a measurement of anything.
    """
    settings = trace.settings
    return run_agent(
        trace.question,
        retriever=_RecordedRetriever(trace),
        generator=_RecordedGenerator(trace),
        verifier=verifier,
        planner=_RecordedPlanner(trace) if settings.planner else None,
        top_k=settings.top_k,
        where=SearchFilter(collection=settings.collection),
        keep_partial=settings.keep_partial if keep_partial is None else keep_partial,
        max_extra_rounds=(
            settings.max_extra_rounds if max_extra_rounds is None else max_extra_rounds
        ),
    )


def same_outcome(a: AgentResult, b: AgentResult) -> list[str]:
    """How two runs differ in what matters: the path, and the claims with their verdicts.

    An empty list means the same. Times and token counts are left out on purpose.
    """

    def claims(answer: Answer) -> list[tuple[str, str]]:
        return [(c.statement, c.support.value) for c in answer.claims]

    differences = []
    if a.trace.path != b.trace.path:
        differences.append(f"path: {a.trace.path} against {b.trace.path}")
    if a.answer.abstain_reason != b.answer.abstain_reason:
        differences.append(
            f"abstained: {a.answer.abstain_reason} against {b.answer.abstain_reason}"
        )
    if claims(a.answer) != claims(b.answer):
        differences.append("the kept claims or their verdicts differ")
    if [c.statement for c in a.answer.dropped] != [c.statement for c in b.answer.dropped]:
        differences.append("the dropped claims differ")
    return differences
