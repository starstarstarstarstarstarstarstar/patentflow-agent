"""The development / held-out split of the papers dataset, and the script that counts on it.

What these tests protect is a method, not a number: a rule for the checker is shaped on the
development papers and scored ONCE on the held-out papers (docs/evalbench/CHECKER-V5.md).
That only means something if the split cannot drift and the script cannot be used to peek.

No test here runs the live checker on a held-out item. The held-out figures are read from the
record file that the one scoring wrote.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from evalbench.io import read_jsonl
from evalbench.schema import SupportItem

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "datasets" / "papers-mini-v0"
SCRIPTS = ROOT / "benchmarks" / "papers"


def load_script(name: str):
    """A file of `benchmarks/papers/`, loaded from its path (the folder is not a package)."""
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def split_file() -> dict:
    return json.loads((DATASET / "sampling" / "dev_papers_1.json").read_text(encoding="utf-8"))


def test_the_split_file_is_exactly_what_the_rule_gives():
    assert split_file() == load_script("split_papers").wanted()


def test_the_rule_reads_nothing_but_the_ids_and_alternates_them_in_sorted_order():
    split = load_script("split_papers").split
    # Given in any order, with a repeat: sorted first, then even places and odd places.
    assert split(["d", "b", "a", "c", "b", "e"]) == (["a", "c", "e"], ["b", "d"])


def test_every_paper_is_in_one_half_and_no_paper_is_in_both():
    made = split_file()
    dev, held = set(made["dev_doc_ids"]), set(made["held_out_doc_ids"])
    items = read_jsonl(DATASET / "support_items.jsonl", SupportItem)
    assert (len(dev), len(held)) == (8, 7)
    assert dev & held == set()
    assert dev | held == {i.doc_id for i in items}
    # By paper, never by item: the two items of a pair share a quote, so they share a paper.
    assert sum(i.doc_id in dev for i in items) == 134
    assert sum(i.doc_id in held for i in items) == 116


def test_the_development_half_counts_are_the_ones_in_the_write_up():
    # A change detector on the half that may be looked at. By construction, not accuracy.
    score = load_script("score_split")
    halves, kind = score.load()
    before = score.count(score.checker_versions.frozen(4), halves["dev"], kind)
    after = score.count(score.live_checker, halves["dev"], kind)

    def row(counts: dict, fault: str) -> tuple[int, int]:
        return counts["by_fault_kind"][fault]["rejected"], counts["by_fault_kind"][fault]["total"]

    assert (before["clean_passed"], before["clean_total"]) == (67, 67)
    assert (row(before, "unit"), row(before, "entity")) == ((0, 7), (0, 16))
    assert (after["clean_passed"], after["clean_total"]) == (67, 67)
    assert (row(after, "unit"), row(after, "entity")) == ((7, 7), (16, 16))
    # The rule may not cost anything on the kinds that were caught before.
    for fault in ("number", "negation", "added_condition"):
        assert row(after, fault) == row(before, fault), fault


def test_the_held_out_record_says_what_the_write_up_says():
    record = json.loads((SCRIPTS / "results" / "held_out_v5.json").read_text(encoding="utf-8"))
    counts = record["counts"]
    assert record["verifier_version"] == 5
    assert (counts["clean_passed"], counts["clean_total"]) == (58, 58)
    assert counts["by_fault_kind"]["unit"]["rejected"] == 6
    assert counts["by_fault_kind"]["unit"]["total"] == 6
    assert counts["by_fault_kind"]["entity"]["rejected"] == 12
    assert counts["by_fault_kind"]["entity"]["total"] == 12
    assert "same planting script" in record["limits"]


@pytest.mark.parametrize(
    "arguments",
    [
        ["--checker", "live", "--half", "held"],  # no --once
        ["--checker", "live", "--half", "both"],
        ["--checker", "live", "--half", "held", "--once", "--show"],
        ["--checker", "4", "--half", "held", "--show"],  # items of the held-out half
        ["--checker", "4", "--show"],
    ],
)
def test_the_script_will_not_print_a_held_out_item_or_score_that_half_casually(
    arguments, monkeypatch, capsys
):
    score = load_script("score_split")
    monkeypatch.setattr(sys, "argv", ["score_split.py", *arguments])
    assert score.main() == 1
    printed = capsys.readouterr().out
    assert "statement:" not in printed and "quote:" not in printed


def test_a_second_scoring_of_the_held_out_half_is_refused(monkeypatch, capsys):
    # Checked first, so that this test can never be the thing that scores the held-out half:
    # without the record the script would go ahead.
    from prooflayer.verify.rules import VERIFIER_VERSION

    assert (SCRIPTS / "results" / f"held_out_v{VERIFIER_VERSION}.json").is_file()
    score = load_script("score_split")
    monkeypatch.setattr(
        sys, "argv", ["score_split.py", "--checker", "live", "--half", "held", "--once"]
    )
    assert score.main() == 1
    assert "already scored" in capsys.readouterr().out
