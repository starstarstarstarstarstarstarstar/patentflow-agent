# Label log: patent-chem-v1

What happened while labels were collected, and what that does to the numbers. Facts first;
the proposal at the end waits for the owner.

## Batch 1, first pass (2026-11-25, labeller `expert-1`, guide 1.0)

- 60 items labelled in one sitting of 33 minutes: the 40 constructed items, then 20 system
  outputs. 61 records (one correction). No notes were written. Commit 92c408c.
- Median time between two labels: 10 seconds. 12 labels came less than 5 seconds after the
  one before.

### 1. Sixteen labels are not blind

For 16 items the labeller asked an AI assistant what to press before labelling, and the label
recorded equals the assistant's answer in 16 of 16. Those labels are an AI's reading, confirmed
by the expert, not an independent expert judgment.

Constructed: `con-E003`, `con-E021`, `con-E024`, `con-E026`, `con-E029`, `con-E031`, `con-E032`,
`con-E033`, `con-E034`, `con-E035`, `con-E036`, `con-E039`.
System outputs: `sys-1ce75a6200ef`, `sys-484dc4041dea`, `sys-7435bac96441`, `sys-3ad01ac67860`.

### 2. The built-in control failed on the labels made alone

Constructed items 21 to 40 each carry one planted fault; items 1 to 20 are clean. Of the faulty
items the labeller did alone:

- Caught: 2 of 2 where the page itself announces the fault ("nothing exists at the cited
  address"): `con-E038`, `con-E040`.
- Missed: 6 of 6 where the statement's number, unit, sign or formula differs from the quote and
  only reading finds it. All six were labelled `supported`: `con-E022` (1,200 against 1,000),
  `con-E023` (minus signs dropped), `con-E025` (K against °C), `con-E027` (Wh/kg against mAh/g),
  `con-E028` (formula), `con-E030` (nm against μm). Each took 5 to 10 seconds.
- `con-E037` was labelled `supported` where the older AI label says `partial`; that one is a
  matter of reading, not a miss.

On the 44 items labelled alone, 41 are `supported`. The three that are not are the three the
page flags by itself (two missing passages, one "no match" line).

### 3. What the run prints, and why it is not a result yet

`evalbench run` on these labels: n = 60, accuracy 0.667; for `supported`, precision 32 of 32
(Wilson 95%: 0.893 to 1.000) and recall 32 of 45 (0.566 to 0.823).

- The checker called 6 constructed items `unsupported` that the label calls `supported`. They
  are the six planted faults above: the checker was right and the label is wrong. They count
  against the checker's recall in the figures above.
- Split by how the label was made: alone, n = 44, precision 28 of 28, recall 28 of 41; discussed,
  n = 16, precision 4 of 4, recall 4 of 4. Alone on system outputs only: n = 16, precision 8 of 8
  (0.676 to 1.000), recall 8 of 15 (0.301 to 0.752).
- Precision of 1.000 is weak evidence here: a labeller who answers `supported` 41 times in 44
  cannot contradict a checker that says `supported`.

**Status: pilot. Not a headline result.** The labels stay on file unchanged (the file is
append-only).

### 4. Smaller things seen

- Two system outputs carry a quote that joins two parts of a sentence with the middle cut out
  (`sys-484dc4041dea`, `sys-3ad01ac67860`). Both were labelled `invalid_citation` after
  discussion. The guide has no rule for a condensed quote: candidate for guide 1.1.
- `sys-14cf794a7734` is labelled `unsupported` with reason `quote_not_in_passage`, and `con-E038`
  `invalid_citation` with reason `over_generalised`. The guide pairs `quote_not_in_passage`
  with `invalid_citation` only. The page accepts both combinations.

## Proposed (owner to confirm)

1. Retest all 60 items of batch 1, not 12, at least seven days after 2026-11-25, alone and
   without asking an AI. First pass against retest then gives agreement on 60 pairs (the report
   needs 30 to interpret it), and the adjudication pass settles the disagreements.
2. Report the six planted-fault items the labeller meets alone as an attention check beside
   every expert score.
3. The page should refuse a reason that does not belong to the label.
