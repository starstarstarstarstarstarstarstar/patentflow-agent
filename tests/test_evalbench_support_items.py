"""The support items: the sampling helpers, the 40 constructed items, and the seeded draw.

Hand-worked values for the sampling tests. With seed "s1", the first 12 hex digits of
sha256("s1:draw:<id>") and sha256("s1:order:<id>") were computed OUTSIDE Python, with
`printf 's1:draw:a' | sha256sum`, and sorted by eye:

  draw order    g 011c..  e 3d50..  d 6857..  c 9b71..  a ad71..  b f407..  f f9ad..
  order order   g 61dd..  f 9b80..  e ba36..  d c3d7..  a c581..  c cfb7..  b dad1..

Tests that need the private run database (it is not in the repository) are skipped when it
is absent, and say so.
"""

import importlib.util
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

import pytest

from evalbench import sampling
from evalbench.io import load_manifest, read_jsonl
from evalbench.labels import LabelStatus, expert_only, resolve
from evalbench.schema import Origin, SupportItem, SupportLabelRecord

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "datasets" / "patent-chem-v1"
ITEMS = DATASET / "support_items.jsonl"
AI_LABELS = DATASET / "provisional" / "support_ai_labels.jsonl"
DRAW = DATASET / "sampling" / "support_draw.json"
STRATA = DATASET / "sampling" / "support_draw_strata.json"
LEGACY = ROOT / "eval" / "verification_set.jsonl"
FIXTURE = ROOT / "data" / "fixtures" / "sodium_ion_anode_snippets.json"
RUN_DB = ROOT / "var" / "patentflow.sqlite3"
WEEKLY_FILE = ROOT / "data" / "raw" / "ipa241226.zip"

needs_run_db = pytest.mark.skipif(
    not RUN_DB.is_file(), reason="the private run database var/patentflow.sqlite3 is not here"
)


# ------------------------------------------------------------------ sampling helpers


def test_hash_key_matches_sha256sum():
    assert sampling.hash_key("s1", "draw", "a").startswith("ad71ad349016")
    assert sampling.hash_key("s1", "order", "a").startswith("c581110194b7")


def test_hash_order_by_hand():
    assert sampling.hash_order("abcdefg", "s1", "draw") == list("gedcabf")
    assert sampling.hash_order("gfedcba", "s1", "draw") == list("gedcabf")  # input order is ignored


def test_stratified_draw_by_hand():
    frame = {"x": ["a", "b", "c", "d"], "y": ["e", "f", "g"]}
    # x: of a b c d the draw order is d c a b, so two items are d and c.
    # y: five are asked for but only three exist: all three come back, nothing is made up.
    assert sampling.stratified_draw(frame, {"x": 2, "y": 5}, "s1") == {
        "x": ["d", "c"],
        "y": ["g", "e", "f"],
    }


def test_removing_a_candidate_does_not_reshuffle_the_others():
    with_d = sampling.stratified_draw({"x": ["a", "b", "c", "d"]}, {"x": 2}, "s1")["x"]
    without_d = sampling.stratified_draw({"x": ["a", "b", "c"]}, {"x": 2}, "s1")["x"]
    assert with_d == ["d", "c"]
    assert without_d == ["c", "a"]  # c keeps its place, a moves up


def test_blocked_order_by_hand():
    drawn = {"x": ["d", "c", "a", "b"], "y": ["g", "e", "f"]}
    # Two of x and one of y per block:
    #   block 0 = d c g   block 1 = a b e   block 2 = f (x has run out)
    # Inside a block, by the "order" hashes: g d c / e a b / f.
    assert sampling.blocked_order(drawn, {"x": 2, "y": 1}, "s1") == list("gdceabf")


def test_sampling_refuses_bad_input():
    with pytest.raises(ValueError, match="same strata"):
        sampling.stratified_draw({"x": ["a"]}, {"y": 1}, "s1")
    with pytest.raises(ValueError, match="twice"):
        sampling.stratified_draw({"x": ["a"], "y": ["a"]}, {"x": 1, "y": 1}, "s1")
    with pytest.raises(ValueError, match="negative"):
        sampling.stratified_draw({"x": ["a"]}, {"x": -1}, "s1")
    with pytest.raises(ValueError, match="at least one"):
        sampling.blocked_order({"x": ["a"]}, {"x": 0}, "s1")
    with pytest.raises(ValueError, match="same strata"):
        sampling.blocked_order({"x": ["a"]}, {"y": 1}, "s1")


# ------------------------------------------------------------------ the files that were built


@pytest.fixture(scope="module")
def items() -> list[SupportItem]:
    return read_jsonl(ITEMS, SupportItem)


