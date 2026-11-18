"""Offline provider over a labeled fixture corpus of real, previously retrieved documents.

Results are always marked `is_offline_fixture=True` so the UI, API and reports can never
present them as a live search.
"""

from __future__ import annotations

from pathlib import Path

from patentflow.providers.base import PatentProvider
from patentflow.retrieval.index import CorpusIndex, load_fixture_documents
from patentflow.schemas import PatentDocument, SearchQuery, SearchResult


class OfflineFixtureProvider(PatentProvider):
    name = "offline"
    is_offline_fixture = True

    def __init__(self, corpus_path: Path):
        self.corpus_path = Path(corpus_path)
        self.meta, docs = load_fixture_documents(self.corpus_path)
        self.index = CorpusIndex()
        self.index.add_many(docs)

    def search(self, query: SearchQuery) -> SearchResult:
        docs = self.index.search(query)
        warnings = [
            f"OFFLINE FIXTURE: results come from '{self.meta.get('corpus_id')}', "
            f"retrieved {self.meta.get('retrieved_at')}, not from a live patent search."
        ]
        warnings += [f"Fixture limitation: {x}" for x in self.meta.get("limitations", [])]
        return SearchResult(
            provider=self.name,
            query=query,
            documents=docs,
            total_hits=len(docs),
            is_offline_fixture=True,
            warnings=warnings,
        )

    def get_document(self, publication_number: str) -> PatentDocument | None:
        return self.index.get(publication_number)

    def describe(self) -> dict:
        return {
            **super().describe(),
            "corpus_id": self.meta.get("corpus_id"),
            "retrieved_at": self.meta.get("retrieved_at"),
            "documents": self.index.count(),
            "retrieval_method": self.meta.get("retrieval_method"),
            "limitations": self.meta.get("limitations", []),
        }
