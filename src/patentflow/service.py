"""Wiring: builds providers, model clients and orchestrators from settings for API, CLI and UI."""

from __future__ import annotations

import logging
from functools import lru_cache

from patentflow.config import Settings, get_settings
from patentflow.llm import get_llm
from patentflow.llm.base import LLMClient
from patentflow.pipeline.orchestrator import ResearchOrchestrator
from patentflow.pipeline.review import apply_review, approve
from patentflow.providers import get_provider
from patentflow.providers.base import PatentProvider
from patentflow.schemas import ResearchRequest, ResearchRun, ReviewDecision
from patentflow.storage.db import RunStore

log = logging.getLogger(__name__)


class PatentFlowService:
    def __init__(self, settings: Settings | None = None, store: RunStore | None = None):
        self.settings = settings or get_settings()
        self.store = store or RunStore(self.settings.db_path)
        self._providers: dict[str, PatentProvider] = {}

    def provider(self, name: str | None = None) -> PatentProvider:
        key = (name or self.settings.provider).lower()
        if key not in self._providers:
            self._providers[key] = get_provider(self.settings, key)
        return self._providers[key]

    def llm(self, backend: str | None = None, model: str | None = None) -> LLMClient:
        return get_llm(self.settings, backend, model)

    def orchestrator(self, run_or_request: ResearchRun | ResearchRequest) -> ResearchOrchestrator:
        req = run_or_request.request if isinstance(run_or_request, ResearchRun) else run_or_request
        provider_name = (
            run_or_request.provider
            if isinstance(run_or_request, ResearchRun) and run_or_request.provider
            else req.provider
        )
        backend = (
            run_or_request.llm_backend
            if isinstance(run_or_request, ResearchRun) and run_or_request.llm_backend
            else req.llm_backend
        )
        model = (
            run_or_request.llm_model
            if isinstance(run_or_request, ResearchRun)
            and run_or_request.llm_model
            and backend != "mock"
            else req.llm_model
        )
        return ResearchOrchestrator(
            self.settings, self.provider(provider_name), self.llm(backend, model), self.store
        )

    def create_run(self, request: ResearchRequest) -> ResearchRun:
        return self.orchestrator(request).create(request)

    def execute(self, run_id: str) -> ResearchRun:
        run = self._get(run_id)
        return self.orchestrator(run).execute(run)

    def research(self, request: ResearchRequest) -> ResearchRun:
        orch = self.orchestrator(request)
        return orch.execute(orch.create(request))

    def review(
        self,
        run_id: str,
        fact_id: str,
        decision: ReviewDecision,
        edited_statement: str | None = None,
        note: str | None = None,
    ) -> ResearchRun:
        run = self._get(run_id)
        apply_review(run, fact_id, decision, edited_statement, note)
        self.store.save(run)
        return run

    def approve(self, run_id: str, require_all_reviewed: bool = False) -> ResearchRun:
        run = self._get(run_id)
        approve(
            run,
            self.llm(run.llm_backend, run.llm_model if run.llm_backend != "mock" else None),
            require_all_reviewed=require_all_reviewed,
        )
        self.store.save(run)
        return run

    def _get(self, run_id: str) -> ResearchRun:
        run = self.store.get(run_id)
        if run is None:
            raise KeyError(run_id)
        return run


@lru_cache
def default_service() -> PatentFlowService:
    return PatentFlowService()
