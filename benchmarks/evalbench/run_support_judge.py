"""Run the LLM judge over every support item of a dataset, with a local model.

    # 1. judge (can be stopped and started again; finished items are kept)
    EVALBENCH_LLM_BASE_URL=http://127.0.0.1:8611/v1 \
      .venv/bin/python benchmarks/evalbench/run_support_judge.py judge --workers 3
    # 2. copy the finished work file into the dataset (refuses while items are missing)
    .venv/bin/python benchmarks/evalbench/run_support_judge.py publish
    # 3. re-pin the manifest
    .venv/bin/python benchmarks/evalbench/build_corpus.py manifest

`--prompt-version 2` runs version 2 of the judge (`src/evalbench/judge_v2.py`) and publishes to
its own file; version 1 is the default and its published file is never touched. While
version 2 was being shaped it was run with `--half development`, which keeps only the
expert-labelled items of the development half BEFORE anything is read or sent to the model
(`sampling/judge_split_2.json`).

WHY two steps: every file inside the dataset folder is pinned by a checksum. A half-written
label file there would make `evalbench validate` fail for as long as the run lasts, so the run
writes to a work file under `var/` and the finished file is copied in once.

This script reads the items and the guide. It never opens `labels/` and never runs the checker:
the judge must not see a human label or the system's verdict.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

from evalbench.io import append_jsonl, load_manifest, read_jsonl
from evalbench.judge import run_judge
from evalbench.judge_split import SPLIT_FILE
from evalbench.judge_v2 import FROZEN_MODEL, run_judge_v2
from evalbench.llm import OpenAICompatibleClient
from evalbench.schema import SupportItem, SupportLabelRecord

DATASET = Path("datasets/patent-chem-v1")
# One work file, one failures file and one published file for each prompt version.
WORK = {
    1: Path("var/evalbench/judge/support_judge_labels.work.jsonl"),
    2: Path("var/evalbench/judge/support_judge_labels_v2.work.jsonl"),
}
FAILURES = {
    1: Path("var/evalbench/judge/failures.jsonl"),
    2: Path("var/evalbench/judge/failures_v2.jsonl"),
}
PUBLISHED = {
    1: "provisional/support_judge_labels.jsonl",
    2: "provisional/support_judge_labels_v2.jsonl",
}
RUNNERS = {1: run_judge, 2: run_judge_v2}


def _items_in_draw_order(dataset: Path) -> list[SupportItem]:
    """Items in the order the labelling page shows them (a fixed, seeded draw).

    WHY this order: if the run is cut short, what is finished is the front of the draw, which
    is a fair sample, and not "whatever came first in the file".
    """
    items = read_jsonl(dataset / "support_items.jsonl", SupportItem)
    draw = dataset / "sampling" / "support_draw.json"
    if not draw.is_file():
        return items
    order = {item_id: n for n, item_id in enumerate(json.loads(draw.read_text())["order"])}
    return sorted(items, key=lambda i: order.get(i.item_id, len(order)))


def cmd_judge(args: argparse.Namespace) -> int:
    dataset: Path = args.dataset
    manifest = load_manifest(dataset)
    guide_text = (dataset / "GUIDE.md").read_text(encoding="utf-8")
    items = _items_in_draw_order(dataset)
    if args.half == "development":
        # Filter FIRST, by id: no held-out item is kept in memory, printed or sent anywhere.
        split = json.loads((dataset / SPLIT_FILE).read_text(encoding="utf-8"))
        wanted = set(split["development"]["item_ids"])
        items = [i for i in items if i.item_id in wanted]
    items = items[: args.limit]
    done = (
        [r.item_id for r in read_jsonl(args.work, SupportLabelRecord)]
        if args.work.is_file()
        else []
    )
    if args.prompt_version == 2 and not os.environ.get("EVALBENCH_LLM_MODEL"):
        # Version 2 is frozen on one model. Without this line the client would fall back to
        # its own default, which is the model of version 1.
        client = OpenAICompatibleClient(model=FROZEN_MODEL)
    else:
        client = OpenAICompatibleClient()
    if args.prompt_version == 2 and client.model != FROZEN_MODEL:
        print(f"NOTE: {client.model} is not the frozen model of version 2 ({FROZEN_MODEL}).")
        print("      This run is another judge; the published calibration does not describe it.")
    print(f"items {len(items)}, already judged {len(done)}, model {client.model}", flush=True)

    lock = threading.Lock()
    started = time.time()
    count = 0

    def keep(record: SupportLabelRecord) -> None:
        nonlocal count
        with lock:
            append_jsonl(args.work, record)
            count += 1
            if count % 10 == 0:
                print(f"  {count} judged in {time.time() - started:.0f} s", flush=True)

    def failed(item_id: str, why: str) -> None:
        with lock:
            args.failures.parent.mkdir(parents=True, exist_ok=True)
            with args.failures.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"item_id": item_id, "why": why}) + "\n")

    judged = RUNNERS[args.prompt_version](
        items,
        guide_text,
        client,
        guide_version=manifest.guide_version,
        done=done,
        on_record=keep,
        on_failure=failed,
        workers=args.workers,
    )
    print(f"JUDGE_DONE judged {judged} in {time.time() - started:.0f} s", flush=True)
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    dataset: Path = args.dataset
    items = read_jsonl(dataset / "support_items.jsonl", SupportItem)
    by_item = {r.item_id: r for r in read_jsonl(args.work, SupportLabelRecord)}
    missing = [i.item_id for i in items if i.item_id not in by_item]
    if missing and not args.allow_missing:
        print(f"{len(missing)} items have no judgment yet (first: {missing[0]}); not published")
        return 1
    out = dataset / PUBLISHED[args.prompt_version]
    if out.exists():
        print(f"{out} exists already. A label file is append-only: it is not overwritten.")
        return 1
    # Written in the order of support_items.jsonl so the file is the same on every publish.
    for item in items:
        if item.item_id in by_item:
            append_jsonl(out, by_item[item.item_id])
    print(f"published {len(items) - len(missing)} records to {out}; {len(missing)} missing")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["judge", "publish"])
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--prompt-version", type=int, choices=[1, 2], default=1)
    parser.add_argument("--half", choices=["all", "development"], default="all")
    parser.add_argument("--work", type=Path, default=None)
    parser.add_argument("--failures", type=Path, default=None)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--allow-missing", action="store_true")
    args = parser.parse_args(argv)
    args.work = args.work or WORK[args.prompt_version]
    args.failures = args.failures or FAILURES[args.prompt_version]
    if args.command == "publish" and args.half != "all":
        parser.error("only a run over all items is published")
    return cmd_judge(args) if args.command == "judge" else cmd_publish(args)


if __name__ == "__main__":
    sys.exit(main())
