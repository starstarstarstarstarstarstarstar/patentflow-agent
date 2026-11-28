# patent-gate-v1: the owner's blind test set for the fact checker

150 facts from benchmark rerun 2, drawn by `docs/evalbench/GATE-V1.md` (rule committed at 0c6ba42 before the draw)
with `benchmarks/verifier_v7/draw.py`. Scored by `evalbench gate` only.

- `support_items.jsonl`: what the labelling page shows (statement, quote, passage).
- `sampling/support_draw.json`: the page's order. `sampling/gate_strata.json`: stratum A (v6 releases) or B (v6
  holds back) per item; the page never opens it. Do not open it before labelling either.
- `sampling/gate_lock.json`: item ids, the item file's sha256, pool sizes, and the sha256 of the version 7 rules.
- `GUIDE.md`: version 1.1 = 1.0 plus the owner's spliced-quote ruling of 2026-11-28 (added after the rule file
  GATE-V1.md and the draw, before any label; GATE-V1.md is not changed by it).
- `labels/support.jsonl`: the owner's labels, append only.

Label it:

    .venv/bin/streamlit run ui/evalbench_label.py -- --dataset datasets/patent-gate-v1
