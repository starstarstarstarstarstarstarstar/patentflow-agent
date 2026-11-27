# Case study: the numbers after round 2 (2026-11-27)

What the portfolio measures, what each figure was measured against, and what is still weak. Every figure below
was read from the file named beside it, or from a command run on 2026-11-27 while this page was written (step 07
of round 2). Where a figure was not rerun, the page says so.

Back to the [front page](../README.md). Every known weakness, in more detail: [LIMITATIONS.md](LIMITATIONS.md).

## How to read a figure

Each figure names what it was measured against:

- **expert**: the 72 labels one patent expert gave. One labeller, working fast, who asked an AI for 16 of the
  answers ([label log](evalbench/LABEL-LOG.md)). A pilot reading, not a validated accuracy.
- **by construction**: a script planted the fault, so the right answer is known without a label.
- **counted by script**: a rule in code decides (a CPC prefix, "the quote is not in the passage").
- **AI reading**: a model, or Claude, read the item. Never a headline, never called accuracy, never mixed into an
  expert figure.

## 1. Retrieval: 11 weeks of applications instead of 1

Source: `benchmarks/retrieval_round2/compare.json`, printed by `benchmarks/retrieval_round2/compare.py` (run
2026-11-27). Write-up: [patentflow/RETRIEVAL-ROUND-2.md](patentflow/RETRIEVAL-ROUND-2.md).

| Figure (16 questions, top 10 each) | Measured against | Before (1 week, 8,116 apps) | After (11 weeks, 89,880 apps) |
|---|---|---|---|
| On-topic documents | counted by script (CPC prefix) | 128 of 160 | **151 of 160** |
| CMP question (Q08) | counted by script | 3 of 10 | 10 of 10 |
| Ceramics question (Q11) | counted by script | 4 of 10 | 9 of 10 |
| Nanomaterials question (Q16) | counted by script | 8 of 10 | **7 of 10 (worse)** |
| Quote found in the cited passage | counted by script (`run_benchmark.norm`) | 2,360 of 2,576 (91.6%) | 2,609 of 2,787 (93.6%) |
| Checker version 5 says supported | counted by script (the rules) | 2,280 of 2,576 (88.5%) | 2,515 of 2,787 (90.2%) |
| Checker version 6 says supported | counted by script (the rules) | 2,292 of 2,576 (89.0%) | 2,519 of 2,787 (90.4%) |
| Time for the 16 runs | measured | 4,485 s | 7,894 s |

The model-free control (each old search plan replayed on both indexes) also gives 151 of 160, so the gain comes
from the corpus, not from new plans. What got worse: Q16 lost one on-topic document, and 6 of 16 questions have a
lower checker rate after (Q05 solid electrolytes 89.2% to 70.4%, Q16 94.9% to 83.0%, Q04 87.1% to 81.9%,
Q12 94.7% to 88.5%, Q15 99.1% to 94.1%, Q01 90.7% to 89.5%). Why was not studied.

## 2. Verifier: loosened where meaning is kept, then audited on a fresh sample

Source: [benchmarks/VERIFIER-V6.md](../benchmarks/VERIFIER-V6.md) sections 1, 3 and 4 (the per-item table was
recounted by script on 2026-11-27: correct 34, of them 6 supported; partly 3, wrong 2, no passage 1, none
supported). Rule for the fresh sample, committed before the draw: `benchmarks/verifier_v6/FRESH-SAMPLE-RULE.md`.

| Figure | Measured against | Version 5 | Version 6 |
|---|---|---|---|
| Tuning set: the 16 held-back audit facts, 8 of them correct | AI reading (tuned on) | 1 of 8 correct released (by version 3 already) | 8 of 8 correct released, 0 of 8 wrong or partly |
| Fresh sample of 40, scored once: correct facts released | AI reading | 0 of 34 | **6 of 34** (0.083 to 0.335) |
| Fresh sample: wrong or partly right facts released | AI reading | 0 of 5 | **0 of 5** (0.000 to 0.434) |
| Patent controls: clean passed, planted faults rejected | by construction | 20 of 20, 18 of 20 | 20 of 20, 18 of 20 |
| Same label as the expert | expert | 47 of 72 | 47 of 72 |
| Papers, held-out half: clean passed, planted rejected | by construction | 58 of 58, 54 of 58 | 58 of 58, 54 of 58 |

