"""EvalBench dataset schema, version 1.

Three kinds of file make up a dataset, and they are kept apart on purpose:

1. Content that never changes once frozen: the corpus, the support items, the question items
   and the judging pools. None of these carries a label, so a labelling page that reads them
   cannot leak one.
2. Label records: one line per human (or provisional AI) judgment, only ever appended. A
   correction is a new line that points at the line it replaces; nothing is overwritten.
3. A manifest that names the dataset version and the checksum of every file in it.

The gold label of an item is not stored anywhere. It is worked out from the label records by
`evalbench.labels.resolve`, which is the one place that decides what counts as expert-verified.

Field names are generic (`doc_id`, `passage_id`) so the same schema fits papers or filings.
Every model refuses unknown fields: a misspelt field name is an error, not a silent default.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = 1

# An identifier: no spaces, so it survives being used as a key, a filename part or a URL part.
Id = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^\S+$")]
Text = Annotated[str, Field(min_length=1)]


class _Record(BaseModel):
    """Base for everything stored in a dataset: unknown fields are errors, values are fixed."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------------------
# Corpus
# --------------------------------------------------------------------------------------


class CorpusPassage(_Record):
    passage_id: Id
    section: str = ""
    text: Text


class CorpusDocument(_Record):
    """One source document, already split into passages with stable ids."""

    schema_version: Literal[1] = SCHEMA_VERSION
    doc_id: Id
    title: str = ""
    passages: tuple[CorpusPassage, ...] = ()
    # Free-form facts about the document (classification codes, dates, source URL).
    meta: dict[str, str | list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _passage_ids_unique(self) -> CorpusDocument:
        ids = [p.passage_id for p in self.passages]
        if len(ids) != len(set(ids)):
            raise ValueError(f"document {self.doc_id} repeats a passage_id")
        return self


# --------------------------------------------------------------------------------------
# Support items: does this quote, in this passage, support this statement?
# --------------------------------------------------------------------------------------


class Origin(_Record):
    """Where an item came from. Reports break results down by `kind`."""

    # constructed   = written on purpose to probe a failure mode (not a real system output)
    # system_output = emitted by a real run of a system
    kind: Literal["constructed", "system_output"]
    source: Text  # e.g. "eval/verification_set.jsonl#E001" or "<run id>#<fact id>"
    produced_by: Text  # the model or author that wrote the statement
    note: str = ""


class SupportItem(_Record):
    """A statement, the quote offered as its evidence, and the passage the quote cites.

    The item is self-contained: it carries the passage text, so it can be judged and scored
    without the corpus it was drawn from.
    """

    schema_version: Literal[1] = SCHEMA_VERSION
    item_id: Id
    doc_id: Id
    passage_id: Id
    # Items that share a family_id always land on the same side of a development / held-out
    # split, so a judge is never tuned on one passage of a document and tested on another.
    # When no family is known this is the doc_id.
    family_id: Id
    statement: Text
    quote: Text
    # None means "nothing exists at the cited address" (a wrong passage id, a wrong document).
    passage_text: str | None
    origin: Origin


class SupportLabel(str, Enum):
    supported = "supported"  # the quote is in the passage and fully backs the statement
    partial = "partial"  # the quote is real but the statement says more, or less exactly
    unsupported = "unsupported"  # the quote is real but does not back the statement
    invalid_citation = "invalid_citation"  # the quote is not at the cited address


class ErrorReason(str, Enum):
    """Why an item is not `supported`. Recorded at labelling time, one per judgment."""

    wrong_number = "wrong_number"
    wrong_entity = "wrong_entity"
    negation = "negation"
    background_art = "background_art"
    over_generalised = "over_generalised"
    quote_not_in_passage = "quote_not_in_passage"
    other = "other"  # must come with a note


def reason_mismatch(label: SupportLabel, reason: ErrorReason | None) -> str | None:
    """Does this reason belong to this label? None = yes; otherwise one sentence saying why not.

    The labelling guide pairs them like this:
      * `invalid_citation` means "the quote is not at the cited address", and its one reason
        is `quote_not_in_passage`.
      * `quote_not_in_passage` therefore goes with `invalid_citation` and with nothing else:
        if the quote IS in the passage, the label is `partial` or `unsupported` and the
        reason says what is wrong with the statement.

    This is a function and not a rule of `SupportLabelRecord` on purpose. Label files are
    append-only, and a few records made before 2026-11-26 carry a pair that does not fit. A
    rule inside the record would make those files unreadable. So the rule is applied where
    a record is MADE (`labelling.make_record`) and where a file is CHECKED (`runner`), and
    old lines stay readable.
    """
    if reason is None:
        return None  # "supported" has no reason; an AI label may leave it out
    wrong_place = ErrorReason.quote_not_in_passage
    if label is SupportLabel.invalid_citation and reason is not wrong_place:
        return (
            f"the label 'invalid_citation' takes the reason '{wrong_place.value}' only, "
            f"not '{reason.value}'"
        )
    if reason is wrong_place and label is not SupportLabel.invalid_citation:
        return (
            f"the reason '{wrong_place.value}' belongs to the label 'invalid_citation' only, "
            f"not to '{label.value}'"
        )
    return None


# --------------------------------------------------------------------------------------
# Question items: did the system find the right documents and the facts that matter?
# --------------------------------------------------------------------------------------


class Evidence(_Record):
    """One place in the corpus that proves a required fact."""

    doc_id: Id
    passage_id: Id
    quote: Text


class RequiredFact(_Record):
    """A fact a good answer to the question must contain, with where it is proven."""

    fact_id: Id
    statement: Text
    evidence: tuple[Evidence, ...] = Field(min_length=1)
    # What the rule-based matcher looks for. A model judge would not need these.
    key_terms: tuple[str, ...] = ()
    key_values: tuple[str, ...] = ()  # numbers with their units, e.g. "700 °C"


class QuestionItem(_Record):
    schema_version: Literal[1] = SCHEMA_VERSION
    item_id: Id
    question: Text
    corpus_id: Id  # which frozen corpus this question is asked against
    required_facts: tuple[RequiredFact, ...] = ()
    notes: str = ""

    @model_validator(mode="after")
    def _fact_ids_unique(self) -> QuestionItem:
        ids = [f.fact_id for f in self.required_facts]
        if len(ids) != len(set(ids)):
            raise ValueError(f"question {self.item_id} repeats a fact_id")
        return self


class Nomination(_Record):
    retriever: Id
    rank: int = Field(ge=1)


class PoolEntry(_Record):
    """One document put in front of the expert for one question.

    `nominations` records which retrievers proposed it. The labelling page never shows it.
    """

    schema_version: Literal[1] = SCHEMA_VERSION
    question_id: Id
    doc_id: Id
    nominations: tuple[Nomination, ...] = Field(min_length=1)


# --------------------------------------------------------------------------------------
# Label records: append-only
# --------------------------------------------------------------------------------------


class LabelerKind(str, Enum):
    expert = "expert"
    ai = "ai"  # provisional only; never part of a headline score


class LabelPass(str, Enum):
    first = "first"
    retest = "retest"  # the same expert, blind, at least seven days after `first`
    adjudication = "adjudication"  # the expert's final call after first and retest disagreed


class _LabelRecord(_Record):
    schema_version: Literal[1] = SCHEMA_VERSION
    record_id: Id
    labeler_id: Id
    labeler_kind: LabelerKind
    label_pass: LabelPass
    guide_version: Id  # the version of the labelling guide in force for this judgment
    created_at: AwareDatetime  # must carry a time zone
    note: str = ""
    # A correction names the record it replaces. The replaced line stays in the file.
    supersedes: Id | None = None


class SupportLabelRecord(_LabelRecord):
    task: Literal["support"] = "support"
    item_id: Id
    label: SupportLabel
    reason: ErrorReason | None = None

    @model_validator(mode="after")
    def _reason_rules(self) -> SupportLabelRecord:
        if self.label is SupportLabel.supported and self.reason is not None:
            raise ValueError("a 'supported' label must not carry an error reason")
        if (
            self.labeler_kind is LabelerKind.expert
            and self.label is not SupportLabel.supported
            and self.reason is None
        ):
            raise ValueError(f"an expert '{self.label.value}' label needs an error reason")
        if self.reason is ErrorReason.other and not self.note.strip():
            raise ValueError("the reason 'other' needs a note saying what it was")
        return self


class RelevanceLabelRecord(_LabelRecord):
    """0 = not relevant, 1 = on topic but lacks what was asked, 2 = discloses what was asked."""

    task: Literal["relevance"] = "relevance"
    question_id: Id
    doc_id: Id
    grade: Literal[0, 1, 2]


# --------------------------------------------------------------------------------------
# Manifest
# --------------------------------------------------------------------------------------


class FileEntry(_Record):
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    records: int | None = Field(default=None, ge=0)  # line count for record files


class DatasetManifest(_Record):
    """Names a dataset release and pins every file in it by checksum."""

    schema_version: Literal[1] = SCHEMA_VERSION
    name: Id
    version: Annotated[str, Field(pattern=r"^\d+\.\d+\.\d+$")]
    guide_version: Id
    description: str = ""
    files: dict[str, FileEntry]  # path relative to the dataset folder -> checksum
