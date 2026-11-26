"""Print the step 15 recorded-tier table from the arms' result files. No model is asked.

    .venv/bin/python benchmarks/prooflayer/step15_table.py

Each arm is one recorded run of PatentFlow's full pipeline on the same 4 frozen questions
(started by `run_step15_arm.sh`). An arm whose file is not there is left out. The first
column of numbers also shows the same 4 questions inside recorded run 1 (this morning, 3
repeats), which is the only measure of run-to-run noise there is.
"""

from __future__ import annotations

import json
from pathlib import Path

FOLDER = Path("var/evalbench/recorded")
QUESTIONS = ("pcv1-q01", "pcv1-q04", "pcv1-q07", "pcv1-q10")
ARMS = (
    ("before", "A: old path"),
    ("retrieval", "B: engine passages, storage, checking"),
    ("client", "C: engine model client"),
    ("after", "D: both (B + C)"),
)


def arm_rows(path: Path) -> dict | None:
    if not path.is_file():
        return None
    result = json.loads(path.read_text())
    repeat = result["repeats"][0]
    rows = {q["question_id"]: q for q in repeat["per_question"]}
    totals = repeat["totals"]
    return {
        "run_complete": result["complete"],
        "matched": {q: rows[q]["required_facts"]["matched"] for q in QUESTIONS},
        "facts": sum(rows[q]["required_facts"]["facts"] for q in QUESTIONS),
        "claims": sum(rows[q]["claims"] for q in QUESTIONS),
        "reported": sum(rows[q]["claims_reported"] for q in QUESTIONS),
        "failed": list(totals["questions_failed"]),
        "latency": totals["latency_s"],
        "extract": totals["stage_latency_s"]["extract"],
        "prompt": totals["prompt_tokens"],
        "completion": totals["completion_tokens"],
        "documents": sum(rows[q]["retrieved_documents"] for q in QUESTIONS),
        "settings": repeat["manifest"]["settings"],
    }


def main() -> None:
    run1 = json.loads((FOLDER / "run-1.recorded.json").read_text())
    morning = []
    for repeat in run1["repeats"]:
        rows = {q["question_id"]: q for q in repeat["per_question"]}
        morning.append(
            (
                sum(rows[q]["required_facts"]["matched"] for q in QUESTIONS),
                sum(rows[q]["claims_reported"] for q in QUESTIONS),
                round(sum(rows[q]["latency_s"] for q in QUESTIONS)),
            )
        )
    print("the same 4 questions inside recorded run 1 (old path, 3 repeats):")
    print("  facts matched, claims reported, seconds:", morning)
    arms = [(label, arm_rows(FOLDER / f"step15-{name}.recorded.json")) for name, label in ARMS]
    arms = [(label, a) for label, a in arms if a is not None]
    if not arms:
        return
    facts = arms[0][1]["facts"]

    def line(measure: str, how: str, cell) -> None:
        print(f"| {measure} | {how} | " + " | ".join(str(cell(a)) for _, a in arms) + " |")

    print()
    print("| Measure | Measured against | " + " | ".join(label for label, _ in arms) + " |")
    print("| --- | --- | " + " | ".join("---" for _ in arms) + " |")
    line(
        f"Required facts matched, of {facts} (AI-written, unreviewed questions; matcher not audited)",
        "provisional",
        lambda a: f"{sum(a['matched'].values())} = {sum(a['matched'].values()) / facts:.3f}",
    )
    for q in QUESTIONS:
        line(f"the same, question {q[-3:]}", "provisional", lambda a, q=q: a["matched"][q])
    line("Facts extracted by the model", "measured", lambda a: a["claims"])
    line("Claims reported (passed the checker)", "measured", lambda a: a["reported"])
    line("Facts that failed the checker", "measured", lambda a: a["claims"] - a["reported"])
    line("Documents read, 4 questions", "measured", lambda a: a["documents"])
    line("Questions that failed", "measured", lambda a: len(a["failed"]))
    line("Time for the 4 questions", "measured", lambda a: f"{a['latency']:.0f} s")
    line("of which the extract stage", "measured", lambda a: f"{a['extract']:.0f} s")
    line("Prompt tokens", "measured", lambda a: f"{a['prompt']:,}")
    line("Completion tokens", "measured", lambda a: f"{a['completion']:,}")
    line("API charges", "measured", lambda a: "$0 (local)")
    print()
    for label, a in arms:
        s = a["settings"]
        print(
            f"{label}: engine_retrieval={s.get('engine_retrieval', 'not recorded (code of e418bf5)')}, "
            f"engine_llm={s.get('engine_llm', 'not recorded (code of e418bf5)')}, complete={a['run_complete']}"
        )


if __name__ == "__main__":
    main()
