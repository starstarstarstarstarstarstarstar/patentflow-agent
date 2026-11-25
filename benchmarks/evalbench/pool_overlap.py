"""Describe what each retriever adds to the judging pools, on a THROW-AWAY copy of the dataset.

    .venv/bin/python benchmarks/evalbench/pool_overlap.py WORKDIR [--k 10] [--plans-from DIR]

What it does, in order:
1. copies the dataset to WORKDIR/ds (WORKDIR must be outside this repository);
2. in the COPY only, treats the draft questions as reviewed (removes the word DRAFT from their
   notes) and freezes them. The real drafts are not touched and stay unfrozen;
3. builds the pools in the copy with every retriever that can run on this machine;
4. prints, per question, how many documents each retriever nominated and how many of those
   only that retriever nominated.

The table DESCRIBES pools. It is not a performance result: nobody has judged whether any of
these documents is relevant, so "nominated alone" may mean "found what the others missed" or
"found noise". Do not copy it into the dataset or quote it as a score.

To let the plan stage write real search terms, load the local model first and run with
PATENTFLOW_LLM_BACKEND=openai_compatible (see the project notes); without a model the
`keyword_planned_terms` retriever is skipped and every pool is reported as partial.
`--plans-from DIR` copies plan files recorded earlier (DIR/<question id>.json) into the copy
instead, so the model need not be loaded again. A plan is used only if it was recorded for
exactly the question's present wording.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from evalbench.adapters import load_adapter
from evalbench.pools import (
    DRAFT_MARKER,
    DRAFT_QUESTIONS,
    build_pools,
    freeze_questions,
    load_pool,
    overlap,
    pin_files,
    read_index,
)

REPO = Path(__file__).resolve().parents[2]
REAL = REPO / "datasets" / "patent-chem-v1"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("workdir", type=Path)
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--plans-from", type=Path, help="folder of plan files recorded earlier")
    args = ap.parse_args(argv)

    work = args.workdir.resolve()
    if work == REPO or REPO in work.parents:
        # A frozen questions.jsonl or a pool inside the repository could be committed by
        # mistake and would then look like the owner's own decision.
        print("REFUSED: WORKDIR must be outside the repository")
        return 1
    folder = work / "ds"
    if folder.exists():
        print(f"REFUSED: {folder} already exists; give an empty WORKDIR")
        return 1
    shutil.copytree(REAL, folder)

    drafts = folder / DRAFT_QUESTIONS
    lines = [json.loads(line) for line in drafts.read_text(encoding="utf-8").splitlines() if line]
    for q in lines:
        q["notes"] = q["notes"].replace(DRAFT_MARKER, "Draft (treated as reviewed in this copy)")
    drafts.write_text("".join(json.dumps(q) + "\n" for q in lines), encoding="utf-8")
    code, said = freeze_questions(folder, confirm=True)
    if code != 0:
        print("\n".join(said))
        return 1

    if args.plans_from:
        plans = folder / "pools" / "plans"
        plans.mkdir(parents=True)
        copied = []
        for source in sorted(args.plans_from.glob("*.json")):
            shutil.copy(source, plans / source.name)
            copied.append(f"pools/plans/{source.name}")
        # Pinned like any other frozen file, or the validator would report them as strays.
        pin_files(folder, copied)

    adapter = load_adapter("patentflow")
    built = build_pools(folder, adapter, k=args.k)
    tagged = read_index(folder)["pools"]
    names = built.planned

    print(f"temp copy: {folder}   k = {args.k}   retrievers planned: {', '.join(names)}")
    for name, why in built.not_built.items():
        print(f"UNAVAILABLE {name}: {why}")
    print()
    print(
        "| question | pool | "
        + " | ".join(f"{n} (nominated / alone)" for n in names)
        + " | pool is |"
    )
    print("|---|---|" + "---|" * (len(names) + 1))
    totals = {n: [0, 0] for n in names}
    union_total = 0
    for qid in built.built:
        entries = load_pool(folder, qid)
        table = overlap(entries)
        union_total += len(entries)
        cells = []
        for n in names:
            if n in tagged[qid]["skipped"]:
                cells.append("skipped")
                continue
            row = table.get(n, {"nominated": 0, "alone": 0})
            totals[n][0] += row["nominated"]
            totals[n][1] += row["alone"]
            cells.append(f"{row['nominated']} / {row['alone']}")
        print(f"| {qid} | {len(entries)} | " + " | ".join(cells) + f" | {built.coverage[qid]} |")
    print(
        f"| all | {union_total} | "
        + " | ".join(f"{totals[n][0]} / {totals[n][1]}" for n in names)
        + " | |"
    )
    for qid, skipped in built.skipped.items():
        for name, why in skipped.items():
            print(f"SKIPPED {qid} {name}: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
