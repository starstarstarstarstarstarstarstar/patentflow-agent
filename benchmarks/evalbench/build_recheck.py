"""Write the fixed list of items for a same-day second look ("recheck 1").

Why it exists: in the first pass of batch 1 the labeller answered fast and missed faults that
only careful reading finds (docs/evalbench/LABEL-LOG.md). A recheck shows a short, fixed list
of already-labelled items again, blind, and each new answer is saved as a correction of the
earlier one. It is NOT the consistency retest (seven days later, one item in five): that rule
is untouched.

The rule, in the order it is applied:

1. Start from the items of batch 1 that the labeller has labelled. "The label" means the
   labeller's first-pass label as it stood BEFORE any recheck: records whose note starts with
   "recheck:" are left out, so running this script again after the recheck gives the same list.
2. Leave out the 16 items labelled after discussion with an AI (`EXCLUDED` below).
3. Group (a): every remaining item whose label differs from the support verdict of the system
   under test (the `patentflow` adapter's `judge_support`) AS IT WAS ON THE DAY: checker
   version 3. The checker has changed since; this script asks the frozen copy of version 3
   (`checker_versions.py`), so that it still rebuilds the list that was shown to the labeller.
4. Group (b): of the remaining items where label and verdict agree, the first `AGREE_TAKEN` in
   hash order (`evalbench.sampling.hash_order`, seed `PICK_SEED`). They are there so that being
   on the list does not say which way an item went.
5. Page order: all of (a) and (b) together, in hash order with the seed `ORDER_SEED`.

Blindness: the list file holds the order and nothing about groups. Which id is in which group
goes to a SEPARATE file that the labelling page never opens (the same split as
`support_draw.json` and `support_draw_strata.json`).

  .venv/bin/python benchmarks/evalbench/build_recheck.py           # write the two files
  .venv/bin/python benchmarks/evalbench/build_recheck.py --check   # write nothing, compare

This script sits outside the `evalbench` package because it runs PatentFlow's checker.
After writing, re-pin the manifest: `.venv/bin/python benchmarks/evalbench/build_corpus.py manifest`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evalbench import labelling as lab
from evalbench.io import read_jsonl
from evalbench.labels import resolve, value_of
from evalbench.sampling import hash_order
from evalbench.schema import LabelerKind, SupportItem, SupportLabelRecord

# The sibling module holds the frozen checker; reuse it, do not copy it.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import checker_versions  # noqa: E402  (must come after the sys.path line above)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = ROOT / "datasets" / "patent-chem-v1"

NAME = "recheck_1"
DATE = "2026-11-25"
LABELER = "expert-1"
ADAPTER = "patentflow"
# The checker version the adapter used on the day the list was made.
VERIFIER_VERSION = 3
AGREE_TAKEN = 7
PICK_SEED = "patent-chem-v1/recheck-1/pick"
ORDER_SEED = "patent-chem-v1/recheck-1/order"
STRATA_NAME = "sampling/recheck_1_strata.json"

# Labelled after the labeller asked an AI what to press (LABEL-LOG.md, section 1). A second
# look by the same person cannot make these independent, so they are not on the list.
EXCLUDED = (
    "con-E003",
    "con-E021",
    "con-E024",
    "con-E026",
    "con-E029",
    "con-E031",
    "con-E032",
    "con-E033",
    "con-E034",
    "con-E035",
    "con-E036",
    "con-E039",
    "sys-1ce75a6200ef",
    "sys-484dc4041dea",
    "sys-7435bac96441",
    "sys-3ad01ac67860",
)

RULE = (
    "Start from the items of batch 1 that the labeller has labelled. The label used is the "
    "labeller's first-pass label as it stood before any recheck (records whose note starts "
    "with 'recheck:' are left out).",
    "Leave out the items listed under 'excluded': they were labelled after discussion with an AI.",
    "Take every remaining item whose label differs from the support verdict of the system "
    "under test (adapter 'patentflow', judge_support).",
    f"Add {AGREE_TAKEN} of the remaining items where label and verdict agree: sort their ids by "
    "sha256('<pick_seed>:pick:<item id>') and take them from the top.",
    "Page order: sort all chosen ids by sha256('<order_seed>:order:<item id>').",
    "Which id came in under which rule is not in this file. It is in a separate file that the "
    "labelling page never opens.",
)


def labels_before_recheck(records: list[SupportLabelRecord], labeler_id: str) -> dict[str, str]:
    """item id -> the labeller's live first-pass label, with every recheck record left out."""
    kept = [r for r in records if not lab.is_recheck(r)]
    kept_ids = {r.record_id for r in kept}
    for r in kept:
        if r.supersedes and r.supersedes not in kept_ids:
            raise SystemExit(
                f"{r.record_id} replaces a recheck record but is not marked as a recheck itself; "
                "the label before the recheck cannot be worked out"
            )
    out: dict[str, str] = {}
    for target, resolved in resolve(kept).items():
        first = resolved.first
        if first is None or first.labeler_kind is not LabelerKind.expert:
            continue
        if first.labeler_id == labeler_id:
            out[target[1]] = value_of(first)
    return out


