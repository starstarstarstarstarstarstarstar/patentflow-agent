from datetime import date

import pytest
from pydantic import ValidationError

from patentflow.retrieval.index import CorpusIndex, build_match, fts_phrase
from patentflow.schemas import Passage, PatentDocument, ResearchRequest, SearchQuery


def _doc(pn, title, text, d=None, assignee="Acme"):
    return PatentDocument(
        publication_number=pn,
        title=title,
        provider="test",
        publication_date=d,
        assignees=[assignee],
        passages=[
            Passage(passage_id=f"{pn}:1", publication_number=pn, section="abstract", text=text)
        ],
    )


def test_request_validation():
    with pytest.raises(ValidationError):
        ResearchRequest(question="short")
    r = ResearchRequest(question="  what   anode materials exist?  ")
    assert r.question == "what anode materials exist?"


def test_search_query_needs_terms():
    with pytest.raises(ValidationError):
        SearchQuery(any_terms=[], all_terms=[])


def test_fts_phrase_escapes_quotes_and_operators():
    assert fts_phrase('hard "carbon"') == '"hard carbon"'
    assert fts_phrase("   ") is None
    m = build_match(["sodium-ion", "anode OR x"], ["carbon"])
    assert "OR" in m and '"carbon"' in m


def test_index_search_rank_and_filters():
    idx = CorpusIndex()
    idx.add(
        _doc("US1A1", "Hard carbon anode", "hard carbon for sodium-ion anodes", date(2020, 1, 1))
    )
    idx.add(_doc("US2A1", "Lawn mower", "a blade", date(2021, 1, 1)))
    idx.add(_doc("US3A1", "Silicon anode", "silicon anode for lithium", date(2015, 1, 1)))
    res = idx.search(SearchQuery(any_terms=["hard carbon", "anode"], limit=10))
    assert [d.publication_number for d in res][0] == "US1A1"
    assert "US2A1" not in [d.publication_number for d in res]
    assert all(0.2 <= d.relevance <= 1.0 for d in res)
    res = idx.search(SearchQuery(any_terms=["anode"], date_from=date(2019, 1, 1), limit=10))
    assert [d.publication_number for d in res] == ["US1A1"]
    assert idx.get("US3A1").title == "Silicon anode"
    assert idx.count() == 3


def test_index_upsert_replaces(tmp_path):
    idx = CorpusIndex(tmp_path / "i.sqlite3")
    idx.add(_doc("US1A1", "old", "old text"))
    idx.add(_doc("US1A1", "new", "new text"))
    assert idx.count() == 1
    assert idx.get("US1A1").title == "new"
    assert not idx.search(SearchQuery(any_terms=["old"]))


def test_fixture_is_labelled_and_verbatim(fixture_docs):
    meta, docs = fixture_docs
    assert meta["corpus_id"].startswith("sodium-ion")
    assert meta["limitations"]
    assert len(docs) == 10
    assert all(d.is_fixture for d in docs.values())
    assert docs["WO2015019922A1"].machine_translation
    assert docs["US9742027B2"].passages == []
    assert all(p.partial for d in docs.values() for p in d.passages)
