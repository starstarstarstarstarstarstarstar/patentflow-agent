"""Prosecution-history runs: one application's examination record through the same
extract -> verify -> synthesize -> review pipeline as a landscape run.

The plan and retrieve stages are replaced by a fixed plan and a file-wrapper download, so no
model call decides what is read. Everything after that is unchanged: every fact must quote
one passage of one document verbatim, and only verified facts reach a report.
"""

from __future__ import annotations

from patentflow.config import Settings
from patentflow.llm.base import LLMClient
from patentflow.pipeline.orchestrator import ResearchOrchestrator
from patentflow.prosecution.fetch import FileWrapperClient
from patentflow.prosecution.parse import to_documents
from patentflow.providers.base import PatentProvider
from patentflow.providers.http import ProviderError
from patentflow.schemas import (
    PatentDocument,
    ResearchPlan,
    ResearchRequest,
    ResearchRun,
    SearchQuery,
    SearchResult,
    Stage,
    StageEvent,
)
from patentflow.storage.db import RunStore

DEFAULT_QUESTION = (
    "What did the examiner reject and on what grounds, which references were relied on, what "
    "did the applicant argue or amend in reply, and what was allowed?"
)
# Report headings: a heading is used only if its keywords separate the verified facts
# (see pipeline.synthesis.assign_themes).
CONCEPTS: dict[str, list[str]] = {
    "Double patenting": ["double patenting", "terminal disclaimer", "terminal disclaimers"],
    "Obviousness (35 U.S.C. 103)": ["103", "obvious", "obviousness", "unpatentable over"],
    "Anticipation (35 U.S.C. 102)": ["102", "anticipated", "anticipation", "anticipates"],
    "Clarity and written description (35 U.S.C. 112)": [
        "112",
        "indefinite",
        "indefiniteness",
        "written description",
        "enablement",
    ],
    "Subject-matter eligibility (35 U.S.C. 101)": ["101", "abstract idea", "judicial exception"],
    "Allowable subject matter": ["allowable", "allowed", "allowance"],
}


class FileWrapperProvider(PatentProvider):
    """Placeholder provider for prosecution runs, which fetch by application number."""

    name = "uspto_file_wrapper"

    def search(self, query: SearchQuery) -> SearchResult:
        raise ProviderError(
            "prosecution runs do not search; start one with `patentflow prosecution <number>`"
        )

    def get_document(self, publication_number: str) -> PatentDocument | None:
        return None


def file_wrapper_client(settings: Settings, **kw) -> FileWrapperClient:
    key = settings.uspto_odp_api_key.get_secret_value() if settings.uspto_odp_api_key else None
    return FileWrapperClient(
        base_url=settings.uspto_odp_base_url,
        api_key=key,
        cache_dir=settings.cache_dir / "file_wrapper",
        **kw,
    )


def create_prosecution_run(
    settings: Settings,
    store: RunStore,
    llm: LLMClient,
    application_number: str,
    *,
    question: str | None = None,
    client: FileWrapperClient | None = None,
) -> ResearchRun:
    """Download the file wrapper and save a run that is ready for the extract stage."""
    own = client is None
    client = client or file_wrapper_client(settings)
    try:
        number = client.clean_number(application_number)
        wrapper = client.prosecution_documents(number)
        meta = client.metadata(number)
    finally:
        if own:
            client.close()
    if not wrapper:
        raise ProviderError(
            f"application {number} has no prosecution documents in its file wrapper"
        )
    title = meta.get("inventionTitle") or ""
    applicant = meta.get("firstApplicantName")
    documents = to_documents(wrapper, title=title, applicants=[applicant] if applicant else [])
    question = question or DEFAULT_QUESTION
    run = ResearchRun(
        request=ResearchRequest(question=question, max_documents=min(100, len(documents))),
        kind="prosecution",
        application_number=number,
        provider=FileWrapperProvider.name,
        llm_backend=llm.name,
        llm_model=llm.model,
        plan=ResearchPlan(
            objective=f"Prosecution history of US application {number}"
            + (f": {title}" if title else ""),
            concepts=list(CONCEPTS),
            search_terms=[number],
            synonyms=CONCEPTS,
            extraction_targets=[],
            rationale="Fixed plan: read the Office actions, applicant replies and claim sets "
            "of this application in date order.",
        ),
        documents=documents,
        completed_stages=[Stage.plan, Stage.retrieve],
    )
    with_text = sum(1 for d in documents if d.passages)
    run.events.append(StageEvent(stage=Stage.plan, status="succeeded", message="fixed plan"))
    run.events.append(
        StageEvent(
            stage=Stage.retrieve,
            status="succeeded",
            message=f"{len(documents)} file-wrapper documents, {with_text} with text",
        )
    )
    if with_text < len(documents):
        run.warnings.append(
            f"{len(documents) - with_text} of {len(documents)} prosecution documents are offered "
            "by USPTO as PDF only and were not read."
        )
    store.save(run)
    return run


def run_prosecution(
    settings: Settings,
    store: RunStore,
    llm: LLMClient,
    application_number: str,
    *,
    question: str | None = None,
    client: FileWrapperClient | None = None,
) -> ResearchRun:
    run = create_prosecution_run(
        settings, store, llm, application_number, question=question, client=client
    )
    return ResearchOrchestrator(settings, FileWrapperProvider(), llm, store).execute(run)