The controls row was rerun on 2026-11-27 with `benchmarks/evalbench/compare_verifier.py --old 5`; the expert row
with `evalbench run` (accuracy 0.653 = 47 of 72, file `var/evalbench/patent-chem-v1-0.1.0.reproducible.json`);
the papers row is `benchmarks/papers/results/held_out_v6.json`. The cost: one correct fresh fact moved from
partial to unsupported (rule L), and 28 of the 34 correct fresh facts are still held back.

## 3. Citation checker on real model mistakes, not one-word swaps

Source: `datasets/real-faults-v0/` and `benchmarks/real_faults/score.py` (run 2026-11-27; `--check` agrees with
`benchmarks/real_faults/results.json`). Write-up: [evalbench/REAL-FAULTS.md](evalbench/REAL-FAULTS.md). All
output is from `qwen/qwen3.5-9b`; nothing was planted.

| Set | Measured against | Faults caught (v5 / v6) | Correct statements passed (v5 / v6) |
|---|---|---|---|
| Expert-labelled, AI-led labels left out | expert | 4 of 5 / 4 of 5 | 16 of 23 / 16 of 23 |
| Expert-labelled, all | expert | 6 of 7 / 6 of 7 | 18 of 25 / 18 of 25 |
| Quote not in the passage, words differ | counted by script | 154 of 154 / 154 of 154 | none in this set |
| Quote not in the passage, punctuation only | counted by script | 51 of 51 / 50 of 51 | none in this set |
| Raw AI-reading sample | AI reading (Claude) | 5 of 7 / 5 of 7 | 28 of 53 / 29 of 53 |
| Of the statements the checker accepts, weighted to the frame | AI reading, an estimate | catch rate 0.076 | pass rate on correct 0.971 / 0.972 |

What this says: when the quote is not in the passage the checker holds it, which is close to the checker checking
itself. When the quote is in the passage, the real faults are `overclaim` (one item of a list stated as the fact),
a kind the rules do not look for: 1 of 3 caught, and that one for another reason. The cells are 1 to 7 items.

## 4. The AI judge on more items, and the parser on unseen file wrappers

AI support judge, version 2 (`qwen/qwen3.6-27b`). Source: `evalbench run` (2026-11-27) for the expert rows,
`benchmarks/judge_growth/results/scores.json` for the new groups. Write-up: [evalbench/JUDGE.md](evalbench/JUDGE.md).

| Set | Measured against | Figure |
|---|---|---|
| Version 1 on all 72 labels | expert | kappa 0.562, bar 0.70, failed |
| Version 2 on the 37 held-out labels, scored once | expert | kappa 0.898; 0.783 on the 26 not AI-led; development half 0.624 |
| New group A: 200 constructed items, five planted kinds | by construction | kappa 0.887 (0.828 to 0.939); planted rejected 99 of 100; clean accepted 100 of 100 |
| New group B: 162 real faults (quote not in the passage) | counted by script | 162 of 162 rejected, all by the address check in code; the model saw none |
| New group C: 34 real outputs | AI reading | correct accepted 31 of 33; the single fault accepted (0 of 1) |

The 200 and the 37 are never added together: one is constructed, the other expert.

Amendment parser on 16 public file wrappers it was not tuned on (CPC A61B and H04L, chosen by a rule committed before
any fetch: `benchmarks/prosecution/unseen-2/RULE.md`). Source: `benchmarks/prosecution/unseen-2/results/scores.json`,
totals recounted by script 2026-11-27. Write-up: [unseen-2/RESULTS.md](../benchmarks/prosecution/unseen-2/RESULTS.md).

