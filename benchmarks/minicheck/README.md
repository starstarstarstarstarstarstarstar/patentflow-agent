# MiniCheck against checker v7 and v8 on the owner's gate-1 labels

MiniCheck (Tang, Laban, Durrett 2024, arXiv 2404.10774, https://github.com/Liyan06/MiniCheck) is an open-source
grounded fact checker: given a document and a claim, it gives the probability that the document supports the claim.
This compares it with our rule-based checker on the owner's existing gate-1 labels (150 facts: 125 the owner
called correct, 25 not). No new labels were made.

## Prediction (written 2026-12-01, before MiniCheck was run)

- 55%: MiniCheck lets through more wrong facts than v8 (weighted wrong-pass clearly above v8's 0.0%).
- 30%: similar to v8.
- 15%: clearly better than v8.

## Result

**The prediction held (the 55% branch): MiniCheck lets through more wrong facts than v8, and more than v7.**

Weighted exactly as gate 1 (GATE-V1 section 5; `evalbench.gate.score`): M_s = facts of stratum s that the checker
releases when run on the whole 1,144-fact test pool; r_s, U_s from the labelled sample. The v7 and v8 rows are
recomputed by the script and it stops if they differ from the main README.

| checker | wrong facts let through (weighted) | upper 95% | true-fact release | sample released (wrong) | owner-correct held back | pool released A / B |
|---|---|---|---|---|---|---|
| v7 | 6.0% | 12.9% | 95.3% | 112 (6) | 19 of 125 | 1036 / 21 |
| v8 (official) | **0.0%** | **4.3%** | 95.3% | 106 (0) | 19 of 125 | 983 / 19 |
| Bespoke-MiniCheck-7B, threshold 0.5 | 8.0% | 15.3% | 95.6% | 140 (21) | 6 of 125 | 1037 / 71 |
| Bespoke-MiniCheck-7B, 0.622 (TUNED ON TEST) | 7.9% | 15.2% | 95.3% | 137 (20) | 8 of 125 | 1022 / 66 |
| MiniCheck-Flan-T5-Large, threshold 0.5 | 7.9% | 15.2% | 93.6% | 136 (19) | 8 of 125 | 1038 / 68 |
| MiniCheck-Flan-T5-Large, 0.403 (TUNED ON TEST) | 7.9% | 15.1% | 95.6% | 139 (20) | 6 of 125 | 1042 / 70 |

The tuned rows use the strictest threshold whose weighted true-fact release still reaches v8's 95.3%. They were
chosen on these same labels, so they flatter MiniCheck; even so, they do not move the wrong-pass rate.

What it means:

- **The 6 facts v7 wrongly released (v8's rule A was built on them): Bespoke-MiniCheck-7B releases all 6**, with
  support probability 0.93 to 0.99. Flan-T5-Large also releases all 6 (0.93 to 0.98). These are statements that add
  a subject or words in front of the whole quote; MiniCheck reads them as supported.
- Stratum B (facts checker v6 held back): Bespoke-MiniCheck-7B releases 44 of the 50 labelled, 15 of them
  wrong. Stratum A: 96 of 100 released, 6 wrong. B is over-sampled in the 150, so the weighting shrinks it, but in
  the pool MiniCheck releases 71 B facts against v8's 19.
- What MiniCheck does better: it holds back only 6 of the 125 owner-correct facts (v8 holds back 19), so its
  unweighted release of correct facts is higher. The weighted true-fact release is about the same (95.6% vs 95.3%)
  because most of v8's held-back correct facts sit in the small B stratum.
- Bottom line: on this data MiniCheck is a more lenient checker, not a better one. It does not replace v8, and as a
  second opinion after v8 it cannot lower v8's measured wrong-pass rate (already 0 of 106).

Caveats, always beside the numbers:

- v8's 0.0% is PROVISIONAL and in-sample: its rule A was written after seeing these 6 wrong facts. MiniCheck never
  saw them. So this comparison is tilted toward v8 on the 6; on the other 19 wrong facts (B) v8 was not tuned.
- One labeller, 150 facts, patent passages from 2024 materials and chemistry applications. MiniCheck was trained on
  news and synthetic data, not patent text.
- MiniCheck sees the passage and the statement only, not the extracted quote that our checker also uses.

## Setup and runtime (2026-12-01)

- MiniCheck at commit b58b9fa, its own venv `var/minicheck-venv` (Python 3.12, vllm 0.10.1.1, torch 2.7.1,
  transformers 4.55.4 pinned because 5.x breaks this vLLM, accelerate for the T5 model). Not in `.venv`.
- Document = the cited passage (`passage_text`), claim = the fact's statement; MiniCheck's own chunking and
  sentence split unchanged. Only change: vLLM GPU share 0.75 and at most 32 sequences at once (the desktop holds about
  4 GB of the 24 GB RTX 4090; the default batch ran out of memory).
- Bespoke-MiniCheck-7B on all 1,144 pool facts: 40 s scoring, 25 s load (weights cached), 71 s wall.
  Flan-T5-Large: 25 s scoring, 64 s wall.

## Reproduce

```bash
var/minicheck-venv/bin/python benchmarks/minicheck/run_minicheck.py --gpu-mem 0.75 \
    --out benchmarks/minicheck/scores_bespoke-7b.jsonl
var/minicheck-venv/bin/python benchmarks/minicheck/run_minicheck.py --model flan-t5-large \
    --out benchmarks/minicheck/scores_flan-t5-large.jsonl
PYTHONPATH=src .venv/bin/python benchmarks/minicheck/score_minicheck.py   # writes results.json
```

Files: `scores_*.jsonl` (one probability per pool fact), `scores_*.meta.json` (timings), `results.json` (every row
above plus the 6 known-wrong facts' probabilities).
