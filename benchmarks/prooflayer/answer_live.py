"""Ask the plain pipeline real questions with a real local model, and print what it does.

This is a LOOK, not a measurement. It shows the pipeline running end to end on the patent
benchmark's documents: which claims the model made, which the checker kept, which it dropped
and why. Nobody grades the answers here. A kept claim passed the checker's rules; that does not
make it correct or complete (docs/prooflayer/VERIFY.md says how far the rules can be trusted).

It reads the chunk store that the EvalBench adapter built in build step 11
(var/evalbench/prooflayer/<key>/store.sqlite3: 325 patent documents). It does not build one.

    ~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384 --gpu max
    .venv/bin/python benchmarks/prooflayer/answer_live.py --ids pcv1-q01 pcv1-q02 pcv1-q03
    ~/.lmstudio/bin/lms unload --all
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from prooflayer.generate import OpenAICompatibleClient, QuoteGenerator
from prooflayer.models import SearchFilter
from prooflayer.pipeline import answer_question, render_answer
from prooflayer.retrieve import HybridRetriever, KeywordRetriever, OnnxEmbedder, VectorRetriever
from prooflayer.store import SqliteStore
from prooflayer.verify import RuleVerifier

CACHE = Path("var/evalbench/prooflayer")
COLLECTION = "evalbench"  # the collection name the adapter stored the documents under


def find_store() -> Path:
    found = sorted(CACHE.glob("*/store.sqlite3"))
    if len(found) != 1:
        sys.exit(f"expected exactly one store under {CACHE}, found {len(found)}; pass --store")
    return found[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--store", type=Path, default=None)
    parser.add_argument(
        "--questions", type=Path, default=Path("datasets/patent-chem-v1/questions.jsonl")
    )
    parser.add_argument("--ids", nargs="*", default=[], help="item ids from the questions file")
    parser.add_argument("--ask", action="append", default=[], help="a question of your own")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--timeout-s", type=float, default=300.0)
    parser.add_argument("--out", type=Path, default=Path("var/prooflayer/live/answers.json"))
    args = parser.parse_args()

    by_id = {}
    for line in args.questions.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            by_id[item["item_id"]] = item["question"]
    asked = [(i, by_id[i]) for i in args.ids] + [("own", q) for q in args.ask]
    if not asked:
        sys.exit("nothing to ask: give --ids or --ask")

    path = args.store or find_store()
    store = SqliteStore(path)
    # Patent number of each stored document, for a reader of the output.
    names = {d.document_id: d.source_name for d in store.list_documents(collection=COLLECTION)}
    keyword = KeywordRetriever(store, store.keyword_index)
    vector = VectorRetriever(store, store.vector_index, OnnxEmbedder())
    retriever = HybridRetriever([keyword, vector])
    client = OpenAICompatibleClient(timeout_s=args.timeout_s)
    generator = QuoteGenerator(client)
    verifier = RuleVerifier()
    print(f"store: {path} ({len(names)} documents)")
    print(
        f"retriever: {retriever.name}, top {args.top_k} | generator: {generator.name} | "
        f"verifier: {verifier.name}\n"
    )

    answers = []
    for item_id, question in asked:
        started = time.monotonic()
        answer = answer_question(
            question,
            retriever=retriever,
            generator=generator,
            verifier=verifier,
            top_k=args.top_k,
            where=SearchFilter(collection=COLLECTION),
        )
        took = time.monotonic() - started
        text = render_answer(answer)
        for document_id, name in names.items():
            text = text.replace(document_id, name)  # show the patent number, not the hash id
        print(f"=== {item_id}  ({took:.1f} s for the whole pipeline)")
        print(text)
        print()
        answers.append(
            {"item_id": item_id, "seconds": round(took, 1), **answer.model_dump(mode="json")}
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(answers, indent=1), encoding="utf-8")
    kept = sum(len(a["claims"]) for a in answers)
    dropped = sum(len(a["dropped"]) for a in answers)
    abstained = sum(1 for a in answers if a["abstained"])
    print(
        f"{len(answers)} questions: {kept} claims kept, {dropped} dropped, {abstained} abstained. "
        f"Model: {client.calls} calls, {client.retries} retries, {client.prompt_tokens} prompt + "
        f"{client.completion_tokens} completion tokens. $0 in API charges (local model)."
    )
    print(f"full answers: {args.out}")
    store.close()


if __name__ == "__main__":
    main()
