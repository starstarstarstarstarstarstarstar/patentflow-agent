# Checker version 4: what changed, and what it cost

2026-11-25. Dataset patent-chem-v1 0.1.0, labels at commit 2425a8b. The checker is
`patentflow.pipeline.verification.check_fact` (rules only, no model). Version 3 is the old one,
version 4 the new one.

Note, 2026-11-26: the checker is version 5 now (`CHECKER-V5.md`). Nothing on this page was
measured again. Run today with no option, `compare_verifier.py` compares version 3 with the
rules on disk, which are version 5; `compare_verifier.py --new 4` prints the table of this
page (line 2 then names the frozen copy of version 4).

Read this first: **the figures below do not show that version 4 is better.** They show what
moved. Why they cannot show more is in "Limits" at the end.

## Why it changed

`FAILURE-ANALYSIS-1.md` read ten real outputs the labeller accepts and version 3 rejects, and
named five causes, A to E. Version 4 changes four rules, one per cause A to D. Each change began
with a failing test on made-up text (`tests/test_verification.py`, section "verifier version 4").
No test uses text from a benchmark item.

## The four changes

**B. The sentence around the quote.** When a quote lacks words of the statement, the checker
looks in the sentence that holds the quote (`quote_context`). Two things changed.

1. A full stop after one of these abbreviations no longer ends the sentence: wt., vol., e.g.,
   i.e., fig., figs., approx., vs., et al., and ca. and no. when a digit follows.
   Three of them are narrower than the bare letters, because the text is lower case at that
   point and the checker cannot tell "et al." from "the remainder being Al." or "ca. 50 nm" from
   "Mg or Ca.". So "al." counts only after "et", and "ca." and "no." only before a digit.
   "c." and "f." are not on the list: "at 400 °C. The sheet ..." ends a sentence.
2. The sentence is followed for 600 characters either side of the quote, not 300. The context
   still never leaves the sentence that holds the quote.

**A. Framing words.** These words are no longer counted when the statement's content words are
counted: contain, contains, contained, containing, comprise, comprises, comprised, comprising,
include, includes, included, including, have, has, had, having, range, ranges. Nothing else.
Still counted, on purpose: weight, mass, mole, atomic, volume (the basis of a percentage),
preferably (it changes how strong a claim is), and every material, property and unit word.

**C. Negation.** Before: a negation word (not, no, without, free of) in the statement and none
in the quote gave `unsupported`. Now: if every negation word of the statement is written in the
sentence that holds the quote, the verdict is `partial` at most, with the old warning
("negation differs between statement and quote; check the meaning"). If one of them is nowhere
in that sentence, the statement added it and the verdict stays `unsupported`.

**D. A formula that is the subject (owner ruling 2026-11-25).** Before: a formula in the
statement that is not in the quote gave `unsupported`. Now: if the formula is written in the
sentence that holds the quote, the formula check passes and the result carries the warning
"formula taken from the sentence around the quote, not from the quote itself; read the
passage". A formula found in neither still gives `unsupported`.

`VERIFIER_VERSION` is 4. Nothing else in the checker changed.

## Development documents

The ten items were used to design the change, so their seven source documents are development
data: `datasets/patent-chem-v1/sampling/dev_docs_1.json`. Every item from those documents is
development data, labelled or not. Items from all other documents are held out. The package had
no development / held-out split before this (only the `family_id` field that such a split would
use), so the list is a plain file and the comparison script reads it. No general split feature
was built.

## The comparison

One command, no model, a few seconds, the same output on every run:

```
.venv/bin/python benchmarks/evalbench/compare_verifier.py
```

Output on 2026-11-25:

