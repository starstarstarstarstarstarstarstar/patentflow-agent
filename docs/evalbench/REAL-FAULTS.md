# The citation checker on real model mistakes (real-faults-v0)

Round 2, step 04, 2026-11-27. Data: `datasets/real-faults-v0/`. Scores: `benchmarks/real_faults/results.json`,
printed by `.venv/bin/python benchmarks/real_faults/score.py`. The checker was not changed in this step and was not tuned on this set.

## Why this set

Every fault set before this one was made by a script that swaps one word (a number, a unit, a name)
in a correct item. A checker that looks for one swapped word scores well on that by construction
(`docs/evalbench/CHECKER-V5.md`). This set holds only what the model really wrote in the 16 stored
landscape benchmark runs. Nothing was planted, generated or edited.

## Where the truth comes from

Three sources, never added together, strongest first:

1. `expert`: the expert's labels on the 32 system outputs of `patent-chem-v1` that have one.
   Faults: `partial` 4, `invalid_citation` 3 (no system output was labelled `unsupported`). Correct: 25.
   4 of the 32 are AI-led labels (LABEL-LOG section 1): 2 faults and 2 correct. Shown with and without them.
2. `counted by script`: the quote is not in the cited passage, even with case, spacing and dashes taken
   out. 205 items. 51 of them differ only in punctuation (a dropped bracket or full stop), so they are
   shown apart. A second check, a number in the statement that the passage gives in no form while the
   quote is found, fired 0 times on the 2,519 items.
3. `AI reading`: I (Claude, an AI) read 60 items drawn by a rule committed before the draw
   (`benchmarks/real_faults/AI-READING-RULE.md`, commit e7b55b8; readings committed in 28ded7d before any
   verdict was joined). 30 from the 73 items a checker held, 30 from the 2,209 both accepted; items of
   sources 1 and 2 left out. Read without verdict or stratum. 7 read as faults, 53 as correct.

"Caught" = the verdict is not `supported` (only `supported` lets a statement into a report).
"Passed" = the verdict is `supported`. Brackets are Wilson 95% intervals.

## Results, version 5 beside the rules on disk (version 6)

| source, cell | v5 | v6 |
|---|---|---|
| expert, faults caught (all 32) | 6 of 7 (0.49 to 0.97) | 6 of 7 |
| expert, faults caught (AI-led left out) | 4 of 5 (0.38 to 0.96) | 4 of 5 |
| of which `partial` | 3 of 4 | 3 of 4 |
| of which `invalid_citation` | 1 of 1 | 1 of 1 |
| expert, correct passed (all 32) | 18 of 25 (0.52 to 0.86) | 18 of 25 |
| expert, correct passed (AI-led left out) | 16 of 23 (0.49 to 0.84) | 16 of 23 |
| script, words differ: `quote_spliced` | 110 of 110 | 110 of 110 |
| script, words differ: `quote_not_in_passage` | 44 of 44 | 44 of 44 |
| script, punctuation only | 51 of 51 | 50 of 51 |
| AI reading, faults caught (raw) | 5 of 7 (0.36 to 0.92) | 5 of 7 |
| of which `entity_not_carried` | 3 of 3 | 3 of 3 |
| of which `number_or_unit_not_carried` | 1 of 1 | 1 of 1 |
| of which `overclaim` | 1 of 3 | 1 of 3 |
| AI reading, faults in the accepted stratum | 0 of 2 caught | 0 of 2 |
| AI reading, correct passed, accepted stratum | 28 of 28 | 28 of 28 |
| AI reading, correct passed, held stratum | 0 of 25 | 1 of 25 |

AI reading, weighted to the frame (each stratum scaled to its size; an estimate): about 159 faults among
the 2,282 drawable items, of which the checker catches 7.6% (both versions); pass rate on correct
items 97.1% (v5) and 97.2% (v6). The estimate rests on 2 faults found among 30 accepted items:
the 95% interval on that rate is 0.018 to 0.213, that is about 41 to 471 missed faults in 2,209.

