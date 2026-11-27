# Judge growth set 1: the selection rule and the pass mark, written before the judge runs

Written 2026-11-27 and committed before judge version 2 is run on any item below. After that
single run neither the rule, the items nor the judge is changed. A poor result is reported as it is.

Why this set exists. Judge version 2 passed on 37 held-out expert labels (kappa 0.898, interval
0.740 to 1.000). 37 items give a wide interval, and the owner has closed labelling, so no new
expert label can be had. This set adds items whose truth needs nobody: by construction, or
counted by script. One more group, read by an AI, is reported apart as a weaker figure. None of
these figures is `expert`, and none is ever added to the 37-item figure.

## The items

### Group A: constructed, by construction (`items.jsonl`, `construction.jsonl`)

- Frame: every document of `datasets/patent-chem-v1/corpus.jsonl.gz` (325). None of them holds a
  support item of `patent-chem-v1` (checked by `build.py`: the 84 documents of the 200 support
  items, which include all 34 documents of the judge's two halves, are not in the corpus). A
  document on the private support exclusion list (the one the support draw used) is left out; on
  2026-11-27 it holds no corpus document.
- Passages: sections `description` and `abstract` (claims are left out: numbered claim text is
  not prose a statement would be written from).
- Sentences: `evalbench.planted.sentences` on the passage text, unchanged.
- Kinds: all five of `evalbench.planted.FAULT_KINDS`, unchanged: `number`, `unit`, `entity`,
  `negation`, `added_condition`. Two of them are not one-word swaps (`negation` can add a word,
  `added_condition` adds a clause).
- Draw: for each kind in the order unit, entity, number, negation, added_condition (rarest first,
  so the common kinds do not use up the sentences the rare ones need), every candidate sentence
  not used yet is ranked by `stable_rank("judge-growth-1|<kind>", "<doc_id>|<passage_id>|<sentence>")`
  and taken in that order when `evalbench.planted.plant` gives a fault for it, until 20 are taken.
  At most one sentence per document per kind. Entities for `entity` are `find_entities` over the
  whole document's description and abstract passages.
- Each taken sentence makes two items: clean (the statement is the sentence, word for word) and
  fault (the sentence with the planted change). The quote is the sentence; the passage is its
  passage. 5 kinds x 20 x 2 = 200 items.
- Item ids `jg1-0001` to `jg1-0200` after a seeded shuffle; the id says nothing about the role.

Truth with four labels, by construction, read off the guide's worked calls (GUIDE.md "One hard case
per reason"): clean -> `supported`; `number`, `unit` -> `partial` (C, `wrong_number`);
`added_condition` -> `partial` (D, `over_generalised`); `entity` -> `unsupported` (E, `wrong_entity`);
`negation` -> `unsupported` (A, `negation`). Said before the run: judge version 2 derives its label
from the same worked calls, so the four-label kappa mostly asks whether the model finds the right
one of five faults, not whether the mapping is right.

Known weakness, said before the run: a planted fault can be harmless by accident (a number bumped
in a sentence where it does not matter, an entity swapped for a synonym, a negated sentence that was
already hedged). Those count against the judge. They are not taken out after the run.

### Group B: real model faults counted by script (real-faults-v0 source (b), `script.jsonl`)

All 205 rows, minus rows whose `item_id` is a support item of `patent-chem-v1` (the judge has already
judged those) and rows whose document is in the judge's development half or in
`sampling/dev_docs_1.json`. Truth: every row is a fault (the quote is not in the cited passage after
case, spacing and dash differences are taken out). Two-outcome only. The 51 rows marked
`punctuation_only` (the quote IS there once punctuation is also taken out) are reported apart: the
guide does not say whether a dropped bracket or full stop makes a citation invalid.

### Group C: real model output read by an AI (real-faults-v0 source (c), `ai_reading.jsonl`)

Same exclusions as group B. Truth: Claude's blind reading (`fault` or `correct`). AI reading, the
weakest group: never a headline, never called accuracy, never added to A or B.

Source (a) of real-faults-v0 (the 32 expert-labelled system outputs) adds nothing: all 32 are among
the 72 expert labels the judge has already been scored on.

## The pass mark and what is reported

1. Group A, four labels: Cohen's kappa of the judge against the truth by construction, over all 200
   items. Mark: at least 0.70, the mark of the 37-item rule. A pass is a point estimate at or above
   0.70 with its 95% interval (percentile bootstrap, 2000 resamples, the seed of `evalbench.judge`)
   printed beside it. An item the judge cannot answer is a disagreement.
2. Group A, two outcomes: planted faults rejected (any label but `supported`) out of 100 and clean
   items accepted out of 100, with Wilson 95% intervals, and the same by kind.
3. Group B: faults rejected out of N, Wilson interval, with the `punctuation_only` rows apart and the
   number of rows the judge's code (address check) decided without asking the model.
4. Group C: faults rejected and correct accepted, Wilson intervals, named `AI reading`.
5. Each figure stands beside the 37-item figure (expert, held out: kappa 0.898; constructed: 10 of 11
   planted rejected, 9 of 9 clean accepted). Never merged with it. If version 2 does worse here, that
   is the finding.

The judge: version 2 unchanged (`src/evalbench/judge_v2.py`, prompt version 2, `qwen/qwen3.6-27b`,
temperature 0, seed 0, max tokens 400), run once over groups A, B and C. Its labels score nothing.