```
Old checker: git 685a9c5, verifier version 3
New checker: src/patentflow/pipeline/verification.py on disk (sha256 0a13547b866a), verifier version 4, context window 600
Dataset: patent-chem-v1; a pass is the verdict `supported`; intervals are Wilson 95%

1. Constructed items, by construction (no human label involved)
                                                 old                          new
  clean items passed                             20 of 20                     20 of 20
  planted faults rejected                        18 of 20                     18 of 20
  verdict changed: 0
  planted faults LOST by the new checker: 0
  planted faults passed by both: con-E036, con-E037

2a. Expert-labelled system outputs from the 7 DEVELOPMENT documents (the fix was designed on these: not evidence)
                                                 old                          new
  items with an expert label (n)                 15                           15
  labeller calls `supported`                     12                           12
    of those, the checker passes                 2 of 12 (0.047 to 0.448)     5 of 12 (0.193 to 0.680)
  checker passes, labeller does NOT say supported 0 of 3 (0.000 to 0.561)      1 of 3 (0.061 to 0.792)
    PASSED AGAINST THE LABEL sys-01f158ebbcdc (label partial): old unsupported -> new supported [B abbreviations]
  verdict changed: 5
    sys-01f0e7651876 (label supported): unsupported -> partial [C negation from the sentence]
    sys-01f158ebbcdc (label partial): unsupported -> supported [B abbreviations]
    sys-a7cbfdd36680 (label supported): unsupported -> supported [B abbreviations]
    sys-a849ef0ffdb6 (label supported): partial -> supported [B window]
    sys-e69555e34c8a (label supported): partial -> supported [A framing words]

2b. Expert-labelled system outputs from ALL OTHER documents (held out)
                                                 old                          new
  items with an expert label (n)                 17                           17
  labeller calls `supported`                     13                           13
    of those, the checker passes                 13 of 13 (0.772 to 1.000)    13 of 13 (0.772 to 1.000)
  checker passes, labeller does NOT say supported 0 of 4 (0.000 to 0.490)      0 of 4 (0.000 to 0.490)
  verdict changed: 0

3. System outputs with no expert label (counts only: nobody has read these)
  items: 128; verdict changed: 15
    partial -> supported: 5
    unsupported -> supported: 10
  of the changed items, 11 are from development documents and 4 from other documents
  changed items by the rule the new verdict depends on (an item can count twice):
    A framing words: 1
    B abbreviations: 9
    B window: 8
    either of: A framing words / B window: 1
  old verdicts: partial 20, supported 65, unsupported 43
  new verdicts: partial 15, supported 80, unsupported 33

4. Rules C and D on all 200 items, whether or not the verdict moved
  C negation from the sentence: fired on 1
  D formula from the sentence: fired on 0
```

Since build step 08 (2026-11-26) the rules live in the ProofLayer engine,
`src/prooflayer/verify/rules.py`, and `src/patentflow/pipeline/verification.py` imports them.
No rule changed and the version is still 4. Run today, the command prints the same 50 lines
except line 2, which now reads `New checker: src/prooflayer/verify/rules.py on disk (sha256
...)`: it names the file the rules are read from. The proof that nothing else moved is in
`docs/prooflayer/VERIFY.md`.

In words:

- **Constructed items.** Nothing moved. 20 of 20 clean items pass and 18 of 20 planted faults
  are rejected, before and after. No planted fault was lost.
- **Development items.** Of the 12 the labeller accepts, the checker passed 2 and now passes 5.
  This is not evidence: the rules were written while looking at these items.
- **One new pass against a label, on a development document:** `sys-01f158ebbcdc`, labelled
  `partial`. Version 3 said `unsupported`, version 4 says `supported`. The rule is B, the
  abbreviation list: the sentence is no longer cut at "(wt. %)", so the checker finds the
  subject words of the statement in front of it. The item has the same statement shape as
  `sys-a7cbfdd36680` (same document, labelled `supported`), so no narrower form of rule B can
  give the two different verdicts. It is reported here and not tuned away.
- **Held-out items.** 17 labelled items. Nothing moved: 13 of 13 accepted items pass before and
  after, and 0 of the 4 the labeller does not accept pass, before and after.
- **Unlabelled items.** 15 of 128 verdicts moved, every one of them to `supported`: 10 from
  `unsupported` and 5 from `partial`. 11 are from development documents and 4 from others.
  Nobody has read these 15 statements. Whether each new pass is right is not known.
