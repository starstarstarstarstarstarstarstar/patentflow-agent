"""The labelling page: what it may show, what it saves, where it resumes, what comes back later.

All judgments here are made up and go to a temp folder (pytest's `tmp_path`). Nothing in this
file writes to `datasets/`.

The tiny dataset used for the hand-worked numbers:

  ten support items t01..t10 in that labelling order, batch 1 = the first five;
  t03 cites an address where nothing exists (passage_text null);
  t01: passage "Heat at 80 C. Then heat at 80 C again.", quote "heat at 80 C".
"""

import gzip
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from evalbench import labelling as lab
from evalbench.io import read_jsonl
from evalbench.labels import LabelStatus, resolve
from evalbench.schema import (
    CorpusDocument,
    CorpusPassage,
    ErrorReason,
    Evidence,
    LabelPass,
    Nomination,
    Origin,
    PoolEntry,
    QuestionItem,
    RelevanceLabelRecord,
    RequiredFact,
    SupportItem,
    SupportLabel,
    SupportLabelRecord,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "datasets" / "patent-chem-v1"
PAGE = str(ROOT / "ui" / "evalbench_label.py")
DAY0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
IDS = [f"t{n:02d}" for n in range(1, 11)]

# Words that must never reach the page: where an item came from, what a machine said about it.
FORBIDDEN_KEYS = {
    "item_id",
    "origin",
    "kind",
    "source",
    "produced_by",
    "label",
    "verdict",
    "status",
    "stratum",
    "nominations",
    "retriever",
    "rank",
}


def write_jsonl(path: Path, records) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r.model_dump(mode="json")) + "\n" for r in records)
    if path.suffix == ".gz":
        path.write_bytes(gzip.compress(text.encode()))
    else:
        path.write_text(text, encoding="utf-8")


def make_item(item_id: str, kind: str = "system_output") -> SupportItem:
    passage = "Heat at 80 C. Then heat at 80 C again." if item_id != "t03" else None
    return SupportItem(
        item_id=item_id,
        doc_id="D1",
        passage_id=f"D1:{item_id}",
        family_id="D1",
        statement=f"Statement of {item_id}",
        quote="heat at 80 C",
        passage_text=passage,
        origin=Origin(kind=kind, source=f"SECRET-RUN#{item_id}", produced_by="SECRET-MODEL"),
    )


@pytest.fixture
def tiny(tmp_path: Path) -> Path:
    """A dataset folder small enough to check by reading it. Guide version 1.0 (not a draft)."""
    folder = tmp_path / "tiny"
    folder.mkdir()
    manifest = {"schema_version": 1, "name": "tiny", "version": "0.0.1", "guide_version": "1.0"}
    (folder / "dataset.json").write_text(json.dumps({**manifest, "files": {}}))
    write_jsonl(folder / "support_items.jsonl", [make_item(i) for i in IDS])
    (folder / "sampling").mkdir()
    (folder / "sampling" / "support_draw.json").write_text(
        json.dumps({"order": IDS, "batch_1": {"size": 5}})
    )
    return folder


def session_at(folder: Path, when: datetime, **env) -> lab.Session:
    return lab.open_session(folder, {lab.LABELER_ENV: "tester", **env}, lambda: when)


def support_records(folder: Path) -> list[SupportLabelRecord]:
    return lab.load_records(lab.labels_path(folder, "support"), SupportLabelRecord)


def t(item_id: str) -> tuple[str, str]:
    return ("support", item_id)


# ---- what the page may see -------------------------------------------------------------


def test_highlight_marks_every_exact_occurrence():
    assert lab.highlight("a b a", "a") == (("a", True), (" b ", False), ("a", True))
    assert lab.highlight("Heat at 80 C.", "at 80") == (
        ("Heat ", False),
        ("at 80", True),
        (" C.", False),
    )
    # One changed character: no match, the passage comes back whole and unmarked.
    assert lab.highlight("Heat at 80 C.", "at 90") == (("Heat at 80 C.", False),)


