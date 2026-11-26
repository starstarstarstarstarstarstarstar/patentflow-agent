"""No model is asked. PatentFlow's old path against PatentFlow on the ProofLayer engine.

Two things are counted, both on the dataset `patent-chem-v1`:

1. CHECKING. Each of the 200 support items is judged twice, by the old path (`check_fact`)
   and by the engine path (fact -> engine Claim -> `RuleVerifier` -> Verification). The rules
   are the same code, so every verdict should be the same; this counts whether it is. It also
   counts how often each path agrees with the model judge of step 03. THAT JUDGE FAILED ITS
   CALIBRATION (docs/evalbench/JUDGE.md): agreement with it is provisional AI, shown only
   because it is one more way the two paths could differ.

2. CHOOSING PASSAGES. A long document is cut down to N passages before the model reads it.
   A required fact of the benchmark names the passage its evidence is in. For how many facts
   is that passage among the N kept, on each path? BY CONSTRUCTION, on AI-written, unreviewed
   questions, with the search terms of the plans recorded in the dataset. It is a ceiling for
   what extraction can find in that passage, not a measure of answer quality: a fact can be
   stated in another passage too.

    .venv/bin/python benchmarks/prooflayer/patentflow_on_engine.py [--json OUT]
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from evalbench.adapters.patentflow import PatentFlowAdapter, to_patent_document
from evalbench.runner import load_dataset
from patentflow.config import Settings
from patentflow.llm.mock import MockLLM
from patentflow.pipeline.orchestrator import ResearchOrchestrator

DATASET = Path("datasets/patent-chem-v1")
CAPS = (15, 40)  # 15 = the recorded runs' setting; 40 = PatentFlow's default


def settings(engine: str, cap: int = 15) -> Settings:
    return Settings(llm_backend="mock", engine_retrieval=engine, passages_per_document=cap)


def main() -> None:
    loaded = load_dataset(DATASET)
    out: dict = {"dataset": DATASET.name, "items": len(loaded.items)}

    # ---- 1. checking
    old_adapter = PatentFlowAdapter(settings=settings("off"))
    new_adapter = PatentFlowAdapter(settings=settings("on"))
    old = {i.item_id: old_adapter.judge_support(i) for i in loaded.items}
    new = {i.item_id: new_adapter.judge_support(i) for i in loaded.items}
    same_label = sum(old[k].label == new[k].label for k in old)
    same_detail = sum(old[k].detail == new[k].detail for k in old)
    differ = [k for k in old if old[k].label != new[k].label]
    print(
        f"checking, {len(old)} items: same verdict on {same_label}, same failed checks on {same_detail}"
    )
    print(
        "  verdicts, old path:   ",
        dict(sorted(Counter(v.label.value for v in old.values()).items())),
    )
    print(
        "  verdicts, engine path:",
        dict(sorted(Counter(v.label.value for v in new.values()).items())),
    )
    if differ:
        print("  DIFFERENT:", ", ".join(differ))
    judge = {r.item_id: r.label for r in loaded.judge_support}
    agree_old = sum(old[k].label == label for k, label in judge.items() if k in old)
    agree_new = sum(new[k].label == label for k, label in judge.items() if k in new)
    print(
        f"  agreement with the model judge of step 03 (FAILED calibration, provisional AI), "
        f"{len(judge)} items: old path {agree_old}, engine path {agree_new}"
    )
    out["checking"] = {
        "same_verdict": same_label,
        "same_failed_checks": same_detail,
        "different_items": differ,
        "judge_items": len(judge),
        "agree_with_failed_judge_old": agree_old,
        "agree_with_failed_judge_engine": agree_new,
    }

    # ---- 2. choosing passages
    corpus = {d.doc_id: to_patent_document(d) for d in loaded.corpus}
    out["passages"] = {}
    for cap in CAPS:
        paths = {
            "old": ResearchOrchestrator(settings("off", cap), None, MockLLM(), None),
            "engine": ResearchOrchestrator(settings("on", cap), None, MockLLM(), None),
        }
        kept_cache: dict[tuple[str, str, str], set[str]] = {}
        facts = 0
        shown = Counter()
        per_question: dict[str, dict[str, int]] = {}
        same_selection = documents = 0
        for question in loaded.questions:
            plan = json.loads((DATASET / "pools/plans" / f"{question.item_id}.json").read_text())
            terms = plan["search_terms"]
            row = {"facts": 0, "old": 0, "engine": 0}
            for fact in question.required_facts:
                facts += 1
                row["facts"] += 1
                for name, orchestrator in paths.items():
                    hit = False
                    for evidence in fact.evidence:
                        key = (name, question.item_id, evidence.doc_id)
                        if key not in kept_cache:
                            doc = corpus[evidence.doc_id]
                            kept = orchestrator._select_passages(doc, terms)
                            kept_cache[key] = {p.passage_id for p in kept.passages}
                        hit = hit or evidence.passage_id in kept_cache[key]
                    shown[name] += hit
                    row[name] += hit
            per_question[question.item_id] = row
        for (name, qid, doc_id), kept in kept_cache.items():
            if name == "old":
                documents += 1
                same_selection += kept == kept_cache[("engine", qid, doc_id)]
        print(
            f"choosing passages, {cap} a document: evidence passage kept for "
            f"{shown['old']} of {facts} facts on the old path, {shown['engine']} of {facts} on the "
            f"engine path; the two paths kept the very same passages in {same_selection} of "
            f"{documents} (question, document) pairs"
        )
        better = sum(r["engine"] > r["old"] for r in per_question.values())
        worse = sum(r["engine"] < r["old"] for r in per_question.values())
        print(
            f"  by question: engine path keeps more on {better}, fewer on {worse}, the same on {len(per_question) - better - worse}"
        )
        out["passages"][str(cap)] = {
            "facts": facts,
            "old": shown["old"],
            "engine": shown["engine"],
            "same_selection_pairs": same_selection,
            "pairs": documents,
            "questions_engine_more": better,
            "questions_engine_fewer": worse,
            "per_question": per_question,
        }

    if "--json" in sys.argv:
        target = Path(sys.argv[sys.argv.index("--json") + 1])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(out, indent=2) + "\n")
        print(f"written {target}")


if __name__ == "__main__":
    main()
