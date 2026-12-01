"""Run MiniCheck on every fact of the gate-1 test pool; write one probability per fact.

Runs in its own venv (var/minicheck-venv, never .venv):

    var/minicheck-venv/bin/python benchmarks/minicheck/run_minicheck.py \
        --model Bespoke-MiniCheck-7B --out benchmarks/minicheck/scores_bespoke-7b.jsonl

Document = the cited passage (`passage_text`, what our checker sees); claim = the fact's statement.
Output lines: {"item_id", "prob"}. Thresholds are applied later by `score_minicheck.py`.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POOL = ROOT / "benchmarks" / "verifier_v7" / "test_pool.jsonl"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Bespoke-MiniCheck-7B")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-model-len", type=int, default=8192)
    ap.add_argument("--gpu-mem", type=float, default=0.78, help="vLLM gpu_memory_utilization")
    ap.add_argument("--max-num-seqs", type=int, default=32, help="vLLM batch cap (memory)")
    ap.add_argument("--limit", type=int, default=None, help="first N facts only (smoke test)")
    args = ap.parse_args()

    if "7B" in args.model:
        # MiniCheck builds vllm.LLM with vLLM's default 0.9 GPU share; the desktop holds ~4 GB of
        # this 24 GB card, so pass a smaller share and a batch cap (the default batch ran out of
        # memory on 1,144 facts). Nothing else about the call changes.
        import vllm  # noqa: PLC0415

        real_llm = vllm.LLM
        vllm.LLM = lambda *a, **k: real_llm(
            *a, gpu_memory_utilization=args.gpu_mem, max_num_seqs=args.max_num_seqs, **k
        )

    from minicheck.minicheck import MiniCheck  # noqa: PLC0415

    rows = [json.loads(line) for line in POOL.read_text().splitlines() if line.strip()]
    if args.limit:
        rows = rows[: args.limit]
    docs = [r["passage_text"] for r in rows]
    claims = [r["statement"] for r in rows]

    t0 = time.time()
    kw = {"max_model_len": args.max_model_len} if "7B" in args.model else {}
    scorer = MiniCheck(model_name=args.model, enable_prefix_caching=False, **kw)
    t_load = time.time() - t0
    t1 = time.time()
    _, probs, _, _ = scorer.score(docs=docs, claims=claims)
    t_score = time.time() - t1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w") as fh:
        for r, p in zip(rows, probs, strict=True):
            fh.write(json.dumps({"item_id": r["item_id"], "prob": float(p)}) + "\n")
    meta = {
        "model": args.model,
        "facts": len(rows),
        "load_seconds": round(t_load, 1),
        "score_seconds": round(t_score, 1),
        "max_model_len": kw.get("max_model_len"),
        "gpu_memory_utilization": args.gpu_mem if "7B" in args.model else None,
        "max_num_seqs": args.max_num_seqs if "7B" in args.model else None,
    }
    args.out.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
