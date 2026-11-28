# Sentence check: summary sentences are checked against the quotes they cite

Written 2026-11-28. Code `src/prooflayer/verify/sentences.py` (`SENTENCE_CHECK_VERSION = 1`); PatentFlow calls it
from `patentflow.pipeline.synthesis.validate_sentences`. `rules.py` is locked for gate 1 and was not changed.

## What it does
A summary sentence cites fact ids. Before this, PatentFlow only checked that the ids were allowed and that no number
was missing from the cited quotes. Now every sentence with valid citations must also pass these checks against its
cited quotes:
- numbers;
- each number together with the unit written after it (h = hours, °C = "degrees Celsius", a unit given once for a
  list covers the list);
- units, formulas, element symbols and names;
- no negation the quotes lack.

A sentence that fails is **withheld**, never silently dropped. The report shows it, struck through, with its reasons
(markdown and HTML section 9; JSON `verification.summary_sentences_withheld`). A sentence with a missing or unknown
citation is still dropped and counted, as before. Old runs load with an empty withheld list.

## Measured (constructed controls only: `benchmarks/sentence_check/controls.py`, the 16 runs of rerun 2)
- Real summary sentences: 375. Withheld: 19 (5%). Reasons: name 14, formula 4, quantity 2, unit 1, element 1,
  negation 1. Nobody has judged whether these 19 are wrong.
- Planted faults, one per kind per passing sentence:

| Fault | Caught |
| --- | --- |
| Changed number | 201 of 209 |
| Changed unit | 50 of 50 |
| Added negation | 100 of 100 |
| Changed name | 135 of 135 |

- Unit swaps by kind: nm→μm 30/30, hours→minutes 15/15, mAh/g→mAh/cm2 3/3, MPa→GPa 2/2. Before the quantity rule,
  hours→minutes was 0/15.
- The 8 number misses: in 4 the new number is already in a cited quote; in 4 it is already elsewhere in the sentence.

## Limits
- **No person has labelled any summary sentence.** Every figure above comes from planted faults, which are built to
  be the kind of fault the rule looks for.
- It cannot see a paraphrase that changes meaning without changing a number, unit, symbol, name or negation.
- A negation the sentence drops is not caught.
- It is strict about the source's own typos. In Q11 the patent text reads "500 pm" (a scan error for μm). The
  sentence's correct "500 μm" is withheld.
