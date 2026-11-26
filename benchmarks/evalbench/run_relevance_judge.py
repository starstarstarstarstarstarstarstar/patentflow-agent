"""Run the relevance judge over every pooled (question, document) pair, with a local model.

    # 1. judge (can be stopped and started again; finished pairs are kept)
    .venv/bin/python benchmarks/evalbench/run_relevance_judge.py judge --workers 2
    # 2. copy the finished work file into the dataset (refuses while pairs are missing)
    .venv/bin/python benchmarks/evalbench/run_relevance_judge.py publish
    # 3. re-pin the manifest
    .venv/bin/python benchmarks/evalbench/build_corpus.py manifest

WHY two steps: every file inside the dataset folder is pinned by a checksum, so the run writes
to a work file under `var/` and the finished file is copied in once.

BLIND TO THE RETRIEVERS: this script reads the pool files only to learn WHICH documents wait
for WHICH question (`pooled_pairs`). The nominations (which retriever, what rank) are dropped
on that line and never reach the judge. It never opens `labels/`.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from evalbench.io import append_jsonl, load_manifest, read_jsonl
from evalbench.llm import OpenAICompatibleClient
from evalbench.pools import frozen_questions, load_pool
from evalbench.relevance_judge import run_relevance_judge
from evalbench.schema import CorpusDocument, RelevanceLabelRecord

DATASET = Path("datasets/patent-chem-v1")
WORK = Path("var/evalbench/relevance_judge/relevance_judge_labels.work.jsonl")
FAILURES = Path("var/evalbench/relevance_judge/failures.jsonl")
PUBLISHED = "provisional/relevance_judge_labels.jsonl"


def pooled_pairs(dataset: Path) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """Every (question id, document id) in a pool, and each question's text. Nothing else."""
    questions = frozen_questions(dataset)
    pairs = [
        (q.item_id, entry.doc_id)  # the entry's nominations are deliberately not read
        for q in questions
        for entry in load_pool(dataset, q.item_id)
    ]
    return sorted(pairs), {q.item_id: q.question for q in questions}


def cmd_judge(args: argparse.Namespace) -> int:
    dataset: Path = args.dataset
    manifest = load_manifest(dataset)
    guide = (dataset / "GUIDE.md").read_text(encoding="utf-8")
    pairs, texts = pooled_pairs(dataset)
    wanted = {doc_id for _, doc_id in pairs}
    documents = {
        d.doc_id: d
        for d in read_jsonl(dataset / "corpus.jsonl.gz", CorpusDocument)
        if d.doc_id in wanted
    }
    if args.limit_documents:
        keep_docs = set(sorted(wanted)[: args.limit_documents])
        pairs = [p for p in pairs if p[1] in keep_docs]
    done = (
        [(r.question_id, r.doc_id) for r in read_jsonl(args.work, RelevanceLabelRecord)]
        if args.work.is_file()
        else []
    )
    client = OpenAICompatibleClient()
    print(f"pairs {len(pairs)}, already judged {len(done)}, model {client.model}", flush=True)

    lock = threading.Lock()
    started = time.time()
    count = 0

    def keep(record: RelevanceLabelRecord) -> None:
        nonlocal count
        with lock:
            append_jsonl(args.work, record)
            count += 1
            if count % 10 == 0:
                print(f"  {count} judged in {time.time() - started:.0f} s", flush=True)

    def failed(doc_id: str, why: str) -> None:
        with lock:
            args.failures.parent.mkdir(parents=True, exist_ok=True)
            with args.failures.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"doc_id": doc_id, "why": why}) + "\n")

    judged = run_relevance_judge(
        pairs,
        texts,
        documents,
        guide,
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
    pairs, _ = pooled_pairs(dataset)
    by_pair = {(r.question_id, r.doc_id): r for r in read_jsonl(args.work, RelevanceLabelRecord)}
    missing = [p for p in pairs if p not in by_pair]
    if missing and not args.allow_missing:
        print(f"{len(missing)} pairs have no judgment yet (first: {missing[0]}); not published")
        return 1
    out = dataset / PUBLISHED
    # A label file is append-only. If it exists (the pools were topped up after the first
    # publish, see `evalbench top-up-pools`), only the pairs it does not hold yet are added,
    # at the end; no line already in it is rewritten.
    published = (
        {(r.question_id, r.doc_id) for r in read_jsonl(out, RelevanceLabelRecord)}
        if out.exists()
        else set()
    )
    # Sorted by question and document so the added part is the same on every publish.
    added = 0
    for pair in pairs:
        if pair in by_pair and pair not in published:
            append_jsonl(out, by_pair[pair])
            added += 1
    print(
        f"published {added} new records to {out} ({len(published)} were there already); "
        f"{len(missing)} missing"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["judge", "publish"])
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--work", type=Path, default=WORK)
    parser.add_argument("--failures", type=Path, default=FAILURES)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--limit-documents", type=int, default=None)
    parser.add_argument("--allow-missing", action="store_true")
    args = parser.parse_args(argv)
    return cmd_judge(args) if args.command == "judge" else cmd_publish(args)


if __name__ == "__main__":
    sys.exit(main())
