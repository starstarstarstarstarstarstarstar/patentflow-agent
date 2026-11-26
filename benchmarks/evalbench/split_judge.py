"""Write the development / held-out split for version 2 of the support judge, and pin it.

    .venv/bin/python benchmarks/evalbench/split_judge.py            # write the split, pin it
    .venv/bin/python benchmarks/evalbench/split_judge.py --check    # is the file what the rule gives?

The rule is in `src/evalbench/judge_split.py`, in words, with the reason for each step.

WHAT THIS SCRIPT READS, and what it does not. From `support_items.jsonl` it takes the item id,
the document id and the kind of each item. From `labels/support.jsonl` it takes WHICH items
have an expert label, never the label. From `docs/evalbench/label-log-facts.json` it takes
which items were AI-led, clean or planted, to print how many of each land in each half. It
opens no statement, no quote, no passage, no label and no judge answer.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evalbench.io import file_entry, load_manifest, save_manifest
from evalbench.judge_split import (
    RULE,
    SPLIT_FILE,
    SPLIT_SCHEMA,
    WHY,
    LabelledItem,
    split_documents,
)
from evalbench.schema import DatasetManifest

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "datasets" / "patent-chem-v1"
FACTS = ROOT / "docs" / "evalbench" / "label-log-facts.json"
# Folders of the dataset that the manifest does not pin (the same two as `build_corpus.py`).
UNPINNED_DIRS = ("labels", "drafts")


def _labelled_items(dataset: Path) -> list[LabelledItem]:
    """Id, document and kind of every item that has an expert label. Nothing else is kept."""
    with (dataset / "labels" / "support.jsonl").open(encoding="utf-8") as f:
        # Only the `item_id` of each label record is used: which items are labelled, not how.
        has_label = {json.loads(line)["item_id"] for line in f if line.strip()}
    out = []
    with (dataset / "support_items.jsonl").open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["item_id"] in has_label:
                out.append(LabelledItem(row["item_id"], row["doc_id"], row["origin"]["kind"]))
    return out


def wanted(dataset: Path = DATASET, facts_path: Path = FACTS) -> dict:
    labelled = _labelled_items(dataset)
    earlier = json.loads((dataset / "sampling" / "dev_docs_1.json").read_text(encoding="utf-8"))
    dev_docs, held_docs = split_documents(labelled, earlier["doc_ids"])
    facts = json.loads(facts_path.read_text(encoding="utf-8"))
    ai_led = set(facts["ai_led_items"])
    clean = set(facts["clean_items"])
    planted = set(facts["planted_fault_items"])

    def half(docs: list[str]) -> dict:
        mine = sorted((i for i in labelled if i.doc_id in set(docs)), key=lambda i: i.item_id)
        ids = [i.item_id for i in mine]
        return {
            "documents": len(docs),
            "items": len(ids),
            "constructed": sum(1 for i in mine if i.kind == "constructed"),
            "system_outputs": sum(1 for i in mine if i.kind == "system_output"),
            "ai_led": sum(1 for i in ids if i in ai_led),
            "not_ai_led": sum(1 for i in ids if i not in ai_led),
            "constructed_clean": sum(1 for i in ids if i in clean),
            "constructed_planted_fault": sum(1 for i in ids if i in planted),
            "item_ids": ids,
        }

    return {
        "schema": SPLIT_SCHEMA,
        "name": "judge_split_2",
        "date": "2026-11-26",
        "why": WHY,
        "rule": RULE,
        "written_by": "benchmarks/evalbench/split_judge.py",
        "dev_doc_ids": dev_docs,
        "held_out_doc_ids": held_docs,
        "development": half(dev_docs),
        "held_out": half(held_docs),
    }


def repin(dataset: Path = DATASET) -> None:
    """Refresh the checksums in `dataset.json` for every pinned file now in the folder.

    The same thing `build_corpus.py manifest` does: name, version, guide version and
    description are kept; only the list of files and their checksums is written again.
    """
    old = load_manifest(dataset)
    files = {}
    for path in sorted(dataset.rglob("*")):
        rel = path.relative_to(dataset)
        if not path.is_file() or rel.name == "dataset.json" or rel.parts[0] in UNPINNED_DIRS:
            continue
        files[rel.as_posix()] = file_entry(path)
    save_manifest(dataset, DatasetManifest(**{**old.model_dump(), "files": files}))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="compare the file with the rule")
    parser.add_argument("--repin", action="store_true", help="only refresh dataset.json")
    args = parser.parse_args(argv)
    path = DATASET / SPLIT_FILE
    made = wanted()
    text = json.dumps(made, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        same = path.is_file() and path.read_text(encoding="utf-8") == text
        print(f"{SPLIT_FILE}: {'is what the rule gives' if same else 'DIFFERS from the rule'}")
        return 0 if same else 1
    if not args.repin:
        path.write_text(text, encoding="utf-8")
        for name in ("development", "held_out"):
            h = made[name]
            print(
                f"{name}: {h['items']} items in {h['documents']} documents "
                f"({h['constructed']} constructed, {h['system_outputs']} system outputs; "
                f"{h['ai_led']} AI-led, {h['not_ai_led']} not; "
                f"{h['constructed_clean']} clean, {h['constructed_planted_fault']} planted)"
            )
    repin()
    print("dataset.json refreshed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