| Figure | Measured against | Result |
|---|---|---|
| Parsed without error | counted by script | 16 of 16 |
| Claims whose status is made of USPTO status words | counted by script | 337 of 337 |
| Claims with insert/delete markup that got an amendment note | counted by script | 83 of 83, 0 marked pieces missing |
| Claim numbers 1 to N with no gap and no repeat | counted by script | **8 of 16** |
| Deletions written in double brackets not read as deletions | counted by script | 32 claims in 9 applications |

No earlier figure exists on this set, so there is no before. The parser was not changed after scoring.

## 5. Figures not rerun this round

From earlier rounds, unchanged, needing the model to rerun. Source: [prooflayer/EVAL.md](prooflayer/EVAL.md).

| Figure | Measured against |
|---|---|
| Mean pooled Recall@10 over 12 questions: PatentFlow keyword 0.858, engine hybrid 0.897, no retriever told apart | provisional AI |
| Required facts matched, of 50: PatentFlow's pipeline 15, the engine's plain pipeline 5, the engine's agent 9 | provisional AI, matcher not audited |

## 6. What is still weak

Nothing in this list was fixed in round 2 unless it says so.

- **The expert ground is thin.** 72 labels, one labeller, fast, 16 of them led by an AI. Every expert cell in
  section 3 is under 30 items; one item moves a rate by 15 to 50 points.
- **On-topic is a CPC proxy.** More documents in the right class is not more documents that answer the question.
  Each question ran once per side; there is no spread. Only 17 of 160 documents are shared before and after, so the
  quote rates compare two different samples.
- **Six questions lost checker rate after the corpus grew,** Q05 by 18.8 points. Not studied. Live runs took 1.8
  times as long. Q16 lost an on-topic document.
- **The verifier still holds back most correct facts:** 28 of 34 correct fresh facts stay held. The fresh audit is
  an AI reading, one reader, 40 items; the bound on wrong facts released (0 of 5) reaches 0.43.
- **The checker does not catch overclaim.** On real output, with the quote in the passage, it caught 1 of 3, and not
  for its fault. Weighted to the frame of accepted statements, the AI reading estimates it catches 0.076 of real
  faults. The script cells measure one of its own rules.
- **The real-fault frame is the same 16 runs version 6 was tuned on** (8 of the 16 tuning facts are in the script
  set), and one model, one prompt.
- **The expert and the AI reader disagree on bare alloy lines** ("Cu 0.6%" stated as an alloy content by weight).
  If the expert is right, the AI-reading sample has 3 faults, not 7.
- **The judge's pass is a point estimate on 37 items;** its development half is 0.624, below the bar. Group A is easy
  (whole-sentence quotes) and its planting script marks reference numerals as number faults (7) and a case change as a
  name fault (1). Group B never reached the model. The judge's labels still score nothing.
- **The parser:** cancelled ranges read as one claim (4 applications), two claims in one element (2), claims missing
  beside an image (2), double-bracket deletions not read (32 claims), page headers in claim text (13 claims), OCR
  noise in struck text (5 pieces). Nothing in the output warns when a claim number is missing. All 16 picks were
  filed on one day (the rule sorted by date). Fixes are listed in its RESULTS.md, none made.
- **The engine lost on recall** (5 and 9 of 50 against 15) and that was not worked on in round 2.
- **The relevance judge is uncalibrated;** the Recall@10 figures rest on it.
- **History:** the art unit number is still in 92 of 108 commits and on two pushed branches. The current tree no
  longer has it (fixed in round 2). The plan to remove it is [HISTORY-SCRUB-PLAN.md](HISTORY-SCRUB-PLAN.md); nothing
  was rewritten. Until then the repository cannot go public.
- **Not run:** a live deployment, any review by a person of the AI readings, a second model, any repeat run.