- **Rules C and D.** C fired on 1 of the 200 items (the development item it was written for).
  D fired on none.

Over all 160 system outputs, version 3 gave 80 `supported`, 24 `partial` and 56 `unsupported`;
version 4 gives 99, 18 and 43.

## The window: 600

The choice used the development items and the 40 constructed items only:

```
.venv/bin/python benchmarks/evalbench/compare_verifier.py --windows
```

```
Context window, tried on development items and constructed items only
  development documents: 7; their system outputs: 50 (15 with an expert label, 12 of them `supported`)
  window | clean passed | planted rejected | dev: passes of accepted | dev: passes of refused | dev unlabelled passed
  300 | 20 of 20 | 18 of 20 | 4 of 12 | 1 of 3 | 17 of 35
  600 | 20 of 20 | 18 of 20 | 5 of 12 | 1 of 3 | 22 of 35
      sys-63d47b4d8be5: partial -> supported at 600
      sys-97664d8ed163: partial -> supported at 600
      sys-9b5882d8cfce: partial -> supported at 600
      sys-a73132e6a02a: unsupported -> supported at 600
      sys-a849ef0ffdb6: partial -> supported at 600
      sys-c085021b1d1a: partial -> supported at 600
  1200 | 20 of 20 | 18 of 20 | 5 of 12 | 1 of 3 | 22 of 35
```

Chosen: **600**. Reasons:

- 1200 gives the same verdict as 600 on all 90 items, so nothing in the data argues for the
  larger window, and a larger window lets rules C and D reach further too.
- At 300 the verdict depends on where in a long list the quote stands. Four statements of one
  shape about one 497-character sentence got two verdicts: `sys-a7cbfdd36680` passed because its
  quote stands early in the list, and `sys-63d47b4d8be5`, `sys-97664d8ed163` and
  `sys-9b5882d8cfce` were held as `partial` because theirs stand later. At 600 the four agree.
- No constructed item moves at any of the three sizes.

What 600 costs, seen on the same data: `sys-a849ef0ffdb6` and its twin `sys-c085021b1d1a` move
from `partial` to `supported`. Their statement begins "In the primary energization step", which
is in the sentence 300 to 600 characters before the quote and not in the quote.
`FAILURE-ANALYSIS-1.md` read `partial` as the fitting verdict for that item (an added condition,
owner ruling 3); the labeller's label is `supported`. A wider window accepts more conditions of
this kind. Going back is one constant (`CONTEXT_CHARS` in `verification.py`); at 300 the
development figures are 4 of 12 and 17 of 35 in place of 5 of 12 and 22 of 35.

## What it cost

- 19 of the 160 system outputs now pass that did not pass before. 4 have a label (3 the labeller
  accepts, 1 it does not). 15 have none.
- Rule C is a keyword test. If the sentence holds a "not" that negates something else, a
  statement that turns the quote round is now `partial` and no longer `unsupported`. It is
  never `supported`. Pinned by `test_c_a_negation_from_the_sentence_is_never_a_pass`.
- Rule D lets a swapped formula through. Made-up example: the quote is "... contains 5 to 10%
  SiO2", the sentence goes on "and 1 to 3% Al2O3", the statement says "... contains 5 to 10%
  Al2O3". Version 3: `unsupported`. Version 4: `supported`, with the formula warning. Pinned by
  `test_d_known_cost_a_formula_swapped_for_its_neighbour_passes_with_the_warning`. None of the
  20 planted faults has this shape, which is why the table shows no loss.
  **Proposed, not applied:** use rule D only when the quote itself names no formula (the quote
  is a measured value and the formula is its subject). A quote that names another formula would
  then keep the version 3 verdict.
- Rule A: a statement that differs from its quote only in a framing verb is no longer marked
  down for it.

## What is still not fixed

Of the ten items in `FAILURE-ANALYSIS-1.md`: 3 now pass (items 4, 8, 10), 1 moved from
`unsupported` to `partial` (item 1), 6 are as before (items 2, 3, 7, 9 `unsupported`; items 5, 6
`partial`).

