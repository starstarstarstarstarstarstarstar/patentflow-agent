"""Ask the AGENT workflow real questions with a real local model, and print every step it took.

This is a LOOK, not a measurement. It prints, for each question, the trace of the run (which
node ran, in which round, what it decided and why) and then the answer with its quotes, its
dropped claims and the passages read. Nobody grades the answers here.

It reads the chunk store the EvalBench adapter built (var/evalbench/prooflayer/<key>/). The
traces are written as JSON and can be run again without a model:

    ~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384 --gpu max
    .venv/bin/python benchmarks/prooflayer/agent_live.py --ids pcv1-q01
    ~/.lmstudio/bin/lms unload --all
    .venv/bin/python benchmarks/prooflayer/agent_live.py --replay var/prooflayer/live/agent/pcv1-q01.trace.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from prooflayer.agent import AgentTrace, QueryPlanner, replay, run_agent, same_outcome
from prooflayer.generate import OpenAICompatibleClient, QuoteGenerator
from prooflayer.models import SearchFilter
from prooflayer.pipeline import render_answer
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


def replay_file(path: Path) -> None:
    """Run a stored trace again with no model and no index, and say whether anything differs."""
    trace = AgentTrace.model_validate_json(path.read_text(encoding="utf-8"))
    again = replay(trace, verifier=RuleVerifier())
    print(again.trace.render())
    print(render_answer(again.answer, passages=False))
    same_path = again.trace.path == trace.path
    same_answer = again.answer.answer_id == trace.answer_id
    print(f"\nreplay of {path}: same path {same_path}, same answer id {same_answer}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--store", type=Path, default=None)
    parser.add_argument(
        "--questions", type=Path, default=Path("datasets/patent-chem-v1/questions.jsonl")
    )
    parser.add_argument("--ids", nargs="*", default=[], help="item ids from the questions file")
    parser.add_argument("--ask", action="append", default=[], help="a question of your own")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--max-extra-rounds", type=int, default=2)
    parser.add_argument("--timeout-s", type=float, default=300.0)
    parser.add_argument("--out", type=Path, default=Path("var/prooflayer/live/agent"))
    parser.add_argument("--replay", type=Path, default=None, help="a trace file to run again")
    args = parser.parse_args()

    if args.replay is not None:
        replay_file(args.replay)
        return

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
    names = {d.document_id: d.source_name for d in store.list_documents(collection=COLLECTION)}
    keyword = KeywordRetriever(store, store.keyword_index)
    vector = VectorRetriever(store, store.vector_index, OnnxEmbedder())
    retriever = HybridRetriever([keyword, vector])
    client = OpenAICompatibleClient(timeout_s=args.timeout_s)
    generator, planner, verifier = QuoteGenerator(client), QueryPlanner(client), RuleVerifier()
    print(f"store: {path} ({len(names)} documents)")
    print(
        f"retriever: {retriever.name}, top {args.top_k} a search | generator: {generator.name} | "
        f"planner: {planner.name} | verifier: {verifier.name}\n"
    )

    args.out.mkdir(parents=True, exist_ok=True)
    kept = dropped = abstained = 0
    for item_id, question in asked:
        started = time.monotonic()
        result = run_agent(
            question,
            retriever=retriever,
            generator=generator,
            verifier=verifier,
            planner=planner,
            top_k=args.top_k,
            where=SearchFilter(collection=COLLECTION),
            max_extra_rounds=args.max_extra_rounds,
        )
        took = time.monotonic() - started
        text = render_answer(result.answer, passages=False)
        for document_id, name in names.items():
            text = text.replace(document_id, name)  # show the patent number, not the hash id
        print(f"=== {item_id}  ({took:.1f} s for the whole run)")
        print(result.trace.render())
        print(text)
        # The same run again from its own record, with no model: it must not differ.
        differs = same_outcome(result, replay(result.trace, verifier=verifier))
        print(f"  replay without the model: {differs or 'same outcome'}\n")
        trace_file = args.out / f"{item_id}.trace.json"
        trace_file.write_text(result.trace.model_dump_json(indent=1), encoding="utf-8")
        kept += len(result.answer.claims)
        dropped += len(result.answer.dropped)
        abstained += int(result.answer.abstained)

    print(
        f"{len(asked)} questions: {kept} claims kept, {dropped} dropped, {abstained} abstained. "
        f"Model: {client.calls} calls, {client.retries} retries, {client.prompt_tokens} prompt + "
        f"{client.completion_tokens} completion tokens. $0 in API charges (local model)."
    )
    print(f"traces: {args.out}")
    store.close()


if __name__ == "__main__":
    main()
