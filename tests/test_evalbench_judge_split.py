"""The development / held-out split for version 2 of the support judge.

No test here reads a statement, a quote, a passage or a label. They check the rule on made-up
documents, and they check that the file in the dataset is what the rule gives.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from evalbench.judge_split import (
    DEVELOPMENT,
    HELD_OUT,
    SPLIT_FILE,
    LabelledItem,
    load_split,
    split_documents,
)

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-chem-v1"


def items(doc_id: str, kind: str, how_many: int) -> list[LabelledItem]:
    return [LabelledItem(f"{doc_id}-{n}", doc_id, kind) for n in range(how_many)]


def test_a_system_output_document_is_development_only_when_it_was_seen_before():
    labelled = items("S1", "system_output", 2) + items("S2", "system_output", 1)
    dev, held = split_documents(labelled, earlier_dev_docs=["S2", "not-in-the-data"])
    assert (dev, held) == (["S2"], ["S1"])


def test_constructed_documents_go_to_the_half_with_fewer_items_and_a_tie_is_held_out():
    # In text order: A (3 items), B (6), C (3), D (1).
    labelled = (
        items("A", "constructed", 3)
        + items("B", "constructed", 6)
        + items("C", "constructed", 3)
        + items("D", "constructed", 1)
    )
    dev, held = split_documents(labelled, earlier_dev_docs=[])
    # A: 0 against 0 is a tie, held out (held 3). B: development has fewer (dev 6).
    # C: held out has fewer (held 6). D: 6 against 6 is a tie, held out (held 7).
    assert (dev, held) == (["B"], ["A", "C", "D"])


def test_the_order_of_the_input_does_not_change_the_halves():
    labelled = items("B", "constructed", 6) + items("A", "constructed", 3)
    assert split_documents(labelled, []) == split_documents(list(reversed(labelled)), [])


def test_a_document_with_both_kinds_is_refused_not_guessed():
    labelled = items("X", "constructed", 1) + items("X", "system_output", 1)
    with pytest.raises(ValueError, match="both constructed items and system outputs"):
        split_documents(labelled, [])


def test_a_document_named_nowhere_counts_as_held_out():
    split = load_split(REAL)
    assert split.side_of_doc("a-document-nobody-listed") == HELD_OUT


# ---- the file in the real dataset


def test_no_document_is_on_both_sides_and_the_checker_documents_are_development():
    split = load_split(REAL)
    assert not split.dev_doc_ids & split.held_out_doc_ids
    earlier = json.loads((REAL / "sampling" / "dev_docs_1.json").read_text(encoding="utf-8"))
    assert set(earlier["doc_ids"]) <= split.dev_doc_ids
    assert all(split.side_of_doc(d) == DEVELOPMENT for d in earlier["doc_ids"])


def test_both_halves_hold_constructed_items_and_system_outputs_and_about_half_each():
    data = json.loads((REAL / SPLIT_FILE).read_text(encoding="utf-8"))
    dev, held = data["development"], data["held_out"]
    assert dev["items"] + held["items"] == 72
    assert abs(dev["items"] - held["items"]) <= 6
    for half in (dev, held):
        assert half["constructed"] > 0 and half["system_outputs"] > 0
        assert half["items"] == len(half["item_ids"]) == len(set(half["item_ids"]))
    assert not set(dev["item_ids"]) & set(held["item_ids"])


def test_the_split_file_is_what_the_rule_gives():
    # Loads the script the same way a person runs it, and compares its answer with the file.
    path = ROOT / "benchmarks" / "evalbench" / "split_judge.py"
    spec = importlib.util.spec_from_file_location("split_judge", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    wanted = json.dumps(module.wanted(), indent=2, ensure_ascii=False) + "\n"
    assert (REAL / SPLIT_FILE).read_text(encoding="utf-8") == wanted
