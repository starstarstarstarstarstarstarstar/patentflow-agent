"""Print one Markdown table of every retriever in several EvalBench result files.

    .venv/bin/python -I benchmarks/prooflayer/retrieval_table.py RESULT.json [RESULT.json ...]

It reads the block `retrieval_provisional` (grades given by an AI judge) and nothing else, and
it computes nothing: every number in the table is copied from a result file. The column
"judged" is the share of each top 10 that has a grade; a row below 1.00 is NOT comparable with
the others (an ungraded document is unknown, not irrelevant).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def rows(path: Path) -> list[str]:
    result = json.loads(path.read_text(encoding="utf-8"))
    block = result["retrieval_provisional"]
    adapter = result.get("adapter", {}).get("name", "?")
    out = []
    for name, data in block["retrievers"].items():
        s = data["summary"]
        if s.get("mean_recall") is None:
            out.append(f"| {adapter} | `{name}` | not scored | | | | |")
            continue
        low, high = s["mean_recall_interval"]
        mlow, mhigh = s["micro_recall_interval"]
        short = [
            q["question_id"] for q in data["per_question"] if q.get("retrieved", 10) < block["k"]
        ]
        out.append(
            f"| {adapter} | `{name}` | {s['mean_recall']:.3f} ({low:.3f} to {high:.3f}) "
            f"| {s['hits']} of {s['known_relevant']} = {s['micro_recall']:.3f} "
            f"({mlow:.3f} to {mhigh:.3f}) | {s['mean_judged_share']:.2f} "
            f"| {'yes' if s['comparable'] else 'NO'} | {', '.join(short) or 'none'} |"
        )
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    first = json.loads(Path(argv[0]).read_text(encoding="utf-8"))["retrieval_provisional"]
    judge = first["judge"]
    print(
        f"Measured against: {first['measured_against']} ({first['questions_note']}). "
        f"K = {first['k']}. Pairs graded: {judge['pairs_judged']} of {judge['pairs_in_pools']}; "
        f"grades 0/1/2: {judge['grade_counts']['0']}/{judge['grade_counts']['1']}/"
        f"{judge['grade_counts']['2']}.\n"
    )
    print(
        "| System | Retriever | Mean pooled Recall@10 over 12 questions (95% interval) "
        "| Grade-2 documents found, all questions together (95% interval) | Judged "
        "| Comparable | Questions with fewer than 10 documents returned |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for name in argv:
        print("\n".join(rows(Path(name))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
