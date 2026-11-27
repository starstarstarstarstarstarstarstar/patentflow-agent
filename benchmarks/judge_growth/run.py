"""Run judge version 2, unchanged, ONCE over groups A, B and C of RULE.md.

    ~/.lmstudio/bin/lms load qwen/qwen3.6-27b --context-length 16384 --gpu max
    .venv/bin/python benchmarks/judge_growth/run.py judge     # work file under var/, can resume
    .venv/bin/python benchmarks/judge_growth/run.py publish   # copy into results/, refuses if any missing
    .venv/bin/python benchmarks/judge_growth/score.py         # the figures; no model needed

The judge sees only statement, quote and passage (the SupportItem). It never sees the role, the
fault kind, the truth, an AI reading or a checker verdict: those live in other files and fields
this script does not hand to it.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
import time
from pathlib import Path

from evalbench.io import append_jsonl, load_manifest, read_jsonl
from evalbench.judge_v2 import FROZEN_MODEL, run_judge_v2
from evalbench.llm import OpenAICompatibleClient
from evalbench.schema import Origin, SupportItem, SupportLabelRecord

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PATENT = ROOT / "datasets" / "patent-chem-v1"
WORK = ROOT / "var" / "judge_growth" / "judge_v2.work.jsonl"
FAILURES = ROOT / "var" / "judge_growth" / "failures.jsonl"
PUBLISHED = HERE / "results" / "judge_v2_labels.jsonl"


def real_fault_items() -> list[SupportItem]:
    """Groups B and C as support items: only the four fields a judge may see, plus where from."""
    used = json.loads((HERE / "real_faults_used.json").read_text(encoding="utf-8"))
    items: list[SupportItem] = []
    for group in ("B", "C"):
        g = used["groups"][group]
        keep = set(g["kept"])
        for line in (ROOT / g["file"]).open(encoding="utf-8"):
            row = json.loads(line)
            if row["item_id"] not in keep:
                continue
            items.append(
                SupportItem(
                    item_id=row["item_id"],
                    doc_id=row["doc_id"],
                    passage_id=row["passage_id"],
                    family_id=row["doc_id"],
                    statement=row["statement"],
                    quote=row["quote"],
                    passage_text=row["passage_text"],
                    origin=Origin(
                        kind="system_output",
                        source=row["origin"],
                        produced_by=row["produced_by"],
                    ),
                )
            )
    return items


def all_items() -> list[SupportItem]:
    return read_jsonl(HERE / "items.jsonl", SupportItem) + real_fault_items()


def cmd_judge() -> int:
    manifest = load_manifest(PATENT)
    guide_text = (PATENT / "GUIDE.md").read_text(encoding="utf-8")
    items = all_items()
    done = [r.item_id for r in read_jsonl(WORK, SupportLabelRecord)] if WORK.is_file() else []
    client = OpenAICompatibleClient(model=FROZEN_MODEL)
    print(f"items {len(items)}, already judged {len(done)}, model {client.model}", flush=True)
    lock = threading.Lock()
    started = time.time()
    count = 0

    def keep(record: SupportLabelRecord) -> None:
        nonlocal count
        with lock:
            append_jsonl(WORK, record)
            count += 1
            if count % 20 == 0:
                print(f"  {count} judged in {time.time() - started:.0f} s", flush=True)

    def failed(item_id: str, why: str) -> None:
        with lock:
            FAILURES.parent.mkdir(parents=True, exist_ok=True)
            with FAILURES.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"item_id": item_id, "why": why}) + "\n")

    judged = run_judge_v2(
        items,
        guide_text,
        client,
        guide_version=manifest.guide_version,
        done=done,
        on_record=keep,
        on_failure=failed,
        workers=1,
    )
    print(f"JUDGE_DONE judged {judged} in {time.time() - started:.0f} s", flush=True)
    return 0


def cmd_publish() -> int:
    wanted = {i.item_id for i in all_items()}
    have = {r.item_id for r in read_jsonl(WORK, SupportLabelRecord)}
    if wanted - have:
        print(f"refused: {len(wanted - have)} items have no judge record", file=sys.stderr)
        return 1
    if PUBLISHED.exists():
        print("refused: the published file exists; the set is judged once", file=sys.stderr)
        return 1
    PUBLISHED.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(WORK, PUBLISHED)
    print(f"published {len(have)} records to {PUBLISHED.relative_to(ROOT)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["judge", "publish"])
    args = parser.parse_args(argv)
    return cmd_judge() if args.command == "judge" else cmd_publish()


if __name__ == "__main__":
    sys.exit(main())
