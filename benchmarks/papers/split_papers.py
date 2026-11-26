"""Split the papers of `datasets/papers-mini-v0` into a development half and a held-out half.

    .venv/bin/python benchmarks/papers/split_papers.py            # write the split, pin it
    .venv/bin/python benchmarks/papers/split_papers.py --check    # is the file what the rule gives?
    .venv/bin/python benchmarks/papers/split_papers.py --repin    # only refresh dataset.json

WHY A SPLIT. A rule for the checker that is shaped on some items and then scored on the same
items shows nothing: the rule has seen the answers. So the papers are cut in two BEFORE anybody
looks at a result. A rule is shaped on the development half. The held-out half is scored once,
when the rule is finished.

THE RULE, in words: sort the fifteen document ids as plain text. Number them 0, 1, 2, ... in
that order. The even places (0, 2, 4, ...) are development, the odd places are held out.

WHY THIS RULE. It does not look at any item, any statement or any checker result. It needs no
random number, so it gives the same answer on every machine. And nobody chose which paper goes
where: the arXiv id decides.

The split is by PAPER, never by item. Two items made from one paper share its vocabulary, its
names and its parsing faults; putting one in each half would let the rule learn the held-out
half through the back door.

The file this writes is pinned in `dataset.json` like every other file of the dataset. The
items, the corpus and the dataset version do not change.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evalbench.io import file_entry, load_manifest, read_jsonl, save_manifest
from evalbench.schema import DatasetManifest, SupportItem

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "datasets" / "papers-mini-v0"
SPLIT = "sampling/dev_papers_1.json"
RULE = (
    "Sort the document ids as plain text and number them from 0. The even places are "
    "development, the odd places are held out. Nothing about an item, a statement or a checker "
    "result is read. The split is by paper: every item of a development paper is development "
    "data, every item of a held-out paper is held out."
)
WHY = (
    "Checker version 5 (a rule for swapped names and swapped units) is shaped on the "
    "development papers only and scored once on the held-out papers. This file was committed "
    "before any held-out item was examined."
)


def split(doc_ids: list[str]) -> tuple[list[str], list[str]]:
    """The two halves, each in sorted order. `doc_ids` may come in any order, with repeats."""
    ordered = sorted(set(doc_ids))
    # ordered[0::2] means: start at place 0, take every second one. [1::2] starts at place 1.
    return ordered[0::2], ordered[1::2]


def wanted() -> dict:
    items = read_jsonl(DATASET / "support_items.jsonl", SupportItem)
    dev, held = split([i.doc_id for i in items])
    return {
        "schema": "dev-papers/1",
        "name": "dev_papers_1",
        "date": "2026-11-26",
        "why": WHY,
        "rule": RULE,
        "written_by": "benchmarks/papers/split_papers.py",
        "dev_doc_ids": dev,
        "held_out_doc_ids": held,
    }


def repin() -> None:
    """Refresh the checksums in `dataset.json` for every file now in the folder.

    The same three calls `build_dataset.py` ends with. Needed after the split file is written,
    and after a hand-written file of the dataset (README.md) is edited: `evalbench validate`
    compares each file with the checksum recorded here.
    """
    old = load_manifest(DATASET)
    files = {
        p.relative_to(DATASET).as_posix(): file_entry(p)
        for p in sorted(DATASET.rglob("*"))
        if p.is_file() and p.name != "dataset.json"
    }
    save_manifest(DATASET, DatasetManifest(**{**old.model_dump(), "files": files}))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="compare the file with the rule")
    parser.add_argument("--repin", action="store_true", help="only refresh dataset.json")
    args = parser.parse_args()
    path = DATASET / SPLIT
    text = json.dumps(wanted(), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        same = path.is_file() and path.read_text(encoding="utf-8") == text
        print(f"{SPLIT}: {'is what the rule gives' if same else 'DIFFERS from the rule'}")
        return 0 if same else 1
    if not args.repin:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        made = json.loads(text)
        print(f"development papers: {len(made['dev_doc_ids'])}")
        print(f"held-out papers:    {len(made['held_out_doc_ids'])}")
    repin()
    print("dataset.json refreshed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
