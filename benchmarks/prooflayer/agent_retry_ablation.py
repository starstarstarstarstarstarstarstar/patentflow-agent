"""What did the agent's retry loop itself add? Counted from stored traces, with NO model.

The agent differs from the plain pipeline in two ways: it plans (several searches, one draft
per search) and it may search again after a claim fails. A recorded run measures both at once.
This script takes the two apart without running the model again:

    for every stored trace of a recorded run
        replay it as it ran                      -> must match the result file (a check)
        replay it with max_extra_rounds=0        -> what the first pass alone would have reported

Both replays use the recorded model replies and the real checker, and their claims are scored
by EvalBench's own matcher through the adapter's own translation. The difference between the
two is what the extra rounds bought, in required facts and in reported claims.

    .venv/bin/python benchmarks/prooflayer/agent_retry_ablation.py \
        --result var/evalbench/recorded/prooflayer-agent-1.recorded.json

The matcher is rule-based and not audited, and the questions are AI-written and unreviewed:
every figure printed here is PROVISIONAL, like the recorded run it is computed from.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from evalbench.adapters.prooflayer_agent import TRACES, ProofLayerAgentAdapter
from evalbench.matching import fact_recall, match_question
from evalbench.runner import load_dataset
from prooflayer.agent import AgentTrace, replay
from prooflayer.verify import RuleVerifier


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dataset", type=Path, default=Path("datasets/patent-chem-v1"))
    parser.add_argument("--traces", type=Path, default=TRACES)
    parser.add_argument("--result", type=Path, required=True, help="the recorded result file")
    args = parser.parse_args()

    loaded = load_dataset(args.dataset)
    result = json.loads(args.result.read_text(encoding="utf-8"))
    # No model is called: the client is never used. The adapter is needed only to turn the
    # engine's claims into the harness's (which benchmark passage does a quote sit in).
    adapter = ProofLayerAgentAdapter(client=object(), trace_dir=None)
    adapter.prepare(loaded.corpus)
    verifier = RuleVerifier()

    print("| Repeat | Recorded | Replayed as run | First pass only | Extra rounds added |")
    print("| --- | --- | --- | --- | --- |")
    totals = []
    by_question: dict[str, list[tuple[int, int, int]]] = {}
    for number, repeat in enumerate(result["repeats"], start=1):
        recorded = replayed = first_only = 0
        claims_full = claims_first = 0
        for question in loaded.questions:
            path = args.traces / f"{question.item_id}.repeat{number}.trace.json"
            trace = AgentTrace.model_validate_json(path.read_text(encoding="utf-8"))
            full = replay(trace, verifier=verifier)
            first = replay(trace, verifier=verifier, max_extra_rounds=0)
            kept_full, _ = adapter.cited_claims(full.answer)
            kept_first, _ = adapter.cited_claims(first.answer)
            matched_full = fact_recall(match_question(question, kept_full)).matched
            matched_first = fact_recall(match_question(question, kept_first)).matched
            in_file = next(
                q for q in repeat["per_question"] if q["question_id"] == question.item_id
            )
            recorded += in_file["required_facts"]["matched"]
            replayed += matched_full
            first_only += matched_first
            claims_full += len(kept_full)
            claims_first += len(kept_first)
            by_question.setdefault(question.item_id, []).append(
                (trace.path.count("rewrite"), matched_first, matched_full)
            )
        totals.append((recorded, replayed, first_only, claims_full, claims_first))
        print(
            f"| {number} | {recorded} of 50 facts | {replayed} of 50 facts, {claims_full} claims "
            f"| {first_only} of 50 facts, {claims_first} claims "
            f"| {replayed - first_only} facts, {claims_full - claims_first} claims |"
        )
    same = all(recorded == replayed for recorded, replayed, *_ in totals)
    print(f"\nreplay reproduces the recorded count in every repeat: {same}")

    print("\nPer question: extra rounds run, facts matched by the first pass -> by the whole run")
    print("| Question | " + " | ".join(f"repeat {n}" for n in range(1, len(totals) + 1)) + " |")
    print("| --- |" + " --- |" * len(totals))
    for question_id, rows in by_question.items():
        cells = [f"{rewrites} extra: {first} -> {full}" for rewrites, first, full in rows]
        print(f"| {question_id} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