def test_passage_html_escapes_angle_brackets():
    # "pH < 7" must stay text. Unescaped, a browser would treat "< 7 ..." as a tag.
    parts = lab.highlight("keep pH < 7 & stir", "pH < 7")
    assert lab.parts_to_html(parts) == "keep <mark>pH &lt; 7</mark> &amp; stir"


def keys_inside(value) -> set[str]:
    """Every dictionary key anywhere inside a nested payload."""
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys_inside(v)}
    if isinstance(value, (list, tuple)):
        return {k for v in value for k in keys_inside(v)}
    return set()


def test_support_payload_is_blind_for_every_real_item():
    deck = lab.load_support_deck(DATASET)
    assert len(deck.order) == 200
    for position, item_id in enumerate(deck.order, start=1):
        item = deck.items[item_id]
        payload = asdict(lab.support_view(item, position, len(deck.order)))
        assert set(payload) == {
            "position",
            "total",
            "statement",
            "quote",
            "passage_parts",
            "quote_found",
        }
        assert not keys_inside(payload) & FORBIDDEN_KEYS
        text = json.dumps(payload, ensure_ascii=False)
        # The id gives the origin away ("con-..." / "sys-..."), so it must not be in there,
        # and neither may the run it came from or the model that wrote it.
        for secret in (item.item_id, item.origin.source, item.origin.produced_by):
            assert secret not in text, f"{item_id}: {secret!r} reached the page payload"


def test_null_passage_gives_the_nothing_at_this_address_view():
    view = lab.support_view(make_item("t03"), 3, 10)
    assert view.passage_parts is None and view.quote_found is False
    found = lab.support_view(make_item("t01"), 1, 10)
    # The passage opens with "Heat" (capital H). The quote says "heat", so only the second
    # occurrence is an exact match: matching is case-sensitive, like the checker for questions.
    assert found.passage_parts == (
        ("Heat at 80 C. Then ", False),
        ("heat at 80 C", True),
        (" again.", False),
    )


def test_labelling_never_needs_the_verdict_or_ai_label_files(tmp_path):
    # Copy only the files the page is allowed to read. If the code opened the strata file or
    # the provisional AI labels, loading would fail here with "file not found".
    folder = tmp_path / "bare"
    (folder / "sampling").mkdir(parents=True)
    for rel in ("dataset.json", "support_items.jsonl", "sampling/support_draw.json"):
        (folder / rel).write_bytes((DATASET / rel).read_bytes())
    deck = lab.load_support_deck(folder)
    draw = json.loads((DATASET / "sampling" / "support_draw.json").read_text())
    assert list(deck.order) == draw["order"]  # the fixed order, untouched
    assert deck.batch_size == 60
    page_source = Path(PAGE).read_text()
    for word in ("origin", "nominations", "strata", "provisional", "passage_id"):
        assert word not in page_source, f"the page source mentions {word!r}"


# ---- who may record ----------------------------------------------------------------------


def test_draft_guide_is_refused_unless_overridden_on_purpose():
    refused = lab.recording_gate("0.1-draft", {})
    assert not refused.allowed and "still a draft" in refused.message
    assert not lab.recording_gate("0.1-draft", {lab.ALLOW_DRAFT_ENV: "yes"}).allowed  # only "1"
    overridden = lab.recording_gate("0.1-draft", {lab.ALLOW_DRAFT_ENV: "1"})
    assert overridden.allowed and "DRAFT" in overridden.message
    assert lab.recording_gate("1.0", {}) == lab.Gate(True, "")


