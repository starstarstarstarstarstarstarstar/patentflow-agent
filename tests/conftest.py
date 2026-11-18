"""Shared test fixtures. Nothing here touches the network or a real model."""

from __future__ import annotations

from pathlib import Path

import pytest

from patentflow.config import Settings
from patentflow.retrieval.index import load_fixture_documents
from patentflow.service import PatentFlowService
from patentflow.storage.db import RunStore

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "data" / "fixtures" / "sodium_ion_anode_snippets.json"
TEST_DATA = Path(__file__).resolve().parent / "data"
QUESTION = "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        provider="offline",
        llm_backend="mock",
        offline_corpus=CORPUS,
        db_path=tmp_path / "runs.sqlite3",
        cache_dir=tmp_path / "cache",
        bulk_index_path=tmp_path / "bulk.sqlite3",
        bulk_xml_dir=tmp_path / "bulk",
        uspto_odp_api_key=None,
    )


@pytest.fixture
def service(settings: Settings) -> PatentFlowService:
    return PatentFlowService(settings, RunStore(settings.db_path))


@pytest.fixture(scope="session")
def fixture_docs():
    meta, docs = load_fixture_documents(CORPUS)
    return meta, {d.publication_number: d for d in docs}


@pytest.fixture
def completed_run(service):
    from patentflow.schemas import ResearchRequest

    return service.research(ResearchRequest(question=QUESTION))