v5 to v6 on these 297 items: 2 verdicts changed. One script item (`sys-59dc9b5d99d2`) went from
`unsupported` to `supported`: the model's quote ends "rotary stencil." where the passage has "rotary
stencil)."; every word is there. One AI-reading correct item (`sys-1ff6b691a2cb`, "exposing the expandable
material to a recovery condition" as "The expandable material is exposed to a recovery condition") went
from `partial` to `supported` (rule K, verb forms). Nothing was newly rejected.

## What this says

- When the quote is not in the passage, the checker holds it: 154 of 154 where words differ. That is
  close to the checker checking itself, since `quote_in_passage` is one of its own rules. It shows the
  rule works on real output, not that the checker reads meaning.
- When the quote IS in the passage, the faults the model really makes are of a kind the rules do not
  look for. The 2 faults both versions let through are `overclaim`: one alternative out of a list stated
  as the fact ("the liner ... is an organic ALD liner" from a list of four; "a gap of 0.5 mm or more is
  present" from "one or more of states (a) to (e)"). The expert's one missed `partial`
  (`sys-01f158ebbcdc`, a silicon range from a brazing claim) has no failed check either. The one
  `overclaim` both versions caught ("may be performed" stated as "is performed") was held by
  `terms_supported`, a word check, not by any rule about "may"; it was caught, but not for its fault. The script-made
  sets never contain this kind: they change a word, and here no word is changed.
- The checker holds many correct statements. Expert: 7 of 25 correct held (6 by `terms_supported`, one of
  them also by `formulas_supported`; 1 by `negation_consistent`: the statement has "did not", the short
  quote has no negation). AI reading: 25 of the 25 correct items in the held stratum held by v5, 24 by v6.
  On the real output most held statements are correct.

## Where the readers disagree (read before quoting the AI-reading cell)

Three of my seven faults (`entity_not_carried`) are one pattern: the passage is only an alloy line such
as "Cu≤0.6%," and the statement says "The aluminium alloy contains Cu at a maximum of 0.6% by weight".
I read that as a fault: the passage names no alloy and no weight basis. The fourth (`number_or_unit_not_carried`,
marked borderline) is the same question for "by weight". The expert labelled one item of exactly this
pattern `supported` (`sys-33b49bc6a890`, passage "0.1% ≤Si≤0.5%,"). The checker sides with my reading
(`terms_supported` fails). If the expert's reading is right, the AI-reading sample has 3 faults, all
`overclaim`, and the checker catches 1 of them; and 4 more correct items are held. The readings were
not changed after the verdicts were joined; this note is the correction.

## How small each cell is

Every expert cell is under 30 items; the fault cells are 7, 5, 4, 3 and 1. The AI-reading fault cells
are 3, 3, 1 and the accepted-stratum cell is 2. A single item moves these rates by 15 to 50 points.
None of these figures is a headline. The script cells are large (110, 44, 51) but measure one rule.

## Limits

- One model (`qwen/qwen3.5-9b`), one prompt, 16 questions, documents from one archived weekly file.
- The AI reading is one reader, mine, done once. It is not accuracy and is never mixed with the expert labels.
- The frame is the same 16 runs that version 6 was tuned on. Matched by fact id: 8 of the 16 facts of
  the v6 tuning set (`benchmarks/verifier_v6/tuning_set.json`) are in `script.jsonl`, among them
  `sys-59dc9b5d99d2`, the one item v6 newly lets through; none is in `expert.jsonl` or `ai_reading.jsonl`.
  3 AI-reading items (`sys-d179b685abcc`, `sys-ba35580eae8b`, `sys-9afa625aee77`) were also in step 03's
  fresh audit of 40 (scored, not tuned on). So the v6 column is not a held-out figure for the script cells.
- The round 2 live rerun (step 02) is not in the frame: its documents were not screened for privacy.
- No fault kind beyond the three readings and the two script proofs was looked for.

## Reproduce

```
.venv/bin/python benchmarks/real_faults/build.py build   # needs var/patentflow.sqlite3 and the private exclusion file
.venv/bin/python benchmarks/real_faults/score.py --check # needs only the committed files
.venv/bin/pytest -q tests/test_real_faults.py
```
