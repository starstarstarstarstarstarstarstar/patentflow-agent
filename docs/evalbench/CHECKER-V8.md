# Checker version 8: version 7 plus rule A ("added words")

Written 2026-11-28, after `GATE-V2.md` (6570f50) fixed the rule and before the gate 2 runs exist.
Version 7 is frozen as `benchmarks/evalbench/frozen/rules_v7.py` (sha256 `0bd6ed23…4639`, the
same bytes gate 1 locked). Gate 1 is now scored from that copy; a test reruns gate 1 on a copy of
its dataset and gets attempt 1's figures for versions 5, 6 and 7.

## The rule

`words_added_before_quote` in `src/prooflayer/verify/rules.py`. After the quote is found in the
passage: normalise statement and quote as the checker does, strip a final `.`, `;`, `,` or `:`.
If the statement ends with the whole quote and has more words in front, the check
`no_words_added_before_quote` fails, a warning is added ("the statement adds words in front of
the quote; check that the quote is about them"), and the best verdict is `partial`. A prefix of
only `the`, `a` or `an` does not count. Nothing else in the file changed; `VERIFIER_VERSION = 8`.

## What it does on data already seen (development only, NOT a gate result)

| Set | Facts | v7 releases | v8 holds back of those |
| --- | --- | --- | --- |
| Gate 1 sample, owner labels | 150 | 112 (6 wrong) | 6: all 6 wrong, 0 of the 106 correct |
| Gate 1 test pool | 1,144 | 1,057 | 55 (5.2%) |
| Gate 1 tuning pool | 1,270 | 1,183 | 65 (5.5%) |

The first row is the set the rule was found on, so it says nothing about new data. Gate 2 measures
that: its stratum X is exactly the facts this rule holds back.

## Known cost: it overrides two earlier rulings

Rule A does not ask whether the added words are right. So it also holds back statement shapes
that earlier versions accepted on purpose:

- **Version 4, owner ruling 2026-11-25:** a formula or subject that is the sentence's subject may
  come from the passage around the quote ("Na2Ti3O7 showed …" with the quote starting at
  "showed"). Version 8 gives these `partial`.
- **Version 6, rule H:** a claim element stated with its preamble ("A method of manufacturing a
  tile comprises pressing …" with the quote "pressing …"). Version 8 gives these `partial`.
- It also holds back a statement that names earlier work ("Conventionally, …") that rule P of
  version 7 let through.

It does catch the one wrong statement those rulings let through (the test
`d_known_cost`: a wrong formula put in front as a subject). Whether the trade is good is what
gate 2's stratum X answers: of the facts rule A holds back, how many does the owner call correct.
If X is mostly correct, the next version should look at the added words (are they in the
sentence around the quote, as the subject?) rather than at their presence.

## Evidence of the cost already in hand (owner labels, patent-chem-v1)

On the 200 earlier patent items, rule A moves exactly 22 from `supported` to `partial` (every one
fails `no_words_added_before_quote`; without rule A the other checks match version 7 exactly).
Six of the 22 have the owner's label: 1 `partial` (a right hold) and **5 `supported`** (wrong
holds): sys-23f685864c8f, a7cbfdd36680, b7bd0b2b4b63, e69555e34c8a, ef6d611d8581. So on those
labels rule A held back five true facts for one wrong one. This was found after GATE-V2 was
committed; the gate is not changed by it, and stratum X will measure the same thing on new data.

Real faults set: faults caught 4 of 5 -> 5 of 5 (expert, no AI-led), correct passed 16 of 23 ->
11 of 23. Second-opinion table (`docs/prooflayer/VERIFY.md`): rules alone release 133 -> 111.

Also: rule A does not read `extra_label_words`, so "The examiner noted <whole quote>" is `partial`
even when the caller named those as label words.

## Effect on other measured sets (counts recomputed by tests)

See the test changes made with this version (`tests/test_verifier_v8.py`, the updated count
tests and `benchmarks/papers/results/held_out_v8.json`); each moved item fails
`no_words_added_before_quote`.

## Result on the owner's gate 1 labels (2026-11-28; the figure we report)

Gate 2 has no labeller (GATE-V3 calibration rejected the AI, 98e28f2) and the owner labels no more,
so this is v8's measured figure: gate 1's formulas, gate 1's 150 owner labels, gate 1's test pool
(`benchmarks/gate_v2/v8_on_owner_labels.py`).

| Checker | Wrong facts let through (weighted) | Upper bound | True facts released | Verdict (2% limit) |
| --- | --- | --- | --- | --- |
| v7 | 6.0% (6 of 112 released) | 12.9% | 95.3% | FAIL |
| v8 | 0.0% (0 of 106 released) | 4.3% | 95.3% | PASS (PROVISIONAL) |

Caveat, always beside it: rule A was written after seeing the 6 wrong facts, so 0 of 6 is a best case.
Labels rule A did not see (patent-chem-v1) show its cost: of 6 moved facts, 1 wrong held back, 5 true held back.