def test_nothing_is_written_while_the_guide_is_a_draft(tiny):
    manifest = json.loads((tiny / "dataset.json").read_text())
    (tiny / "dataset.json").write_text(json.dumps({**manifest, "guide_version": "0.1-draft"}))
    with pytest.raises(lab.LabellingError, match="still a draft"):
        session_at(tiny, DAY0).record(t("t01"), SupportLabel.supported)
    assert not (tiny / "labels").exists()
    # With the override the record is written and carries the draft version, so it can be found.
    session_at(tiny, DAY0, **{lab.ALLOW_DRAFT_ENV: "1"}).record(t("t01"), SupportLabel.supported)
    assert support_records(tiny)[0].guide_version == "0.1-draft"


def test_labeller_id_comes_from_the_environment_and_is_never_guessed():
    assert lab.labeler_from_env({lab.LABELER_ENV: " expert-1 "}) == "expert-1"
    with pytest.raises(lab.LabellingError, match="No labeller id"):
        lab.labeler_from_env({})
    with pytest.raises(lab.LabellingError, match="spaces"):
        lab.labeler_from_env({lab.LABELER_ENV: "two words"})


# ---- saving, resuming, progress ------------------------------------------------------------


def test_each_answer_appends_one_line_and_reopening_resumes(tiny):
    deck = lab.load_support_deck(tiny)
    order = deck.targets()
    assert lab.next_unlabelled(order, lab.first_pass_done([])) == 0

    s = session_at(tiny, DAY0)
    s.record(t("t01"), SupportLabel.supported)
    path = lab.labels_path(tiny, "support")
    first_line = path.read_text()
    s.record(t("t02"), SupportLabel.partial, reason=ErrorReason.wrong_number)
    s.record(t("t03"), SupportLabel.invalid_citation, reason=ErrorReason.quote_not_in_passage)

    text = path.read_text()
    assert text.startswith(first_line)  # the earlier line is byte-for-byte unchanged
    assert text.count("\n") == 3
    # "Reopening" = reading the file again with no memory of the session.
    done = lab.first_pass_done(support_records(tiny))
    assert lab.next_unlabelled(order, done) == 3  # 0-based: the fourth item, t04
    assert lab.progress(order, done, deck.batch_size).text() == (
        "3 of 10 labelled · batch 1: 3 of 5"
    )


def test_progress_counts_batch_one_separately():
    order = [t(i) for i in IDS]
    done = {t(i) for i in IDS[:7]}
    p = lab.progress(order, done, 5)
    assert (p.done, p.total, p.batch_done, p.batch_size) == (7, 10, 5, 5)
    assert lab.next_unlabelled(order, {t(i) for i in IDS}) is None


def test_incomplete_answers_are_refused_in_plain_words(tiny):
    s = session_at(tiny, DAY0)
    with pytest.raises(lab.LabellingError, match="needs an error reason"):
        s.record(t("t01"), SupportLabel.partial)
    with pytest.raises(lab.LabellingError, match="'other' needs a note"):
        s.record(t("t01"), SupportLabel.unsupported, reason=ErrorReason.other, note="   ")
    with pytest.raises(lab.LabellingError, match="must not carry an error reason"):
        s.record(t("t01"), SupportLabel.supported, reason=ErrorReason.negation)
    assert not (tiny / "labels").exists()  # three refusals, nothing written
    s.record(t("t01"), SupportLabel.unsupported, reason=ErrorReason.other, note="unit missing")
    assert support_records(tiny)[0].note == "unit missing"


def test_a_key_pressed_twice_does_not_write_a_second_label(tiny):
    s = session_at(tiny, DAY0)
    s.record(t("t01"), SupportLabel.supported)
    with pytest.raises(lab.LabellingError, match="contradict itself"):
        s.record(t("t01"), SupportLabel.supported)
    assert len(support_records(tiny)) == 1


