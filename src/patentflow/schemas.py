"""Pydantic data contracts shared by providers, pipeline stages, storage, API and UI.

Every object that crosses a stage boundary is one of these models, so a stage can be
tested on its own by constructing its input directly.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def content_fact_id(publication_number: str, passage_id: str, statement: str) -> str:
    """A fact ID that depends only on what the fact says and where it cites.

    Built from the same three things the extract stage uses to drop duplicates
    (document, passage, lowercased statement), so two facts of one
    run never share an ID. The same fact gets the same ID on every run, which makes
    the summarize prompts, which list facts by ID, repeatable and cacheable.
    """
    raw = "\x1f".join((publication_number, passage_id, statement.lower())).encode("utf-8")
    return f"F_{hashlib.sha256(raw).hexdigest()[:12]}"


# --------------------------------------------------------------------------- documents

SECTIONS = {
    "title",
    "abstract",
    "claims",
    "description",
    "meta_description",
    # prosecution history (file wrapper) text
    "office_action",
    "applicant_remarks",
}


class Passage(BaseModel):
    """A citable span of source text. Facts must quote from exactly one passage."""

    passage_id: str
    publication_number: str
    section: str
    text: str
    partial: bool = Field(
        False, description="True when the text is an excerpt, not the whole section"
    )

    @field_validator("section")
    @classmethod
    def _section_known(cls, v: str) -> str:
        if v not in SECTIONS:
            raise ValueError(f"unknown section {v!r}")
        return v


class PatentDocument(BaseModel):
    publication_number: str
    title: str
    publication_date: date | None = None
    priority_date: date | None = None
    filing_date: date | None = None
    assignees: list[str] = Field(default_factory=list)
    inventors: list[str] = Field(default_factory=list)
    cpc: list[str] = Field(default_factory=list)
    source_url: str | None = None
    provider: str
    retrieved_at: datetime = Field(default_factory=utcnow)
    is_fixture: bool = False
    machine_translation: bool = False
    notes: str | None = None
    passages: list[Passage] = Field(default_factory=list)
    relevance: float | None = Field(
        None, description="Normalized 0..1 retrieval score for this run"
    )

    @property
    def year(self) -> int | None:
        d = self.publication_date or self.filing_date or self.priority_date
        return d.year if d else None

    def passage(self, passage_id: str) -> Passage | None:
        return next((p for p in self.passages if p.passage_id == passage_id), None)


class SearchQuery(BaseModel):
    any_terms: list[str] = Field(
        default_factory=list, description="Match documents with any of these"
    )
    all_terms: list[str] = Field(
        default_factory=list, description="Documents must contain all of these"
    )
    date_from: date | None = None
    date_to: date | None = None
    assignee: str | None = None
    limit: int = Field(25, ge=1, le=200)

    @model_validator(mode="after")
    def _has_terms(self) -> SearchQuery:
        if not self.any_terms and not self.all_terms:
            raise ValueError("a search needs at least one term")
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from is after date_to")
        return self


class SearchResult(BaseModel):
    provider: str
    query: SearchQuery
    documents: list[PatentDocument]
    total_hits: int | None = None
    is_offline_fixture: bool = False
    warnings: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- research


class ResearchRequest(BaseModel):
    question: str = Field(..., min_length=10, max_length=2000)
    date_from: date | None = None
    date_to: date | None = None
    max_documents: int = Field(15, ge=1, le=100)
    provider: str | None = None
    llm_backend: str | None = None
    llm_model: str | None = None

    @field_validator("question")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 10:
            raise ValueError("question is too short")
        return v


class ResearchPlan(BaseModel):
    objective: str
    concepts: list[str] = Field(default_factory=list)
    search_terms: list[str] = Field(..., min_length=1)
    required_terms: list[str] = Field(default_factory=list)
    synonyms: dict[str, list[str]] = Field(default_factory=dict)
    extraction_targets: list[str] = Field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None
    rationale: str = ""

    @field_validator("search_terms", "required_terms", "concepts")
    @classmethod
    def _clean_terms(cls, v: list[str]) -> list[str]:
        seen: list[str] = []
        for t in v:
            t = " ".join(str(t).split()).strip()
            if t and t.lower() not in {s.lower() for s in seen} and len(t) <= 80:
                seen.append(t)
        return seen[:30]


class FactCategory(str, Enum):
    material = "material"
    composition = "composition"
    process = "process"
    condition = "condition"
    performance = "performance"
    structure = "structure"
    other = "other"
    # prosecution history
    rejection = "rejection"
    prior_art = "prior_art"
    argument = "argument"
    amendment = "amendment"
    allowance = "allowance"
    procedural = "procedural"


class ExtractedFact(BaseModel):
    fact_id: str = Field(default_factory=lambda: new_id("F"))
    publication_number: str
    passage_id: str
    category: FactCategory
    statement: str = Field(..., min_length=3, max_length=600)
    quote: str = Field(..., min_length=3, max_length=2000)
    value: str | None = None
    unit: str | None = None
    extractor: str = "unknown"


class SupportStatus(str, Enum):
    supported = "supported"
    partial = "partial"
    unsupported = "unsupported"
    invalid_citation = "invalid_citation"


class CheckResult(BaseModel):
    name: str
    passed: bool
    detail: str = ""


class Verification(BaseModel):
    fact_id: str
    status: SupportStatus
    checks: list[CheckResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    judge: str | None = None


class ReviewDecision(str, Enum):
    pending = "pending"
    accepted = "accepted"
    excluded = "excluded"
    edited = "edited"


class FactReview(BaseModel):
    fact_id: str
    decision: ReviewDecision = ReviewDecision.pending
    edited_statement: str | None = None
    note: str | None = None
    reviewed_at: datetime | None = None


class CitedSentence(BaseModel):
    text: str
    fact_ids: list[str] = Field(default_factory=list)


class Theme(BaseModel):
    theme: str
    publication_numbers: list[str]
    fact_ids: list[str]
    summary: list[CitedSentence] = Field(default_factory=list)


class WithheldSentence(BaseModel):
    """A summary sentence the sentence check held back (`prooflayer.verify.sentences`), with why."""

    theme: str
    text: str
    fact_ids: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class Conflict(BaseModel):
    publication_number: str
    category: FactCategory
    fact_ids: list[str]
    detail: str


class Synthesis(BaseModel):
    executive_summary: list[CitedSentence] = Field(default_factory=list)
    themes: list[Theme] = Field(default_factory=list)
    comparison_rows: list[dict[str, Any]] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    uncited_sentences_dropped: int = 0
    # Sentences that cite allowed facts but say something no cited quote says. Shown, never hidden.
    withheld_sentences: list[WithheldSentence] = Field(default_factory=list)


# --------------------------------------------------------------------------- run state


class RunStatus(str, Enum):
    created = "created"
    planning = "planning"
    retrieving = "retrieving"
    extracting = "extracting"
    verifying = "verifying"
    synthesizing = "synthesizing"
    awaiting_review = "awaiting_review"
    approved = "approved"
    failed = "failed"


class Stage(str, Enum):
    plan = "plan"
    retrieve = "retrieve"
    extract = "extract"
    verify = "verify"
    synthesize = "synthesize"
    review = "review"
    export = "export"


class StageEvent(BaseModel):
    stage: Stage
    status: str  # started | succeeded | retry | failed | skipped
    attempt: int = 1
    message: str = ""
    at: datetime = Field(default_factory=utcnow)
    duration_ms: int | None = None


class BudgetUsage(BaseModel):
    steps: int = 0
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # Replies answered from the reply cache (off by default); included in llm_calls above.
    cache_hits: int = 0
    cache_misses: int = 0


class ResearchRun(BaseModel):
    run_id: str = Field(default_factory=lambda: new_id("run"))
    request: ResearchRequest
    kind: str = Field("landscape", description="landscape | prosecution")
    application_number: str | None = None
    status: RunStatus = RunStatus.created
    provider: str = ""
    llm_backend: str = ""
    llm_model: str = ""
    is_offline_fixture: bool = False
    plan: ResearchPlan | None = None
    documents: list[PatentDocument] = Field(default_factory=list)
    facts: list[ExtractedFact] = Field(default_factory=list)
    verifications: dict[str, Verification] = Field(default_factory=dict)
    synthesis: Synthesis | None = None
    reviews: dict[str, FactReview] = Field(default_factory=dict)
    events: list[StageEvent] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    budget: BudgetUsage = Field(default_factory=BudgetUsage)
    completed_stages: list[Stage] = Field(default_factory=list)
    error: str | None = None
    approved_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    def document(self, publication_number: str) -> PatentDocument | None:
        return next((d for d in self.documents if d.publication_number == publication_number), None)

    def fact(self, fact_id: str) -> ExtractedFact | None:
        return next((f for f in self.facts if f.fact_id == fact_id), None)

    def effective_statement(self, fact_id: str) -> str:
        f = self.fact(fact_id)
        r = self.reviews.get(fact_id)
        if r and r.decision == ReviewDecision.edited and r.edited_statement:
            return r.edited_statement
        return f.statement if f else ""

    def report_fact_ids(self) -> list[str]:
        """Facts allowed into a report: verified as supported and not excluded by the reviewer."""
        out = []
        for f in self.facts:
            v = self.verifications.get(f.fact_id)
            r = self.reviews.get(f.fact_id)
            if not v or v.status != SupportStatus.supported:
                continue
            if r and r.decision == ReviewDecision.excluded:
                continue
            out.append(f.fact_id)
        return out