@pytest.fixture(scope="module")
def draw() -> dict:
    return json.loads(DRAW.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def strata() -> dict[str, str]:
    return json.loads(STRATA.read_text(encoding="utf-8"))["strata"]


@pytest.fixture(scope="module")
def script():
    """The draw script, loaded from its file (it is a script, not part of a package)."""
    path = ROOT / "benchmarks" / "evalbench" / "draw_support_items.py"
    spec = importlib.util.spec_from_file_location("draw_support_items", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["draw_support_items"] = module
    spec.loader.exec_module(module)
    return module


def test_all_items_parse_and_ids_are_unique(items):
    assert len(items) == 200
    assert len({i.item_id for i in items}) == 200
    assert Counter(i.origin.kind for i in items) == {"constructed": 40, "system_output": 160}
    # An id says where the item came from and nothing else: no verdict can hide in it.
    assert all(re.fullmatch(r"con-E\d{3}|sys-[0-9a-f]{12}", i.item_id) for i in items)
    assert all(i.family_id == i.doc_id for i in items)


def test_constructed_items_are_copied_verbatim_from_the_legacy_set(items):
    # The passages come from PatentFlow's own fixture loader here, not from the script's
    # copy of the numbering rule: two routes to the same text must agree.
    from patentflow.retrieval.index import load_fixture_documents

    _, documents = load_fixture_documents(FIXTURE)
    text_at = {(d.publication_number, p.passage_id): p.text for d in documents for p in d.passages}
    legacy = [json.loads(line) for line in LEGACY.read_text(encoding="utf-8").splitlines()]
    constructed = [i for i in items if i.origin.kind == "constructed"]
    assert [i.item_id for i in constructed] == [f"con-{row['id']}" for row in legacy]
    for item, row in zip(constructed, legacy, strict=True):
        assert (item.doc_id, item.passage_id) == (row["publication_number"], row["passage_id"])
        assert (item.statement, item.quote) == (row["statement"], row["quote"])
        assert item.passage_text == text_at.get((row["publication_number"], row["passage_id"]))
        assert item.origin.source == f"eval/verification_set.jsonl#{row['id']}"
    # Worked out by reading the fixture: E038 cites passage 009 of a document with three
    # passages, E039 cites another document's passage, E040 cites a document with none.
    assert [i.item_id for i in constructed if i.passage_text is None] == [
        "con-E038",
        "con-E039",
        "con-E040",
    ]


def test_legacy_gold_became_provisional_ai_labels_in_a_separate_file(items):
    records = read_jsonl(AI_LABELS, SupportLabelRecord)
    legacy = {
        f"con-{row['id']}": row
        for row in map(json.loads, LEGACY.read_text(encoding="utf-8").splitlines())
    }
    assert len(records) == 40 and {r.item_id for r in records} == set(legacy)
    for r in records:
        assert r.labeler_kind.value == "ai"
        assert (r.label.value, r.note) == (legacy[r.item_id]["gold"], legacy[r.item_id]["why"])
    # Counted from eval/verification_set.jsonl: 20 + 13 + 4 + 3 = 40.
    assert Counter(r.label.value for r in records) == {
        "supported": 20,
        "unsupported": 13,
        "partial": 4,
        "invalid_citation": 3,
    }
    # They resolve as provisional, and a headline score (expert only) sees none of them.
    resolved = resolve(records)
    assert {r.status for r in resolved.values()} == {LabelStatus.provisional_ai}
    assert expert_only(resolved) == {}
    # None of them was written where expert labels live.
    expert_file = DATASET / "labels" / "support.jsonl"
    if expert_file.exists():
        on_file = read_jsonl(expert_file, SupportLabelRecord)
        assert {r.labeler_kind.value for r in on_file} == {"expert"}
        assert not {r.record_id for r in on_file} & {r.record_id for r in records}


def test_no_item_file_holds_a_verdict_or_a_stratum(items, strata):
    allowed = set(SupportItem.model_fields)
    allowed_origin = set(Origin.model_fields)
    stratum_names = set(strata.values())
    forbidden = stratum_names | {"supported", "unsupported", "partial", "invalid_citation"}
    for line in ITEMS.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        assert set(row) == allowed
        assert set(row["origin"]) == allowed_origin
        # Statements and passages are patent text and may say "supported catalyst"; the
        # fields this project wrote itself must not carry a verdict word.
        for own_text in (row["item_id"], row["origin"]["note"], row["origin"]["source"]):
            assert not any(word in own_text for word in forbidden)


def test_draw_file_holds_counts_and_order_but_no_stratum_per_item(draw, strata):
    assert draw["seed"] == "patent-chem-v1/support-draw/1"
    assert all(isinstance(i, str) for i in draw["order"])
    # Outside "order", the draw file names no item at all.
    rest = json.dumps({k: v for k, v in draw.items() if k != "order"})
    assert not any(item_id in rest for item_id in strata)


def test_order_is_the_items_file_order_and_batch_1_is_60(items, draw, strata):
    assert draw["order"] == [i.item_id for i in items]
    assert draw["items_total"] == 200
    first_60 = draw["order"][:60]
    assert all(i.startswith("con-") for i in first_60[:40])
    assert Counter(strata[i] for i in first_60[40:]) == {
        "accepted": 10,
        "held_partial": 3,
        "held_quote_found": 4,
        "held_quote_missing": 3,
    }
    assert draw["batch_1"] == {
        "size": 60,
        "constructed": 40,
        "drawn": 20,
        "drawn_by_stratum": {
            "accepted": 10,
            "held_partial": 3,
            "held_quote_found": 4,
            "held_quote_missing": 3,
        },
    }


def test_every_block_of_20_has_the_same_mix_and_is_in_hash_order(draw, strata):
    drawn = draw["order"][40:]
    assert set(drawn) == set(strata) and len(drawn) == 160
    for start in range(0, 160, 20):
        block = drawn[start : start + 20]
        assert Counter(strata[i] for i in block) == {
            "accepted": 10,
            "held_partial": 3,
            "held_quote_found": 4,
            "held_quote_missing": 3,
        }
        # Position inside a block follows the hash, not the stratum.
        assert block == sampling.hash_order(block, draw["seed"], "order")


def test_recorded_counts_add_up(draw, strata):
    frame = draw["frame"]
    assert frame["usable"] == (
        frame["facts_in_runs"]
        - frame["dropped_repeat_of_an_earlier_fact"]
        - frame["dropped_no_passage_text"]
        - frame["dropped_not_representable"]
        - frame["facts_dropped_with_excluded_documents"]
    )
    assert sum(s["available"] for s in draw["strata"]) == frame["usable"]
    assert sum(r["facts"] for r in draw["sources"]["runs"]) == frame["facts_in_runs"]
    per_stratum = Counter(strata.values())
    for s in draw["strata"]:
        assert s["drawn"] == per_stratum[s["name"]] == min(s["allocated"], s["available"])
        assert s["allocated"] == s["per_block"] * draw["blocks"]
    assert sum(s["per_block"] for s in draw["strata"]) == draw["block_size"] == 20


def test_new_files_are_pinned_in_the_manifest():
    files = load_manifest(DATASET).files
    assert files["support_items.jsonl"].records == 200
    assert files["provisional/support_ai_labels.jsonl"].records == 40
    assert "sampling/support_draw.json" in files and "sampling/support_draw_strata.json" in files


# ------------------------------------------------------------------ against the private sources


@needs_run_db
def test_drawn_items_are_copied_verbatim_from_the_stored_runs(items):
    from patentflow.schemas import ResearchRun

    con = sqlite3.connect(f"file:{RUN_DB}?mode=ro", uri=True)
    runs: dict[str, ResearchRun] = {}
    checked = 0
    for item in items:
        if item.origin.kind != "system_output":
            continue
        run_id, fact_id = item.origin.source.split("#")
        if run_id not in runs:
            row = con.execute("select run_json from runs where run_id = ?", (run_id,)).fetchone()
            runs[run_id] = ResearchRun.model_validate_json(row[0])
        run = runs[run_id]
        fact = next(f for f in run.facts if f.fact_id == fact_id)
        passage = next(
            p for d in run.documents for p in d.passages if p.passage_id == fact.passage_id
        )
        assert (item.doc_id, item.passage_id) == (fact.publication_number, fact.passage_id)
        assert passage.publication_number == item.doc_id
        assert (item.statement, item.quote) == (fact.statement, fact.quote)
        assert item.passage_text == passage.text
        assert item.origin.produced_by == run.llm_model
        checked += 1
    con.close()
    assert checked == 160


@needs_run_db
@pytest.mark.skipif(not WEEKLY_FILE.is_file(), reason="the weekly file ipa241226.zip is not here")
def test_rerunning_the_draw_changes_nothing(script, monkeypatch, capsys):
    if (
        script.denylist.load_private_terms() is None
        or not script.bc.DEFAULT_EXAMINER_LIST.is_file()
    ):
        pytest.skip("the private lists are not on this machine")
    monkeypatch.chdir(ROOT)
    before = {p: p.read_bytes() for p in (ITEMS, AI_LABELS, DRAW, STRATA)}
    assert script.main(["--check"]) == 0
    assert "4 of 4 files identical" in capsys.readouterr().out
    assert {p: p.read_bytes() for p in before} == before  # --check wrote nothing


def test_script_item_ids_ignore_everything_but_content(script):
    a = script.system_item_id("D1", "D1:[0001]", "statement", "quote")
    assert a == script.system_item_id("D1", "D1:[0001]", "statement", "quote")
    assert a != script.system_item_id("D1", "D1:[0001]", "statement", "quote ")
    # The separator keeps ("ab", "c") and ("a", "bc") apart.
    assert script.system_item_id("ab", "c", "s", "q") != script.system_item_id("a", "bc", "s", "q")
    assert re.fullmatch(r"sys-[0-9a-f]{12}", a)
