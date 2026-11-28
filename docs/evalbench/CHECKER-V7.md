# Checker version 7: what changed, what it measured, what it did not

Written 2026-11-28. Rules file `src/prooflayer/verify/rules.py`, `VERIFIER_VERSION = 7`. Version 6 is frozen at
`benchmarks/evalbench/frozen/rules_v6.py`. The gate that will score version 7 is `docs/evalbench/GATE-V1.md`. It was
committed before this change. **No figure in this file is accuracy:** the tuning labels are AI labels. The owner's
150 blind labels are the only test, and none exist yet.

## 1. The three rules

| Rule | What it accepts or holds back | Why |
| --- | --- | --- |
| T | A quote whose last `.`, `;`, `,` or `:` is not in the passage is found once that mark is dropped (cut quote at least 20 characters). | The model ends a mid-sentence quote with a full stop. Rule G of version 6 refused it. |
| S | A quote made of 2 or 3 verbatim pieces of the passage, in passage order, each at least 3 words. No number may sit at the inner edge of a piece. The text left out may not hold a negation, a limit ("only", "in one example", "comparative example") or a comparison sign. No piece may end on the opener of a closed group ("consisting of", "selected from", "one of"). | Owner ruling 2026-11-28, guide 1.1: a splice is acceptable if it keeps the meaning. |
| P | The passage names earlier work before the quote (a publication number, "conventional", "prior art", "background", "has been proposed", "comparative example"). The statement names none and cites no source (`[47]`, "reported", "according to"). Then the verdict is `partial` at best. | Guide reason `background_art`: the statement presents earlier work as the document's own teaching. |

All statement-side checks (numbers, units, formulas, names, negation) still run on the joined quote. ProofLayer
places a spliced quote as one span per piece (`find_quote_pieces`), not as the whole chunk.

## 2. Tuning, on AI labels only (tuning documents; never the test sample)

200 tuning facts were labelled by the local `claude` CLI under guide 1.1: every fact version 6 holds back, plus
released facts by hash. 150 of them were labelled a second time. The two passes agree on 138. "AI wrong" means
either pass called the fact something other than `supported`. Weighted as the gate weighs (GATE-V1 section 5):
`benchmarks/verifier_v7/tuning_eval.py`.

| | v6 | v7 |
| --- | --- | --- |
| released of the 200 | 86 (6 AI-wrong) | 133 (6 AI-wrong) |
| AI-correct facts held back | 78 | 31 |
| weighted AI wrong-pass estimate | 7.0% | 5.7% |

**Reading: version 7 releases far more true facts, and by the AI reading it would still FAIL the 2% gate.**
Version 6 would fail too. The wrong facts that are still released are wrong in meaning, and no keyword can see that:

- background art with no cue word ("typically involves", "as a specific example");
- "in some embodiments" dropped from the statement;
- a subject added from elsewhere in the passage.

An "embodiment" rule was tried and rejected. It would hold back 1 AI-wrong fact and 18 AI-correct ones.
**The likely way to reach 2% is a second opinion (judge version 2) on the facts the rules release.** That is a
different checker, so it needs `GATE-V2.md` and a new sample. Gate 1 scores version 7 as it is.

## 3. Against what was already labelled

- **The owner's expert labels** (`datasets/patent-chem-v1`, guide 1.0), released facts:
  - Version 6: 40 correct, 1 wrong.
  - Version 7: 40 of 43 (0.814 to 0.976) for the rules alone (`docs/prooflayer/EVAL.md`).
  - The 2 new "wrong" releases are splices: one drops a broader range, one drops another way of curing. Guide 1.0
    counted every splice as `invalid_citation`; ruling 1.1 accepts both.
  - Two other splices cut a closed Markush group to one member. The owner had labelled them `partial`. The
    closed-group guard now holds them back. **The owner should confirm this reading** (section 5).
- **The 200 patent items:**
  - 10 move from `unsupported` to `supported`. All are 2-piece splices, listed in `tests/test_verification_moved.py`.
  - Clean constructed controls 20 of 20 and planted faults 18 of 20, both unchanged.
- **The 160 adapter items:** supported 101 → 111, unsupported 43 → 33, partial 16.
- **Papers:** development half, version 7 equals version 6 (67 of 67 clean passed, 66 of 67 planted rejected).
  Held-out half scored once after the version 7 commit (`benchmarks/papers/results/held_out_v7.json`): 58 of 58
  clean, 54 of 58 planted, the same as version 6. Name and unit swaps: 12 of 12 and 6 of 6.
- **Real faults** (`benchmarks/real_faults/results.json`):
  - Expert labels that were not AI-led: 4 of 5 caught, unchanged.
  - With AI-led labels counted: 6 of 7 under version 5, 4 of 7 under version 7. The 2 it now accepts are splices
    that an AI-led labelling had called `invalid_citation` under guide 1.0.
  - Of the 116 splices the script flags, 81 are accepted, by design.

## 4. The 16 runs of benchmark rerun 2 (counts only)

`benchmarks/verifier_v7/recount.py`, 2,763 facts:

| | supported | partial | unsupported |
| --- | --- | --- | --- |
| v5 | 2,492 | 19 | 252 |
| v6 | 2,496 | 17 | 250 |
| v7 | 2,540 | 65 | 158 |

`partial` rises by 48, the work of rule P. Most of them are in Q10 and Q12, which drop by 9 and 8 released facts.
A released fact is not a correct fact. This table says how much is released, not how much is right.

## 5. Open decision for the owner

A splice that cuts a closed group ("selected from the group consisting of A, B and C") down to one member is held
back. The other reading is that the quote is fine and the statement is wrong. Either way, the fact is not released.
If the owner rules that such a splice keeps the meaning, the guard `_SPLICE_GROUP` comes out, and the change is
version 8.
