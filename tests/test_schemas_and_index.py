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


def _compact_corpus():
    return [
        _doc("US1A1", "Hard carbon anode", "hard carbon for sodium-ion anodes", date(2020, 1, 1)),
        _doc("US2A1", "Lawn mower", "a blade", date(2021, 1, 1)),
        _doc("US3A1", "Silicon anode", "silicon anode for lithium batteries", date(2015, 1, 1)),
        _doc("US4A1", "Cathode", "an anode and a cathode, " * 5, date(2022, 1, 1)),
    ]


def test_compact_index_returns_the_same_results_as_the_full_one(tmp_path):
    full = CorpusIndex(tmp_path / "full.sqlite3")
    small = CorpusIndex(tmp_path / "small.sqlite3", compact=True)
    full.add_many(_compact_corpus())
    small.add_many(_compact_corpus())
    for terms in (["anode"], ["hard carbon", "silicon"], ["blade"], ["absent word"]):
        q = SearchQuery(any_terms=terms, limit=10)
        got = [(d.publication_number, d.relevance) for d in small.search(q)]
        assert got == [(d.publication_number, d.relevance) for d in full.search(q)]
    assert small.get("US3A1").title == "Silicon anode"
    assert small.rank_passages("US3A1", ["silicon"], 5) == ["US3A1:1"]
    assert small.rank_passages("US9A1", ["silicon"], 5) == []


def test_compact_index_is_recognised_on_reopen_and_replaces(tmp_path):
    path = tmp_path / "small.sqlite3"
    CorpusIndex(path, compact=True).add_many(_compact_corpus())
    again = CorpusIndex(path)  # no flag: the layout is read from the file
    assert again.compact
    again.add(_doc("US1A1", "Replaced", "tungsten only", date(2020, 1, 1)))
    assert again.count() == 4
    found = again.search(SearchQuery(any_terms=["tungsten"], limit=10))
    assert [d.publication_number for d in found] == ["US1A1"]
    assert again.search(SearchQuery(any_terms=["hard carbon"], limit=10)) == []


def test_compact_flag_does_not_convert_an_existing_full_index(tmp_path):
    path = tmp_path / "full.sqlite3"
    CorpusIndex(path).add_many(_compact_corpus())
    with pytest.raises(ValueError, match="full layout"):
        CorpusIndex(path, compact=True)