def test_undo_appends_a_correction_and_deletes_nothing(tiny):
    s = session_at(tiny, DAY0)
    s.record(t("t01"), SupportLabel.supported)
    wrong = s.record(t("t02"), SupportLabel.supported)
    assert lab.last_undoable(support_records(tiny), "tester").record_id == wrong.record_id
    assert lab.last_undoable(support_records(tiny), "someone-else") is None

    fixed = s.record(
        t("t02"),
        SupportLabel.unsupported,
        reason=ErrorReason.negation,
        supersedes=wrong.record_id,
    )
    records = support_records(tiny)
    assert [r.record_id for r in records][:2] == [records[0].record_id, wrong.record_id]
    assert len(records) == 3 and records[2].supersedes == wrong.record_id
    assert resolve(records)[t("t02")].value == "unsupported"
    # The correction is now the newest live line, so it is what a second undo would correct.
    assert lab.last_undoable(records, "tester").record_id == fixed.record_id


# ---- retest and adjudication -----------------------------------------------------------------


def smallest_hash(ids: list[str]) -> str:
    """The retest rule written out longhand, independent of the code under test."""

    def digest(i: str) -> str:
        return hashlib.sha256(f"labelling/retest/1:retest:support/{i}".encode()).hexdigest()

    return min(ids, key=digest)


def test_retest_sample_is_one_in_every_five_of_the_order():
    order = [t(i) for i in IDS]
    expected = {t(smallest_hash(IDS[:5])), t(smallest_hash(IDS[5:]))}
    assert lab.retest_sample(order) == expected
    # Two more items do not make a full group of five: still two, and the same two.
    assert lab.retest_sample([*order, t("t11"), t("t12")]) == expected
    assert lab.retest_sample(order[:4]) == set()
    assert len(lab.retest_sample([t(f"x{n}") for n in range(200)])) == 40  # 20% of 200


def test_retest_waits_seven_days_and_hides_nothing_in_the_file(tiny):
    order = lab.load_support_deck(tiny).targets()
    s = session_at(tiny, DAY0)
    for item_id in IDS:
        s.record(t(item_id), SupportLabel.supported)
    records = support_records(tiny)
    sample = lab.retest_sample(order)

    early = lab.retest_queue(order, records, DAY0 + timedelta(days=6, hours=23))
    assert (early.due, early.waiting, early.done, early.sample_size) == ((), 2, 0, 2)
    assert early.next_due_at == DAY0 + timedelta(days=7)

    on_time = lab.retest_queue(order, records, DAY0 + timedelta(days=7))
    assert set(on_time.due) == sample and on_time.waiting == 0

    # Retest one of them eight days later; it leaves the queue.
    first_due = on_time.due[0]
    session_at(tiny, DAY0 + timedelta(days=8)).record(
        first_due, SupportLabel.supported, label_pass=LabelPass.retest
    )
    later = lab.retest_queue(order, support_records(tiny), DAY0 + timedelta(days=8))
    assert (len(later.due), later.done) == (1, 1)


def test_a_first_label_corrected_yesterday_is_not_retested_today(tiny):
    order = lab.load_support_deck(tiny).targets()
    target = sorted(lab.retest_sample(order))[0]
    old = session_at(tiny, DAY0).record(target, SupportLabel.supported)
    session_at(tiny, DAY0 + timedelta(days=9)).record(
        target, SupportLabel.partial, reason=ErrorReason.wrong_number, supersedes=old.record_id
    )
    queue = lab.retest_queue(order, support_records(tiny), DAY0 + timedelta(days=10))
    assert queue.due == () and queue.waiting == 1
    assert queue.next_due_at == DAY0 + timedelta(days=16)