def build(dataset: Path) -> tuple[dict, dict]:
    """The list file and the group file, as two dictionaries. Reads only; writes nothing."""
    deck = lab.load_support_deck(dataset)
    batch_1 = deck.order[: deck.batch_size]
    records = lab.load_records(lab.labels_path(dataset, "support"), SupportLabelRecord)
    label = labels_before_recheck(records, LABELER)

    unknown = sorted(set(EXCLUDED) - set(batch_1))
    if unknown:
        raise SystemExit(f"excluded ids that are not in batch 1: {unknown}")
    remaining = [i for i in batch_1 if i in label and i not in EXCLUDED]

    checker = checker_versions.frozen(VERIFIER_VERSION)
    items = {i.item_id: i for i in read_jsonl(dataset / "support_items.jsonl", SupportItem)}
    verdict = {i: checker_versions.judge(checker, items[i]).status.value for i in remaining}

    differs = [i for i in remaining if label[i] != verdict[i]]
    agrees = [i for i in remaining if label[i] == verdict[i]]
    picked = hash_order(agrees, PICK_SEED, "pick")[:AGREE_TAKEN]
    order = hash_order([*differs, *picked], ORDER_SEED, "order")

    listing = {
        "schema": "recheck-list/1",
        "name": NAME,
        "date": DATE,
        "labeler_id": LABELER,
        "what": (
            "A fixed list of already-labelled support items the labeller looks at a second time, "
            "blind, on the same day. Each new answer is saved as a correction of the earlier "
            "record. This is not the seven-day consistency retest."
        ),
        "rule": list(RULE),
        "pick_seed": PICK_SEED,
        "order_seed": ORDER_SEED,
        "excluded": list(EXCLUDED),
        "size": len(order),
        "order": order,
    }
    groups = {
        "schema": "recheck-groups/1",
        "name": NAME,
        "note": (
            "Why each item is on the recheck list. Kept out of sampling/recheck_1.json so that "
            "the list cannot be read as an answer sheet. The labelling page never opens this file."
        ),
        "adapter": ADAPTER,
        "counts": {
            "labelled_in_batch_1": sum(1 for i in batch_1 if i in label),
            "excluded": len(EXCLUDED),
            "remaining": len(remaining),
            "label_differs_from_verdict": len(differs),
            "label_agrees_with_verdict_available": len(agrees),
            "label_agrees_with_verdict_taken": len(picked),
            "list_size": len(order),
        },
        "groups": {
            **{i: "label_differs_from_verdict" for i in sorted(differs)},
            **{i: "label_agrees_with_verdict" for i in sorted(picked)},
        },
    }
    return listing, groups


def as_text(payload: dict) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument(
        "--check", action="store_true", help="write nothing; compare with the files"
    )
    args = parser.parse_args(argv)

    listing, groups = build(args.dataset)
    wanted = {lab.RECHECK_LIST_FILE: as_text(listing), STRATA_NAME: as_text(groups)}
    counts = groups["counts"]
    print(
        f"(a) label differs from verdict: {counts['label_differs_from_verdict']} · "
        f"(b) agreeing items taken: {counts['label_agrees_with_verdict_taken']} of "
        f"{counts['label_agrees_with_verdict_available']} · list: {counts['list_size']}"
    )
    if args.check:
        stale = [
            rel
            for rel, text in wanted.items()
            if not (args.dataset / rel).is_file()
            or (args.dataset / rel).read_text(encoding="utf-8") != text
        ]
        print("check:", "files match" if not stale else f"DIFFERENT: {', '.join(stale)}")
        return 1 if stale else 0
    for rel, text in wanted.items():
        (args.dataset / rel).write_text(text, encoding="utf-8")
        print("wrote", rel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
