# Gate version 3: gate 2's sample, labelled by a calibrated AI labeller instead of the owner

Written and committed on 2026-11-28, BEFORE the gate 2 sample is drawn, BEFORE the AI labeller has labelled any
calibration item, and before any gate 2 label exists. It replaces GATE-V2 section 1's "only the owner's labels count"
and nothing else. Everything else in GATE-V2 (checker v8, pool, strata, draw, formulas, scored once) stands.

Why: the owner has labelled 222 items and will label no more (2026-11-28). Those 222 labels become the fixed
reference that any labeller has to match first.

## 1. The labeller

- `claude -p --model opus` (local Claude CLI). It uses the prompt of `benchmarks/verifier_v7/ai_label.py` unchanged and
  guide 1.1 (`datasets/patent-gate-v1/GUIDE.md`), in batches of 10.
- It sees only the statement, the quote and the passage. It sees no verdict, no stratum, no earlier label, no item
  origin.
- One run per item. Its first valid answer is the one used. A batch that fails three times is reported, not retried
  by hand.

## 2. Calibration set (fixed now)

- Every item with an owner (`expert`) label in `datasets/patent-chem-v1` (72) and `datasets/patent-gate-v1` (150).
  The final label per item is used: a record that `supersedes` another replaces it.
- Left out: the 16 patent-chem-v1 items listed as AI-led in `docs/evalbench/label-log-facts.json`
  (`ai_led_items`).
- Correct = `supported`. Wrong = `partial`, `unsupported` or `invalid_citation`.
- **Hard subset** = calibration items that frozen checker v7 releases (`supported`). This is where the gate's
  wrong-pass rate lives, so it gets its own bar.

## 3. Bar the labeller must clear (all three), computed once

1. Cohen's kappa on correct/wrong over the whole calibration set is 0.70 or more.
2. Sensitivity (owner-wrong called wrong) over the whole set is 0.85 or more.
3. On the hard subset, the labeller calls at least 2 of every 3 owner-wrong items wrong, and calls at least 90% of
   owner-correct items `supported`.

Every count is printed with its Wilson 95% interval. The calibration is scored once and written to
`benchmarks/ai_labeler/calibration.json`. A rerun is logged as attempt 2 and does not replace attempt 1.

## 4. If it clears the bar

- The labeller labels gate 2's 150 items once (`labeler_kind: "ai"`).
- The labels go in `datasets/patent-gate-v2/labels/support_ai.jsonl`. They never go in `support.jsonl`. An AI label
  is never relabelled as expert.
- GATE-V2 section 5's formulas are computed on these labels. Then the **corrected** wrong-pass rate and upper bound
  are computed by dividing the observed rate and upper bound by the lower Wilson bound of the labeller's hard-subset
  sensitivity. The labeller misses some wrong facts, and the division adds them back.
- Verdict (GATE-V2 section 6 thresholds) is taken on the **corrected** figures. It is always reported as "AI-labelled,
  calibrated", with kappa and sensitivity printed beside it.

## 5. If it fails the bar

Gate 2 gets no verdict. Checker v8's wrong-pass rate on new data is reported as **unmeasured**, with the
calibration numbers that ruled the labeller out. No owner labels are asked for.

## 6. What this cannot give

- An expert-labelled figure. The best it gives is "an AI labeller that agrees with the owner at the calibrated rate
  found X".
- Protection against an error shape that is in gate 2 but not in the owner's 222 labels.
- Independence: the hard subset holds the 6 gate-1 wrong releases that rule A was built from. Those 6 test the
  labeller, not rule A.
