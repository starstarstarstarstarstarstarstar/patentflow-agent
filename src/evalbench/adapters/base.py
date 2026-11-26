"""The contract between the harness and a system under test.

The harness never calls a system directly. It calls an *adapter*: a small class that knows how
to ask one particular system three things, and answers in the plain shapes defined here.

    (a) retrieve         "which documents do you rank highest for this question?"
    (b) judge_support    "does this quote support this statement?"
    (c) run_question     "answer the whole question: your cited claims, and what it cost"

(c) is optional, because it usually needs a language model, and the reproducible tier of the
benchmark runs with no model at all.

Nothing in this file knows what a patent is: documents and passages are ids and text.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from evalbench.schema import CorpusDocument, QuestionItem, SupportItem, SupportLabel


class AdapterError(RuntimeError):
    """The adapter was asked for something it cannot do. The message says what and why."""


class RetrieverSkipped(AdapterError):
    """One retriever cannot answer one question right now. The message is the reason.

    This is not a crash: the harness catches it, leaves the retriever out for that question
    and writes the reason down. It must never be answered by quietly using another retriever.
    """


class _Shape(BaseModel):
    # Same two rules as the dataset schema: a misspelt field is an error, values do not change.
    model_config = ConfigDict(extra="forbid", frozen=True)


class RankedDocs(_Shape):
    """One retriever's answer to one question: document ids, best first."""

    question_id: str
    retriever: str
    doc_ids: tuple[str, ...]


class SupportVerdict(_Shape):
    """The system's own verdict on one support item, in the benchmark's four labels."""

    item_id: str
    label: SupportLabel
    detail: str = ""  # the system's reason, for a person reading an error list


class CitedClaim(_Shape):
    """One claim a system emitted while answering a question, with the citation it gave."""

    statement: str
    quote: str
    doc_id: str
    passage_id: str
    # The system's own verdict on its claim, if it has one. None = the system did not say.
    verdict: SupportLabel | None = None
    # True when the system would put this claim in its final report.
    reported: bool = True


class QuestionRun(_Shape):
    """Everything one full run of one question produced."""

    question_id: str
    claims: tuple[CitedClaim, ...]
    retrieved_doc_ids: tuple[str, ...]  # the documents the system read, in its own order
    latency_s: float = Field(ge=0)
    # Seconds spent in each stage of the system, under the system's own stage names. Empty =
    # the system does not time its stages. The stages need not add up to `latency_s`: time
    # between stages (saving, waiting before a retry) belongs to no stage.
    stage_latency_s: dict[str, float] = Field(default_factory=dict)
    # None means "not measured", which is not the same as zero tokens.
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    model: str = ""
    # Free-form facts needed to repeat the run (temperature, versions, a prompt hash).
    details: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class Adapter(ABC):
    """Base class for adapters. A subclass overrides what its system can do."""

    name: str = "unnamed"

    def describe(self) -> dict[str, str | int | float | bool | None]:
        """Facts that identify the system and its settings. Written into every result file."""
        return {"name": self.name}

    @abstractmethod
    def prepare(self, corpus: Sequence[CorpusDocument]) -> None:
        """Hand the adapter the frozen corpus. Called once, before any retrieval."""

    def use_dataset(self, folder: Path, *, may_write: bool) -> None:  # noqa: B027
        """Tell the adapter which dataset folder it is working on. Called before `prepare`.

        An adapter that keeps recorded side files in the dataset (for example the search terms
        a language model once planned for each question) reads them from here. `may_write` is
        True only while pools are being built; a scoring run never lets an adapter write into
        the dataset or call a model on its behalf. The default does nothing.
        """

    def files_written(self) -> tuple[str, ...]:
        """Dataset files (paths relative to the folder) this adapter wrote since `use_dataset`.

        The pool builder pins them in the manifest, so a recorded side file cannot change
        unnoticed afterwards.
        """
        return ()

    def retrievers(self) -> tuple[str, ...]:
        """Names of the retrievers this adapter can run right now."""
        return ()

    def retrievers_planned(self) -> tuple[str, ...]:
        """Every retriever the pooling plan names, whether or not it can run right now.

        A pool is "partial" when fewer than all of these contributed to it. The default is the
        runnable ones followed by the ones reported as unavailable.
        """
        can_run = self.retrievers()
        return can_run + tuple(n for n in self.retrievers_not_built() if n not in can_run)

    def retrievers_not_built(self) -> dict[str, str]:
        """Retrievers the plan names but this adapter cannot run at all right now, with the reason.

        (A retriever that can run for some questions and not for others is listed by
        `retrievers` and raises `RetrieverSkipped` where it cannot.)
        """
        return {}

    def retriever_config(self, retriever: str) -> dict[str, str | int | float | bool | None]:
        """The settings of one retriever, so a pool records exactly what nominated its documents."""
        return {}

    def retrieve(self, question: QuestionItem, retriever: str, k: int) -> RankedDocs:
        raise AdapterError(f"adapter '{self.name}' has no retriever '{retriever}'")

    def judge_support(self, item: SupportItem) -> SupportVerdict:
        raise AdapterError(f"adapter '{self.name}' has no support judge")

    def run_question(self, question: QuestionItem) -> QuestionRun:
        raise AdapterError(f"adapter '{self.name}' cannot run a full question")

    def model_facts(self) -> dict[str, str | int | float | bool | None]:
        """What a recorded run must write down about the model BEFORE it runs anything.

        Keys the recorded tier reads: `model` (its name), `temperature`, `is_result` (False for
        a mock or any stand-in whose output must never be shown as a result), `runs_locally`
        (True = no API is called, None = unknown), `verifier_version`, `prompt_hash`, `backend`.
        An empty answer means "this adapter has no model", and a recorded run is refused.
        """
        return {}

    def run_settings(self) -> dict[str, str | int | float | bool | None]:
        """Settings that change what a full run produces, for the manifest of a recorded run.

        For example how many documents the system reads for a question. Two runs with
        different values here are different experiments, so the manifest has to tell them
        apart. Never a key, an address or anything that names a person. Default: none.
        """
        return {}


def check_ranking(ranked: RankedDocs, known_doc_ids: set[str], k: int) -> list[str]:
    """Problems in one ranking. The harness refuses a ranking it cannot score honestly.

    A repeated document would be counted twice by Recall@K; a document outside the corpus
    cannot be judged by anybody; more than k documents means the adapter ignored the limit.
    """
    problems: list[str] = []
    where = f"{ranked.retriever} on {ranked.question_id}"
    if len(ranked.doc_ids) != len(set(ranked.doc_ids)):
        problems.append(f"{where}: the ranking repeats a document")
    if len(ranked.doc_ids) > k:
        problems.append(f"{where}: returned {len(ranked.doc_ids)} documents, asked for {k}")
    unknown = [d for d in ranked.doc_ids if d not in known_doc_ids]
    if unknown:
        problems.append(f"{where}: not in the corpus: {', '.join(unknown[:5])}")
    return problems
