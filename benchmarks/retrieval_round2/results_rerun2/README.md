# Rerun 2 (2026-11-27): the 16 questions again, card free

Same runner as `results/` (`rerun_benchmark.py`, qwen3.5-9b, 16k context, one request at a time,
engine off, no reply cache, no early stop), code at 062d02e (content-based fact IDs). GPU check
passed at 122.9 tok/s; every question ran at 117.8 to 126.2 tok/s with no other GPU user above 2.4%.
Comparison: `compare_vs_round2.json` (built with `compare.py`'s `side()`, both sides re-scored with
checker v5 frozen and v6).

| Figure | Round 2 (`results/`) | Rerun 2 |
|---|---|---|
| on-topic documents (CPC prefix, by script) | 151 / 160 | 151 / 160 |
| facts | 2,787 | 2,763 |
| quote found in cited passage | 2,609 | 2,586 |
| checker v5 (frozen) passes | 2,515 (90.2%) | 2,492 (90.2%) |
| checker v6 passes | 2,519 (90.4%) | 2,496 (90.3%) |
| sum of per-question wall time | 7,894 s | 4,581 s |

- 15 of 16 questions: same on-topic count, facts and checker passes as round 2. Only Q01 differs
  (86 facts -> 62, v6 77 -> 54; on-topic 9 both). A Q01 run on the same code one hour earlier gave 86
  facts, as round 2 did, so this is run-to-run model variation, not the fact-ID change (IDs are made
  after extraction and only enter the summarize prompts).
- Time 4,581 s is in line with the 4,485 s BEFORE run: round 2's 7,894 s was the shared card.
- One run. Still a CPC prefix match: nobody read whether the documents answer the questions.
