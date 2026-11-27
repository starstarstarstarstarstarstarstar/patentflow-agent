"""The wall-time cap for a queue step that runs the full 16-question benchmark, from measurements.

Why (2026-11-27): the round 2 queue gave every step 75 minutes (`STEP_TIMEOUT=4500` in the
queue's launcher, copied from the prompt-queue skill's template), and the step that ran the
benchmark ended BLOCKED twice, at 2,575 s and 3,105 s, while the run itself took 7,895 s.

The rule, so the number can be checked and redone:

    cap = slowest measured full run x (1 + MARGIN) + longest measured step that ran no benchmark

- slowest measured full run: the sum of the per-question wall times in a result folder that
  holds all 16 questions. Folders measured so far: `benchmarks/results` (BEFORE, 4,485 s) and
  `benchmarks/retrieval_round2/results` (round 2 rerun, 7,894 s; its log gives 7,895 s from
  first start to last end). The slowest is used, not a projection of a faster setting.
- MARGIN 20%: the two measured runs differ by 1.76 times, mostly from what else was on the
  graphics card; 20% on top of the slowest covers a run somewhat slower again, not a doubling.
- the other work of the step (reading, comparing, writing the report): the longest step of the
  round 2 queue that ran no benchmark, 3,220 s (step 01; `var/pq/round-2/launcher.log`).
- rounded up to a whole 5 minutes.

Run it to print the cap and how it was made: `python benchmarks/retrieval_round2/queue_cap.py`;
`--seconds` prints the number only, for a launcher script.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MARGIN = 0.20
# Measured in the round 2 queue (launcher.log, 2026-11-27): the longest step with no benchmark.
OTHER_WORK_S = 3220
RUN_FOLDERS = ["benchmarks/results", "benchmarks/retrieval_round2/results"]
QUESTIONS = 16


def full_run_seconds(folder: Path) -> float | None:
    files = sorted(folder.glob("Q[0-9][0-9].json"))
    walls = [json.loads(f.read_text()).get("wall_s") for f in files]
    if len(files) != QUESTIONS or any(w is None for w in walls):
        return None  # not a complete run: not a measurement of a full run
    return round(sum(walls), 1)


def compute() -> dict:
    runs = {f: full_run_seconds(ROOT / f) for f in RUN_FOLDERS}
    measured = {f: s for f, s in runs.items() if s is not None}
    slowest_folder = max(measured, key=measured.get)
    slowest = measured[slowest_folder]
    raw = slowest * (1 + MARGIN) + OTHER_WORK_S
    cap = int(math.ceil(raw / 300) * 300)
    return {
        "cap_s": cap,
        "cap_min": cap / 60,
        "full_runs_s": runs,
        "slowest_full_run_s": slowest,
        "slowest_folder": slowest_folder,
        "margin": MARGIN,
        "other_work_s": OTHER_WORK_S,
        "unrounded_s": round(raw, 1),
    }


if __name__ == "__main__":
    c = compute()
    if "--seconds" in sys.argv:
        print(c["cap_s"])
    else:
        print(json.dumps(c, indent=1))