- **Cause E** (whose teaching a passage reports). No rule looks at it. Unchanged.
- **Item 9, the item rule D was written for, is still `unsupported`.** The formula stands before
  "at 1070° C. for 10 h" in the same sentence, and the checker cuts the sentence at "° C. ".
  34 of the 200 item passages have a degree unit, a full stop and then a lower-case letter.
  **Proposed, not applied:** do not end a sentence at "° C." or "° F." when the next word starts
  with a lower-case letter. That needs the passage before it is lower-cased, which is a larger
  change than this version.
- **Rule D and the element guard.** The word rule refuses words from the sentence when the
  statement names a two-letter element symbol that the quote does not (version 2, unchanged).
  The symbols inside a formula count. So where D applies, the formula check passes but the
  subject words still do not count, and the verdict is `partial` unless the quote carries 80% of
  the words by itself. **Proposed, not applied:** leave the symbols of a formula found in the
  sentence out of that guard. It would widen the swapped-formula cost above, so it should come
  with the narrower rule D or not at all.
- **Items 3 and 7.** The source text has "0. 2%" (a space inside a number); the sentence is cut
  there and the subject is lost. The statement also says "by weight" where the passage says
  "wt %". Still `unsupported`.
- **Item 2.** The cited passage is 14 characters long. There is no sentence to take words from.
- An abbreviation that is not on the list ("Technol.", "Vac.", "Sci.") still cuts a sentence.
- Found while reading, older than this version, not changed: the checker already ignores "may",
  "can", "about" and "approximately" (`LABEL_WORDS`), so it cannot see "may" turned into "is".
- The older PatentFlow result files under `benchmarks/results/` and `benchmarks/prosecution/`
  carry version 3 verdicts. They were not re-scored.

## Frozen files and the checker of the day

Two dataset files were made from version 3 verdicts: the draw of the 160 system outputs
(`sampling/support_draw.json`) and the recheck list (`sampling/recheck_1.json`). Their build
scripts asked "the current checker", so after this change they could no longer rebuild their own
files. They now ask a frozen copy of version 3,
`benchmarks/evalbench/frozen/verification_v3.py` (loaded and checksum-checked by
`benchmarks/evalbench/checker_versions.py`). The draw, the items and the list are unchanged.

## Limits

- **The held-out group cannot show a benefit.** The development documents are, by definition,
  the documents of every item where version 3 and the label disagreed. So in the held-out group
  version 3 already agreed with the labeller on every accepted item (13 of 13). The group can
  only show harm, and it has 4 items on which harm could show. 0 of 4 has a 95% interval that
  reaches 0.49.
- **The labels are weak evidence.** They come from one labeller who accepted 3 of 6 planted
  faults after two looks (`LABEL-LOG.md`). "The labeller accepts it" is not proof that a
  statement is supported, and "labelled `partial`" is not proof that a pass is wrong.
- **The constructed items do not test the new rules hard.** No constructed verdict moved, and
  no planted fault has the shape rule D lets through.
- **15 new passes are unread.** A real test of version 4 is to label items from documents
  outside the development list, starting with those 15.

## Figures that moved

| Where | Version 3 | Version 4 |
|---|---|---|
| `evalbench run`, expert labels, n = 72: accuracy | 0.611 (0.496 to 0.715) | 0.653 (0.538 to 0.752) |
| same, `supported`: precision | 37 of 37 (0.906 to 1.000) | 40 of 41 (0.874 to 0.996) |
| same, `supported`: recall | 37 of 50 (0.604 to 0.841) | 40 of 50 (0.670 to 0.888) |
| 160 system outputs: supported / partial / unsupported | 80 / 24 / 56 | 99 / 18 / 43 |
| 40 AI-labelled items (provisional, a change detector): accuracy | 0.925 | 0.925 |
| same: citation precision | 0.909 | 0.909 |

The version 3 column of the first three rows is copied from `LABEL-LOG.md`; everything else was
run on 2026-11-25. The last two rows are measured on AI-written labels: provisional, not
validated performance.