def test_disagreement_goes_to_adjudication_and_needs_a_note(tiny):
    order = lab.load_support_deck(tiny).targets()
    s = session_at(tiny, DAY0)
    s.record(t("t01"), SupportLabel.supported)
    later = session_at(tiny, DAY0 + timedelta(days=8))
    later.record(
        t("t01"),
        SupportLabel.partial,
        reason=ErrorReason.over_generalised,
        label_pass=LabelPass.retest,
    )
    open_cases = lab.disputed(order, support_records(tiny))
    assert [r.target for r in open_cases] == [t("t01")]
    assert lab.describe_answer(open_cases[0].first) == "supported, 2026-01-01"
    assert lab.describe_answer(open_cases[0].retest) == "partial (over_generalised), 2026-01-09"

    with pytest.raises(lab.LabellingError, match="adjudication needs a note"):
        later.record(t("t01"), SupportLabel.supported, label_pass=LabelPass.adjudication)
    later.record(
        t("t01"), SupportLabel.supported, label_pass=LabelPass.adjudication, note="range matches"
    )
    records = support_records(tiny)
    assert lab.disputed(order, records) == []
    assert resolve(records)[t("t01")].status is LabelStatus.expert_adjudicated


# ---- relevance -----------------------------------------------------------------------------


def add_relevance(folder: Path, question_text: str = "Which temperature is disclosed?") -> None:
    docs = [
        CorpusDocument(
            doc_id=d,
            title=f"Title of {d}",
            passages=(CorpusPassage(passage_id=f"{d}:[0001]", text=f"Text of {d} at 80 C."),),
        )
        for d in ("D1", "D2", "D3")
    ]
    write_jsonl(folder / "corpus.jsonl.gz", docs)
    fact = RequiredFact(
        fact_id="f1",
        statement="80 C",
        evidence=(Evidence(doc_id="D1", passage_id="D1:[0001]", quote="at 80 C"),),
    )
    question = QuestionItem(
        item_id="q1", question=question_text, corpus_id="tiny", required_facts=(fact,)
    )
    write_jsonl(folder / "questions.jsonl", [question])


def add_pool(folder: Path, built_for: str = "Which temperature is disclosed?") -> None:
    entries = [
        PoolEntry(
            question_id="q1", doc_id=d, nominations=(Nomination(retriever="SECRET-BM25", rank=n),)
        )
        for n, d in enumerate(("D1", "D2", "D3"), start=1)
    ]
    write_jsonl(folder / "pools" / "q1.jsonl", entries)
    tag = {"pools": {"q1": {"question_sha256": hashlib.sha256(built_for.encode()).hexdigest()}}}
    (folder / "pools" / "index.json").write_text(json.dumps(tag))


def test_relevance_needs_frozen_questions_and_a_pool(tiny):
    assert "no frozen questions" in lab.load_relevance_deck(tiny).problems[0]
    add_relevance(tiny)
    deck = lab.load_relevance_deck(tiny)
    assert deck.order == () and "no pool has been built" in deck.problems[0]


def test_real_dataset_has_nothing_to_grade_because_questions_are_drafts():
    deck = lab.load_relevance_deck(DATASET)
    assert deck.order == ()
    assert "no frozen questions" in deck.problems[0]


def test_relevance_order_is_a_fixed_shuffle_and_the_view_is_blind(tiny):
    add_relevance(tiny)
    add_pool(tiny)
    deck = lab.load_relevance_deck(tiny)

    def digest(d: str) -> str:  # the order rule, longhand
        return hashlib.sha256(f"labelling/relevance-order/1:q1:{d}".encode()).hexdigest()

    assert deck.order == tuple(("q1", d) for d in sorted(("D1", "D2", "D3"), key=digest))
    assert deck.problems == ()

    qid, doc_id = deck.order[0]
    payload = asdict(lab.relevance_view(deck.questions[qid], deck.docs[doc_id], 1, 3))
    assert set(payload) == {"position", "total", "question", "doc_id", "title", "passages"}
    assert payload["passages"] == (("[0001]", f"Text of {doc_id} at 80 C."),)
    assert "SECRET-BM25" not in json.dumps(payload)
    assert not keys_inside(payload) & FORBIDDEN_KEYS

    s = session_at(tiny, DAY0)
    s.record(("relevance", qid, doc_id), 2)
    with pytest.raises(lab.LabellingError):
        s.record(("relevance", qid, deck.order[1][1]), 3)  # only 0, 1, 2 exist
    saved = read_jsonl(lab.labels_path(tiny, "relevance"), RelevanceLabelRecord)
    assert [(r.question_id, r.doc_id, r.grade) for r in saved] == [("q1", doc_id, 2)]


