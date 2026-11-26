"""What the agent carries from node to node, and the record it leaves behind.

Two different things live here, and it helps to keep them apart:

- `AgentState` is the WORKING MEMORY of one run. LangGraph hands it to each node and merges
  what the node returns back into it. It is a `TypedDict`: a plain dict whose keys and value
  types are written down, so a typo in a key is caught by reading and by a type checker.
- `AgentTrace` is the RECORD of a finished run. It is a Pydantic model, so it can be written
  to JSON, read back, and run again without a model (`prooflayer.agent.replay`).

Why a record at all: an agent that loops is hard to trust when all you see is the answer.
The trace says which node ran, in which round, what it decided and why, and it keeps what
the model and the retriever returned, so "why did it retry here?" has an answer on disk.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from pydantic import Field

from prooflayer.models import Answer, Claim, Model, RetrievedChunk

TRACE_VERSION = 1


class Transition(Model):
    """One step of a run: a node ran, and the graph went on to `next`."""

    step: int = Field(ge=0, description="0, 1, 2, ... in the order the nodes ran")
    node: str
    round: int = Field(ge=0, description="0 = the first pass, 1 and 2 = the extra rounds")
    next: str = Field(description="the node the graph went to after this one, or 'end'")
    summary: str = Field(description="one line a person can read")
    elapsed_s: float = Field(ge=0.0)
    data: dict[str, Any] = Field(
        default_factory=dict, description="the small facts behind the summary, as plain JSON"
    )


class Batch(Model):
    """One search query of a round, the chunks it brought, and what the model drafted from them.

    `draft` is the generator's reply BEFORE checking: every claim in it is `unverified`.
    """

    query: str
    hits: list[RetrievedChunk] = Field(default_factory=list)
    draft: Answer | None = None


class RoundRecord(Model):
    round: int = Field(ge=0)
    batches: list[Batch] = Field(default_factory=list)


class AgentSettings(Model):
    """The settings a run was made with. A replay uses the same ones unless told otherwise."""

    top_k: int = Field(ge=1)
    max_extra_rounds: int = Field(ge=0)
    keep_partial: bool = True
    collection: str | None = None
    retriever: str = ""
    generator: str = ""
    verifier: str = ""
    planner: str = ""


class AgentTrace(Model):
    """Everything needed to inspect a run, and to run it again without a model."""

    trace_version: int = TRACE_VERSION
    question: str
    settings: AgentSettings
    # What the planner returned. None means the call failed (or there was no planner) and the
    # agent fell back to the question alone.
    plan_reply: list[str] | None = None
    # One entry per extra round: the rewritten query, or None when the rewrite failed or
    # repeated an earlier query and the agent fell back to reading further down the list.
    rewrite_replies: list[str | None] = Field(default_factory=list)
    rounds: list[RoundRecord] = Field(default_factory=list)
    transitions: list[Transition] = Field(default_factory=list)
    answer_id: str = ""

    @property
    def path(self) -> list[str]:
        """The nodes in the order they ran, for example plan, retrieve, extract, verify, ..."""
        return [t.node for t in self.transitions]

    def render(self) -> str:
        """The run as text: one line per step."""
        lines = [f"QUESTION  {self.question}"]
        for t in self.transitions:
            lines.append(
                f"  {t.step:>2}  round {t.round}  {t.node:<9} -> {t.next:<9} "
                f"{t.elapsed_s:6.2f} s  {t.summary}"
            )
        return "\n".join(lines)


class AgentResult(Model):
    answer: Answer
    trace: AgentTrace


class AgentState(TypedDict, total=False):
    """The working memory of one run. `total=False`: a node returns only the keys it changes.

    The two `Annotated[..., operator.add]` keys are different from the rest. For a plain key,
    what a node returns REPLACES the old value. For these two, LangGraph ADDS the returned list
    to the one already there, so a node appends a record by returning a list with one item.
    """

    question: str
    round: int
    plan_reply: list[str] | None
    queries: list[str]  # the queries of the round that is running
    tried: list[str]  # every query used so far, in order
    batches: list[Batch]  # this round's queries with their chunks (and, after extract, drafts)
    seen: dict[str, RetrievedChunk]  # every chunk read so far, by chunk id, in reading order
    round_kept: list[Claim]
    round_dropped: list[Claim]
    kept: list[Claim]  # claims that passed checking, over all rounds
    dropped: list[Claim]  # claims that failed, over all rounds
    said_no: list[str]  # the model's reasons when it said the passages do not answer
    model_errors: list[str]
    warnings: list[str]
    decision: str  # "draft", "rewrite" or "abstain"
    decision_reason: str
    rewrite_replies: list[str | None]
    model_calls: int
    prompt_tokens: int
    completion_tokens: int
    model_s: float
    answer: Answer
    rounds: Annotated[list[RoundRecord], operator.add]
    transitions: Annotated[list[Transition], operator.add]
