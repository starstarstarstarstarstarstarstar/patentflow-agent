"""Round 2: rerun the 16-question benchmark on the 11-week index.

    .venv/bin/python benchmarks/retrieval_round2/rerun_benchmark.py          # all questions without a result yet
    .venv/bin/python benchmarks/retrieval_round2/rerun_benchmark.py --only Q08
    .venv/bin/python benchmarks/retrieval_round2/rerun_benchmark.py --out <new folder> --wait-gpu 45

How long it takes: the 16 questions made 552,506 completion tokens, one request at a time. At the
about 130 tokens a second seen on a free card that is about 71 minutes of generation alone, so
a 60 minute limit is too short for this run. It also has to have the card: before the first
question a fixed request is timed, and below `gpu_guard.FLOOR_TOK_S` the run does not start
(exit code 3). Each result file records its speed and how much of the card others used.
Load the model first, so the check does not make the server load it with its own defaults:
    ~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384 --gpu max

Why a wrapper and not `benchmarks/run_benchmark.py` itself: that script writes into
`benchmarks/results/` and rebuilds `benchmarks/RESULTS.md`, and both hold the BEFORE run, which
must stay as it was. This file reuses its two functions (`run_query`, `measure`) unchanged, so a
question is run and measured exactly the same way, and only the output folder differs.

Settings are the BEFORE run's (`run_benchmark.ENV`) plus three that did not exist or had other
defaults then:
- the index is the round 2 file (11 weekly files instead of 1);
- the ProofLayer engine is switched OFF for retrieval and for model calls, because the BEFORE
  runs (2026-11-18 to 20) were made before the engine existed (build step 15).
The code has changed in other places since then, so "same settings" is not "same program".
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / "results"
ROUND2 = {
    "PATENTFLOW_BULK_INDEX_PATH": str(ROOT / "var/bulk_index_r2.sqlite3"),
    "PATENTFLOW_ENGINE_RETRIEVAL": "off",
    "PATENTFLOW_ENGINE_LLM": "off",
}


def _top(shares: dict[str, float]) -> str:
    return ", ".join(f"{n} {v}%" for n, v in list(shares.items())[:3]) or "none seen"


def check_gpu(guard, wait_min: float, allow_slow: bool) -> float | None:
    """Time the fixed request before any question. None means: do not start."""
    from patentflow.config import get_settings

    s = get_settings()

    def note(rate: float) -> None:
        with guard.Watch(every_s=0.5) as watch:
            time.sleep(4)
        print(
            f"[{time.strftime('%H:%M:%S')}] GPU check: {rate} tok/s, under "
            f"{guard.FLOOR_TOK_S:.0f}. Other GPU users: {_top(watch.shares())}",
            flush=True,
        )

    ok, rate = guard.wait_for_speed(
        lambda: guard.probe_tok_s(s.llm_base_url, s.llm_model),
        guard.FLOOR_TOK_S,
        wait_min * 60,
        every_s=180,  # each check loads the card for a while, so not often
        note=note,
    )
    if ok:
        print(f"[{time.strftime('%H:%M:%S')}] GPU check passed: {rate} tok/s", flush=True)
        return rate
    if allow_slow:
        print("GPU check failed; running anyway (--allow-slow-gpu)", flush=True)
        return rate
    print(
        "GPU_BUSY: not starting. Close what is using the card, or pass --allow-slow-gpu.",
        flush=True,
    )
    return None


def _cache_counts(run_id: str | None, enabled: bool) -> dict | None:
    """Reply-cache hits and misses the run recorded; None when the cache was off."""
    if not run_id or not enabled:
        return None
    from patentflow.cli import _service

    run = _service().store.get(run_id)
    if run is None:
        return None
    return {"hits": run.budget.cache_hits, "misses": run.budget.cache_misses}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--out", type=Path, default=OUT, help="folder for the result files")
    ap.add_argument("--wait-gpu", type=float, default=0, help="minutes to wait for a free card")
    ap.add_argument(
        "--index",
        type=Path,
        default=None,
        help="bulk index file (default: the round 2 index; gate 2 uses var/bulk_index_r3.sqlite3)",
    )
    ap.add_argument(
        "--allow-slow-gpu", action="store_true", help="run anyway; results are marked slow"
    )
    # Speed options (2026-11-27, docs/patentflow/BENCHMARK-SPEED.md). Each is off unless given,
    # so a run without them sends what the runs before sent.
    ap.add_argument(
        "--extract-concurrency",
        type=int,
        default=None,
        help="extract requests at once; the server needs that many slots (lms load --parallel N)",
    )
    ap.add_argument("--llm-cache", type=Path, default=None, help="reply cache folder (turns it on)")
    ap.add_argument("--early-stop", choices=["loop", "overcap"], default=None)
    ap.add_argument(
        "--call-log", action="store_true", help="write <out>/calls/<id>.jsonl, one line per call"
    )
    ap.add_argument(
        "--llm-timeout",
        type=float,
        default=None,
        help="seconds per model request (default 120); concurrent replies each take longer",
    )
    a = ap.parse_args()
    # Set before importing anything from patentflow: settings are read once and cached, and
    # `measure` reads the run back through the same settings (same run database).
    if a.index is not None:
        ROUND2["PATENTFLOW_BULK_INDEX_PATH"] = str(a.index.resolve())
    os.environ.update(ROUND2)
    sys.path.insert(0, str(ROOT / "benchmarks"))
    import run_benchmark as rb

    sys.path.insert(0, str(HERE))
    import gpu_guard

    rb.ENV = {**rb.ENV, **ROUND2}  # run_query passes rb.ENV to each `patentflow run` process
    out_dir = a.out.resolve()
    speed = {}
    if a.extract_concurrency is not None:
        speed["PATENTFLOW_EXTRACT_CONCURRENCY"] = str(a.extract_concurrency)
    if a.llm_cache is not None:
        speed["PATENTFLOW_LLM_CACHE"] = "on"
        speed["PATENTFLOW_LLM_CACHE_DIR"] = str(a.llm_cache.resolve())
    if a.early_stop is not None:
        speed["PATENTFLOW_LLM_EARLY_STOP"] = a.early_stop
    if a.llm_timeout is not None:
        speed["PATENTFLOW_LLM_TIMEOUT_S"] = str(a.llm_timeout)
    rb.ENV = {**rb.ENV, **speed}
    todo = []
    for q in json.loads((ROOT / "benchmarks/queries.json").read_text()):
        out = out_dir / f"{q['id']}.json"
        if (a.only and q["id"] not in a.only) or (not a.only and out.exists()):
            continue
        todo.append((q, out))
    if not todo:
        print("nothing to run: every result file is already there\nRERUN_DONE", flush=True)
        return 0
    probe_rate = check_gpu(gpu_guard, a.wait_gpu, a.allow_slow_gpu)
    if probe_rate is None:
        return 3
    out_dir.mkdir(parents=True, exist_ok=True)
    for q, out in todo:
        print(f"[{time.strftime('%H:%M:%S')}] {q['id']} {q['question']}", flush=True)
        if a.call_log:
            (out_dir / "calls").mkdir(exist_ok=True)
            rb.ENV["PATENTFLOW_LLM_CALL_LOG"] = str(out_dir / "calls" / f"{q['id']}.jsonl")
        with gpu_guard.Watch() as watch:
            base = rb.run_query(q, a.timeout)
        res = rb.measure(q, base)
        res["settings"] = dict(rb.ENV)
        res["cache"] = _cache_counts(base.get("run_id"), a.llm_cache is not None)
        rate = gpu_guard.effective_tok_s(res)
        shares = watch.shares()
        # Names of the other programs go to the log only: result files may be committed.
        res["gpu"] = {
            "probe_tok_s_before_run": probe_rate,
            "effective_tok_s": rate,
            "slow": rate is not None and rate < gpu_guard.FLOOR_TOK_S,
            "other_processes_shader_pct": round(sum(shares.values()), 1) if watch.samples else None,
            "samples": watch.samples,
        }
        out.write_text(json.dumps(res, indent=1, default=str))
        print(
            f"  -> {res['status']} {res['wall_s']}s facts={res.get('facts')} "
            f"verif={res.get('verification')} on_class={res.get('documents_on_class')}/{res.get('documents')}",
            flush=True,
        )
        print(
            f"  -> {rate} tok/s{' SLOW' if res['gpu']['slow'] else ''}; "
            f"other GPU users: {_top(shares)}",
            flush=True,
        )
    print("RERUN_DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