def test_an_edited_question_makes_its_pool_stale(tiny):
    add_relevance(tiny, question_text="Which pressure is disclosed?")
    add_pool(tiny, built_for="Which temperature is disclosed?")
    deck = lab.load_relevance_deck(tiny)
    assert deck.order == ()
    assert "stale" in deck.problems[0]


# ---- the real page, driven without a browser ---------------------------------------------


def run_page(monkeypatch, folder: Path, **env) -> AppTest:
    monkeypatch.setenv("EVALBENCH_DATASET", str(folder))
    monkeypatch.setenv(lab.LABELER_ENV, "tester")
    monkeypatch.delenv(lab.ALLOW_DRAFT_ENV, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return AppTest.from_file(PAGE, default_timeout=30).run()


def test_page_refuses_a_draft_guide_and_shows_no_item(monkeypatch, tmp_path):
    folder = tmp_path / "copy"
    (folder / "sampling").mkdir(parents=True)
    for rel in ("dataset.json", "support_items.jsonl", "sampling/support_draw.json"):
        (folder / rel).write_bytes((DATASET / rel).read_bytes())
    # The real guide is final, so put this COPY back to a draft version to test the refusal.
    manifest = json.loads((folder / "dataset.json").read_text(encoding="utf-8"))
    manifest["guide_version"] = "9.9-draft"
    (folder / "dataset.json").write_text(json.dumps(manifest), encoding="utf-8")
    at = run_page(monkeypatch, folder)
    assert not at.exception
    assert "still a draft" in at.error[0].value
    assert [b.label for b in at.button] == []  # no way to answer, and no item on screen
    assert not (folder / "labels").exists()


def test_page_saves_on_each_key_and_a_new_session_resumes(monkeypatch, tiny):
    at = run_page(monkeypatch, tiny)
    assert not at.exception
    assert [b.label for b in at.button][:4] == [
        "supported",
        "partial",
        "unsupported",
        "invalid_citation",
    ]
    at.button(key="label-supported-support-first-1").click().run()
    assert len(support_records(tiny)) == 1  # saved by that one press

    # A non-supported label opens the reason step and is NOT saved until the reason is chosen.
    at.button(key="label-partial-support-first-2").click().run()
    assert len(support_records(tiny)) == 1
    at.button(key="reason-wrong_number-support-first-2").click().run()
    records = support_records(tiny)
    assert [(r.item_id, r.label.value, r.reason) for r in records] == [
        ("t01", "supported", None),
        ("t02", "partial", ErrorReason.wrong_number),
    ]

    # A brand-new page (as after closing the browser) starts at the third item.
    fresh = run_page(monkeypatch, tiny)
    assert any("item 3 of 10" in c.value for c in fresh.caption)
    assert any("Nothing exists at the cited address" in m.value for m in fresh.markdown)

    # Undo, then answer again: a third line that names the second, nothing removed.
    fresh.button(key="undo").click().run()
    assert "Correcting your last answer" in fresh.warning[0].value
    fresh.button(key="label-supported-support-first-2").click().run()
    records = support_records(tiny)
    assert len(records) == 3 and records[2].supersedes == records[1].record_id
    assert resolve(records)[t("t02")].value == "supported"


def test_no_draft_or_demo_label_is_in_the_real_dataset():
    # Real expert labels will appear here one day. Until the guide is final none may exist,
    # and a record stamped with a draft guide version must never be in this folder.
    for name, model in (
        ("support.jsonl", SupportLabelRecord),
        ("relevance.jsonl", RelevanceLabelRecord),
    ):
        path = DATASET / "labels" / name
        if path.is_file():
            assert all(not r.guide_version.endswith("-draft") for r in read_jsonl(path, model))
