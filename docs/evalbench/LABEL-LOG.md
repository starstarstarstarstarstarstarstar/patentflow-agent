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

## Recheck 1 (2026-11-25)

A second look at 20 of the 60 labelled items, on the same day, by the same labeller. Built
because six planted faults were missed in a fast first pass (section 2 above) and the owner
does not want to wait a week to correct plain slips. The guide allows it (section 3: "A plain
slip is corrected with a new record; the old one stays").

**It is a correction pass. It is not the consistency retest.** The retest rule is unchanged:
one item in five, blind, at least seven days after the first label. A second look on the same
day says nothing about how stable the labeller's judgment is over time.

### The rule

Fixed before the first recheck answer, written by `benchmarks/evalbench/build_recheck.py`
into `datasets/patent-chem-v1/sampling/recheck_1.json`:

1. Start from the 60 labelled items of batch 1.
2. Leave out the 16 items of section 1 (labelled after discussion with an AI). 44 remain.
3. (a) Take every remaining item whose label differs from the support verdict of the system
   under test: **13 items** (6 constructed, 7 system outputs).
4. (b) Add 7 of the 31 remaining items where label and verdict agree, chosen by hash with a
   fixed seed: **7 items**. They are there so that being on the list does not say which way an
   item went.
5. Show the **20 items** in a hash-shuffled order, not grouped.

Which item is in (a) and which in (b) is in `sampling/recheck_1_strata.json`. The labelling
page never opens that file, and the labeller should not open it before the recheck is done.

### What the page does

Pass "Recheck" shows the statement, the quote and the cited passage exactly as the first pass
does, with one extra line: "Second look. Compare every number, unit, sign and formula in the
statement with the quote." It does not show the earlier label, the checker's verdict, an AI
label or the group. Each answer is appended as a first-pass record whose `supersedes` names
the labeller's earlier record and whose note starts with `recheck:`. It is written even when
the label is the same as before. No earlier line is changed or removed, and the schema is the
same.

Checked on a temporary copy of the dataset (the real label file was not touched): the keys,
the reason step, undo, and resuming in a new browser session. `evalbench validate`, `run` and
`report` work on a label file that holds recheck records, and each item is still counted once.

### Limits

- **24 items were not looked at again:** the 31 remaining items where label and checker agree,
  minus the 7 on the list. A wrong label that happens to agree with the checker is still there.
- **The 16 labels made after discussion with an AI are untouched.** They are still an AI's
  reading confirmed by the expert.
- **The recheck is blind on the page, not in the labeller's head.** It comes hours after the
  first pass, and section 2 above names the six missed faults and what each one is. If the
  labeller has read it, finding those six again shows that a known fault can be found, not
  that it would have been caught unaided.
- **The guide allows a slip to be corrected, not a change of mind.** Its section 3 says: "Do
  not revise earlier labels to match a later thought. A plain slip is corrected with a new
  record". A misread number, unit, sign or formula is a slip. A different reading of the same
  words is a later thought. The page cannot tell the two apart: it saves both the same way.
  When a label changes for a reason other than a misread, the labeller should say so in the
  note, so that the change can be told from a slip later.
- A label that changes in the recheck replaces the first-pass label in every score. Scores
  computed after the recheck are scores on corrected labels. The first answers stay in the
  file, so both can be compared; no tool that tabulates "changed against confirmed" is built.
- The list was chosen by looking at the checker's verdicts: 13 of the 20 are on it because
  they disagree with the checker. A second look aimed at those items tends to move labels
  toward the checker, so agreement with the checker after the recheck is not an independent
  measure of the checker.
- Three of the 12 batch-1 items in the retest sample are on the list. For a rechecked item the
  seven days of the retest run from the recheck record, as for any corrected label.
- A recheck pair is not used for Cohen's kappa. Only a first pass and a retest make a pair.

**Status when this was written: 0 of 20 rechecked.**
