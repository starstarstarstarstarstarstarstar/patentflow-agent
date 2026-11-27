"""The judge growth set (benchmarks/judge_growth): drawn by its written rule, nothing seen before.

These tests read only the committed files. They need no model and no private file.
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from pathlib import Path

import pytest

from evalbench.io import read_jsonl
from evalbench.planted import FAULT_KINDS
from evalbench.schema import SupportItem

ROOT = Path(__file__).resolve().parents[1]
GROWTH = ROOT / "benchmarks" / "judge_growth"
PATENT = ROOT / "datasets" / "patent-chem-v1"

pytestmark = pytest.mark.skipif(
    not (GROWTH / "items.jsonl").is_file(), reason="growth set not built"
)


def _items() -> list[SupportItem]:
    return read_jsonl(GROWTH / "items.jsonl", SupportItem)


def _construction() -> dict[str, dict]:
    rows = [json.loads(line) for line in (GROWTH / "construction.jsonl").open(encoding="utf-8")]
    return {r["item_id"]: r for r in rows}


def test_two_hundred_items_twenty_pairs_per_kind() -> None:
    items = _items()
    construction = _construction()
    assert len(items) == 200
    assert set(construction) == {i.item_id for i in items}
    roles = Counter(c["role"] for c in construction.values())
    assert roles == {"clean": 100, "fault": 100}
    kinds = Counter(c["fault_kind"] for c in construction.values() if c["role"] == "fault")
    assert kinds == {k: 20 for k in FAULT_KINDS}


def test_no_item_from_a_document_the_judge_has_seen() -> None:
    support = read_jsonl(PATENT / "support_items.jsonl", SupportItem)
    seen_docs = {i.doc_id for i in support}
    split = json.loads((PATENT / "sampling" / "judge_split_2.json").read_text(encoding="utf-8"))
    seen_docs |= set(split["dev_doc_ids"]) | set(split["held_out_doc_ids"])
    seen_ids = {i.item_id for i in support}
    for item in _items():
        assert item.doc_id not in seen_docs
        assert item.item_id not in seen_ids


def test_quote_is_cut_from_its_passage_and_clean_statement_is_the_quote() -> None:
    construction = _construction()
    for item in _items():
        assert item.passage_text is not None and item.quote in item.passage_text
        role = construction[item.item_id]["role"]
        if role == "clean":
            assert item.statement == item.quote
        else:
            assert item.statement != item.quote


def test_one_sentence_per_document_per_kind() -> None:
    construction = _construction()
    pairs = Counter(
        (item.doc_id, construction[item.item_id]["pair_kind"])
        for item in _items()
        if construction[item.item_id]["role"] == "fault"
    )
    assert max(pairs.values()) == 1


def test_four_label_truth_follows_the_guide_worked_calls() -> None:
    expected = {
        "number": "partial",
        "unit": "partial",
        "added_condition": "partial",
        "entity": "unsupported",
        "negation": "unsupported",
    }
    for row in _construction().values():
        if row["role"] == "clean":
            assert row["truth"] == "supported"
        else:
            assert row["truth"] == expected[row["fault_kind"]]


def test_the_ids_say_nothing_about_the_role() -> None:
    for item in _items():
        assert item.item_id.startswith("jg1-")
        assert "clean" not in item.item_id and "fault" not in item.item_id


def test_corpus_is_disjoint_from_the_judged_documents() -> None:
    with gzip.open(PATENT / "corpus.jsonl.gz", "rt", encoding="utf-8") as fh:
        corpus = {json.loads(line)["doc_id"] for line in fh}
    support = {i.doc_id for i in read_jsonl(PATENT / "support_items.jsonl", SupportItem)}
    assert not corpus & support


SCORES = GROWTH / "results" / "scores.json"


@pytest.mark.skipif(not SCORES.is_file(), reason="judge not run yet")
def test_published_scores_match_the_label_file() -> None:
    """The figures quoted in docs/evalbench/JUDGE.md Part 3 come from this file and this file only."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("jg_score", GROWTH / "score.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    now = module.scores()
    assert now == json.loads(SCORES.read_text(encoding="utf-8"))
    a = now["group_A"]
    assert now["missing"] == [] and now["records"] == 396
    assert round(a["kappa"], 3) == 0.887 and a["reaches_mark"]
    assert (a["planted_rejected"]["k"], a["clean_accepted"]["k"]) == (99, 100)
    # Group B is decided by the judge's address check in code: the model never sees it.
    assert now["group_B"]["decided_by_address_check"] == now["group_B"]["items"] == 162
