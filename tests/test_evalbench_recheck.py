"""The recheck list of the real dataset: the rule, redone here, gives the committed files.

Reads the real label file; writes nothing anywhere.
"""

import hashlib
import importlib.util
import json
from pathlib import Path

from evalbench import labelling as lab
from evalbench.io import load_manifest
from evalbench.labels import resolve
from evalbench.schema import SupportLabelRecord

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "datasets" / "patent-chem-v1"
LIST = DATASET / "sampling" / "recheck_1.json"
GROUPS = DATASET / "sampling" / "recheck_1_strata.json"


def load_script():
    path = ROOT / "benchmarks" / "evalbench" / "build_recheck.py"
    spec = importlib.util.spec_from_file_location("build_recheck", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_list_is_what_the_rule_gives_today():
    script = load_script()
    listing, groups = script.build(DATASET)
    assert script.as_text(listing) == LIST.read_text(encoding="utf-8")
    assert script.as_text(groups) == GROUPS.read_text(encoding="utf-8")


def test_list_is_twenty_labelled_items_and_none_of_the_sixteen():
    script = load_script()
    listing = json.loads(LIST.read_text(encoding="utf-8"))
    groups = json.loads(GROUPS.read_text(encoding="utf-8"))
    order = listing["order"]
    assert len(order) == len(set(order)) == listing["size"] == 20
    assert len(script.EXCLUDED) == 16 and not set(order) & set(script.EXCLUDED)
    deck = lab.load_support_deck(DATASET)
    assert set(order) <= set(deck.order[: deck.batch_size])
    assert set(groups["groups"]) == set(order)
    by_group = sorted(groups["groups"].values())
    assert by_group.count("label_agrees_with_verdict") == script.AGREE_TAKEN == 7
    assert by_group.count("label_differs_from_verdict") == 13
    counts = groups["counts"]
    assert counts["remaining"] == counts["labelled_in_batch_1"] - counts["excluded"] == 44
    assert (
        counts["label_differs_from_verdict"] + counts["label_agrees_with_verdict_available"] == 44
    )


def test_the_order_is_the_hash_shuffle_written_out_longhand():
    listing = json.loads(LIST.read_text(encoding="utf-8"))
    groups = json.loads(GROUPS.read_text(encoding="utf-8"))["groups"]

    def digest(item_id: str) -> str:
        text = f"{listing['order_seed']}:order:{item_id}"
        return hashlib.sha256(text.encode()).hexdigest()

    assert listing["order"] == sorted(listing["order"], key=digest)
    # The shuffle does not sort the two groups apart: both occur in each half of the list.
    for half in (listing["order"][:10], listing["order"][10:]):
        assert len({groups[i] for i in half}) == 2


def test_the_list_file_cannot_be_read_as_an_answer_sheet():
    listing = json.loads(LIST.read_text(encoding="utf-8"))
    assert set(listing) == {
        "schema",
        "name",
        "date",
        "labeler_id",
        "what",
        "rule",
        "pick_seed",
        "order_seed",
        "excluded",
        "size",
        "order",
    }
    # Ids appear only as plain lists: nothing is attached to an id, and no count per group.
    assert all(isinstance(i, str) for i in listing["order"] + listing["excluded"])
    text = LIST.read_text(encoding="utf-8")
    for word in ("13", "label_differs", "label_agrees", "supported", "unsupported", "partial"):
        assert word not in text, word


def test_every_listed_item_has_a_first_pass_label_by_the_labeller():
    listing = json.loads(LIST.read_text(encoding="utf-8"))
    records = lab.load_records(lab.labels_path(DATASET, "support"), SupportLabelRecord)
    resolved = resolve(records)
    for item_id in listing["order"]:
        first = resolved[("support", item_id)].first
        assert first is not None and first.labeler_id == listing["labeler_id"]
    listed = lab.load_recheck_list(DATASET, lab.load_support_deck(DATASET))
    queue = lab.recheck_queue(listed, records, listing["labeler_id"])
    assert queue.total == 20 and queue.done + len(queue.pending) == 20


def test_both_files_are_pinned_in_the_manifest():
    files = load_manifest(DATASET).files
    assert "sampling/recheck_1.json" in files and "sampling/recheck_1_strata.json" in files
