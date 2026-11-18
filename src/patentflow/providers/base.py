"""Provider abstraction: every patent data source implements `PatentProvider`."""

from __future__ import annotations

from abc import ABC, abstractmethod

from patentflow.schemas import PatentDocument, SearchQuery, SearchResult


class PatentProvider(ABC):
    name: str = "base"
    #: True when results come from stored fixtures, never from a live search.
    is_offline_fixture: bool = False
    #: True when documents carry citable text passages (not just bibliographic data).
    provides_text: bool = True

    @abstractmethod
    def search(self, query: SearchQuery) -> SearchResult: ...

    @abstractmethod
    def get_document(self, publication_number: str) -> PatentDocument | None: ...

    def describe(self) -> dict:
        return {
            "name": self.name,
            "is_offline_fixture": self.is_offline_fixture,
            "provides_text": self.provides_text,
        }

    def close(self) -> None:  # pragma: no cover - optional
        pass
