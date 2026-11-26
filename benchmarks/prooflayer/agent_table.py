"""Print the side-by-side table of docs/prooflayer/EVAL.md section 5 from recorded result files.

Every number comes out of the result files EvalBench wrote; nothing is typed in by hand.

    .venv/bin/python benchmarks/prooflayer/agent_table.py \
        plain=var/evalbench/recorded/prooflayer-plain-2.recorded.json \
        agent=var/evalbench/recorded/prooflayer-agent-1.recorded.json

"Claims that failed checking" are claims the model drafted and the checker refused. They are
NOT in the answer: both systems withhold them. They are counted because they are the model's
unsupported output, and because a failed claim is what sends the agent into another round.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import median


def per_repeat(result: dict, pick) -> list[float]:
    return [pick(repeat) for repeat in result["repeats"]]


def detail_values(repeat: dict, key: str) -> list:
    """One adapter detail for every question. A result file written before build step 13
    carries no details at all (None). One that carries details but no `rewrites` is the plain
    pipeline, which never searches again: that is a true 0, not a missing number."""
    values = []
    for question in repeat["per_question"]:
        details = question.get("details", {})
        value = details.get(key)
        if value is None and key == "rewrites" and "model_calls" in details:
            value = 0
        values.append(value)
    return values


def detail_sum(repeat: dict, key: str) -> int | None:
    """Add up one adapter detail over the questions; None when the file does not carry it."""
    values = detail_values(repeat, key)
    if any(v is None for v in values):
        return None
    return sum(int(v) for v in values)


def cell(values: list) -> str:
    """Middle value of the repeats, with lowest and highest: `12 (11 to 13)`."""
    if any(v is None for v in values):
        return "not in the file"
    mid = median(values)
    show = (lambda v: f"{v:,.1f}") if any(isinstance(v, float) for v in values) else "{:,}".format
    return f"{show(mid)} ({show(min(values))} to {show(max(values))})"


ROWS = [
    ("Required facts matched, of 50", lambda r: r["totals"]["required_fact_recall"]["matched"]),
    ("Claims drafted by the model", lambda r: sum(q["claims"] for q in r["per_question"])),
    ("Claims reported (passed checking)", lambda r: r["totals"]["claims_reported"]),
    (
        "Claims that failed checking (withheld)",
        lambda r: sum(q["claims"] - q["claims_reported"] for q in r["per_question"]),
    ),
    ("Reported claims marked partial", lambda r: detail_sum(r, "claims_partial")),
    ("Questions with no answer (abstained)", lambda r: detail_sum(r, "abstained")),
    ("Questions where the agent searched again", lambda r: questions_with(r, "rewrites")),
    ("Extra rounds run, all questions", lambda r: detail_sum(r, "rewrites")),
    ("Model calls", lambda r: detail_sum(r, "model_calls")),
    ("Time for all 12 questions, s", lambda r: float(r["totals"]["latency_s"])),
    ("Prompt tokens", lambda r: r["totals"]["prompt_tokens"]),
    ("Completion tokens", lambda r: r["totals"]["completion_tokens"]),
    ("API charges, USD (local model)", lambda r: float(r["totals"]["cost"]["api_charges_usd"])),
]


def questions_with(repeat: dict, key: str) -> int | None:
    values = detail_values(repeat, key)
    if any(v is None for v in values):
        return None
    return sum(1 for v in values if v)


def main() -> None:
    runs: dict[str, dict] = {}
    for arg in sys.argv[1:]:
        label, _, path = arg.partition("=")
        runs[label] = json.loads(Path(path).read_text(encoding="utf-8"))
    if not runs:
        sys.exit(__doc__)

    for label, result in runs.items():
        manifest = result["repeats"][0]["manifest"]
        failed = [len(r["totals"]["questions_failed"]) for r in result["repeats"]]
        print(
            f"{label}: complete={result['complete']} repeats={len(result['repeats'])} "
            f"failed questions per repeat={failed} commit={manifest['git_commit'][:7]} "
            f"dirty={manifest['git_dirty']} started={manifest['started_at']}"
        )
        print(f"   pipeline: {manifest['settings']['pipeline']}")
    print()
    print("| Measure | " + " | ".join(runs) + " |")
    print("| --- |" + " --- |" * len(runs))
    for name, pick in ROWS:
        print(f"| {name} | " + " | ".join(cell(per_repeat(r, pick)) for r in runs.values()) + " |")

    print("\nRequired facts matched per question, repeat by repeat (matched of facts):")
    ids = [q["question_id"] for q in next(iter(runs.values()))["repeats"][0]["per_question"]]
    print("| Question | Facts | " + " | ".join(runs) + " |")
    print("| --- | --- |" + " --- |" * len(runs))
    for index, question_id in enumerate(ids):
        cells = []
        facts = 0
        for result in runs.values():
            got = []
            for repeat in result["repeats"]:
                q = repeat["per_question"][index]
                assert q["question_id"] == question_id
                facts = q["required_facts"]["facts"]
                got.append(str(q["required_facts"]["matched"]))
            cells.append(", ".join(got))
        print(f"| {question_id} | {facts} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
