"""A reason must belong to its label: the rule, and what `evalbench validate` does with it.

    label              reasons that belong to it
    supported          none
    partial            every reason except quote_not_in_passage
    unsupported        every reason except quote_not_in_passage
    invalid_citation   quote_not_in_passage, and nothing else

NEW records that break the rule are a PROBLEM (validate fails). Records made before the rule
(2026-11-26 06:00 UTC) are listed in one NOTE and left as they are: the label file is
append-only, and what the labeller pressed that day is a fact. Everything here works on temp
copies; the real label file is only read.
"""

import hashlib
import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from evalbench_dummy import add_expert_labels, build_tiny_dataset, support_label

from evalbench import cli
from evalbench.io import append_jsonl
from evalbench.runner import REASON_RULE_SINCE, validate
from evalbench.schema import ErrorReason, SupportLabel, reason_mismatch

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-chem-v1"
REAL_LABELS = REAL / "labels" / "support.jsonl"
ONLY = ErrorReason.quote_not_in_passage


def test_rule_by_hand_for_every_pair():
    for label in SupportLabel:
        assert reason_mismatch(label, None) is None  # no reason given: nothing to check here
    for reason in ErrorReason:
        fits_invalid = reason_mismatch(SupportLabel.invalid_citation, reason) is None
        assert fits_invalid == (reason is ONLY)
        for label in (SupportLabel.partial, SupportLabel.unsupported):
            assert (reason_mismatch(label, reason) is None) == (reason is not ONLY)
    said = reason_mismatch(SupportLabel.invalid_citation, ErrorReason.over_generalised)
    assert "takes the reason 'quote_not_in_passage' only" in said


def new_label(record_id, item, label, reason, *, after_rule: bool):
    """A made-up expert record dated just before or just after the rule came into force."""
    when = REASON_RULE_SINCE + (timedelta(minutes=1) if after_rule else -timedelta(minutes=1))
    return support_label(record_id, item, label, reason).model_copy(update={"created_at": when})


@pytest.fixture
def tiny(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    add_expert_labels(folder)  # s1..s5, all pairs fit
    return folder


def test_an_old_mismatched_record_is_a_note_not_a_problem(tiny):
    before = validate(tiny)
    assert before.ok and not any("does not belong" in n for n in before.notes)
    record = new_label("old-1", "s6", "partial", "quote_not_in_passage", after_rule=False)
    append_jsonl(tiny / "labels" / "support.jsonl", record)
    report = validate(tiny)
    assert report.ok, report.problems
    note = next(n for n in report.notes if "does not belong" in n)
    assert "1 records made before" in note and "s6 partial + quote_not_in_passage" in note


def test_a_new_mismatched_record_is_a_problem_and_validate_exits_1(tiny, capsys):
    record = new_label("new-1", "s6", "invalid_citation", "wrong_number", after_rule=True)
    append_jsonl(tiny / "labels" / "support.jsonl", record)
    report = validate(tiny)
    assert not report.ok
    (problem,) = report.problems
    assert "record new-1 (item s6)" in problem
    assert "takes the reason 'quote_not_in_passage' only, not 'wrong_number'" in problem
    assert cli.main(["validate", "--dataset", str(tiny), "--recorded-dir", str(tiny)]) == 1
    assert "PROBLEM  labels/support.jsonl: record new-1" in capsys.readouterr().out


def test_a_new_record_whose_pair_fits_is_no_problem(tiny):
    record = new_label("new-2", "s6", "invalid_citation", "quote_not_in_passage", after_rule=True)
    append_jsonl(tiny / "labels" / "support.jsonl", record)
    assert validate(tiny).ok


def test_real_dataset_lists_its_old_pairs_as_one_note_and_still_validates(tmp_path):
    """On a COPY of the real dataset. LABEL-LOG.md names the four items; five records."""
    digest = hashlib.sha256(REAL_LABELS.read_bytes()).hexdigest()
    copy = Path(shutil.copytree(REAL, tmp_path / "copy"))
    report = validate(copy)
    assert report.ok, report.problems
    (note,) = [n for n in report.notes if "does not belong" in n]
    assert note.startswith("labels/support.jsonl: 5 records made before")
    for item in ("con-E038", "sys-14cf794a7734", "sys-0ac5b1c26efc", "sys-256602db1132"):
        assert item in note

    # One more line of the same kind, made AFTER the rule, in the copy only: now it fails.
    bad = new_label("new-3", "con-E001", "unsupported", "quote_not_in_passage", after_rule=True)
    bad = bad.model_copy(update={"supersedes": None, "labeler_id": "someone-else"})
    path = copy / "labels" / "support.jsonl"
    path.write_text(
        "".join(line + "\n" for line in path.read_text().splitlines() if "con-E001" not in line)
    )
    append_jsonl(path, bad)
    after = validate(copy)
    assert [p for p in after.problems if "record new-3 (item con-E001)" in p]
    assert hashlib.sha256(REAL_LABELS.read_bytes()).hexdigest() == digest, "real file untouched"
