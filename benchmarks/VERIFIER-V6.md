# Verifier version 6: loosened where meaning is kept, then audited on a fresh sample

Written 2026-11-27 (round 2, step 03). Rules: `src/prooflayer/verify/rules.py`,
`VERIFIER_VERSION = 6`. Version 5 is frozen in `benchmarks/evalbench/frozen/rules_v5.py`.
Tests on made-up text: `tests/test_verifier_v6.py`.

## The result in two numbers (AI reading, fresh sample of 40, scored once)

- Of the 34 fresh held-back facts that are correct by the source text, version 6 releases **6**
  (6 of 34, Wilson 95% 0.083 to 0.335).
- Of the 5 fresh held-back facts that are wrong (2) or only partly right (3), version 6
  releases **0** (0 of 5, 0.000 to 0.434).

Read the limits before quoting either number: one reader, and that reader is an AI; 5 bad
items is far too few to show the looser rules are safe; and 28 of the 34 correct facts are
still held back, mostly because the model's quote is not the passage's text word for word.

## 1. The tuning set: the 16 audit facts

The brief's "8 of 16 held-back facts were correct" is the audit of commit 195a71f
(`docs/history/AUDIT.md`). Those 16 facts are the TUNING set (`benchmarks/verifier_v6/tuning_set.json`):
every rule below was shaped on them, so the tuning figure shows the rules do what they were
written for, and nothing more.

| Fact | What held it back under v5 | Loosening (v6 rule) | Keeps meaning? | v5 to v6 |
| --- | --- | --- | --- | --- |
| `F_5b671053ed04` | quote not in passage: the passage has "stencil)." and the quote "stencil." | G: brackets ignored when matching the quote | Yes: a bracket changes no word. Not a full stop or a semicolon, which can join two items | unsupported to supported |
| `F_75d2e872006b` | 3 of 7 words: the rest are in the claim's preamble | H: a whole claim element may take its words from the preamble of the same claim | Yes: an element of a claim says nothing without its preamble | unsupported to supported |
| `F_6364b5aca97f` | stray element "Mn": MnO is the subject of the sentence | I: a formula named before the quote, when the quote names no element itself | Yes, with limits (DEBUGGING-NOTES 17) | partial to supported |
| `F_c2ab62a5163c` | negation read in "but are not limited to" | J: hedge phrases are not negations | Yes: "include, but are not limited to, X" says that X is included | partial to supported |
| `F_85513f46ddb6` | negation read in "without prejudice" | J | Yes, same reason | partial to supported |
| `F_208974257fec` | "adding" and "deleting" against "Added" and "Deleted" | K: verb forms (-ing, -ed, final e) | Yes for these; see the limits | partial to supported |
| `F_857b3526b5b5` | the word "claims" missing | L: "claim" and "claims" are label words in prosecution runs | Yes: the word names what the statement is about, it carries no fact | partial to supported |
| `F_aa8719408a92` | nothing today: version 3 (curly quotes) already released it | none | | supported already |

The other 8 (5 partly right, 3 wrong) stay `unsupported` under version 6. In every one the
quote is not in the passage.

## 2. The rules, and what they could get wrong

- **G, brackets.** Only when no exact match is found, and only for quotes of 20 characters or
  more, the quote and the passage are compared with every `(`, `)`, `[` and `]` removed. The
  check says "found when brackets are ignored" and a warning is added. Limit: "Ca(OH)2" and
  "CaOH2" become the same text.
- **H, claim element and preamble.** The quote must stand between ":" or ";" and ";", "." or
  the end of the passage, and every missing word must be in the claim's text up to
  "comprising" (or "comprises", "consisting of", "consists of"). Limit: a word of the preamble
  of claim 1 can be lent to an element of claim 1 only, but nothing checks that the statement
  uses it in the same role.
- **I, formula subject.** Only when the quote names no element itself; the excused word must be
  a formula longer than a bare symbol and stand in the sentence before the quote. The first
  version was too loose and an existing test caught it (DEBUGGING-NOTES 17).
- **J, hedges.** "but (are|is|being) not (necessarily) limited to", "without (being)
  limit(ed|ation|ing) (to)", "without prejudice". Every other negation is checked as before.
- **K, verb forms.** If a word is not found, its base (without -ing, -ed or a final e; a
  doubled last letter undone when the base has 4 or more letters) is looked for, and the base
  must have 3 letters or more. Limit: it can match words that only look alike ("united" and
  "unit").
- **L, prosecution label words.** "claim" and "claims" join the prosecution label words. Side
  effect, found in the fresh audit (item 11): a label word leaves both sides of the share of
  words, so a short statement can fall from 2 of 4 to 1 of 3, under the bar, and move from
  `partial` to `unsupported`. That happened to one correct fact. It released nothing wrong,
  but it is a change for the worse for that fact.

## 3. Nothing else moved (rule M4)

`compare_verifier.py --old 5`, run on the committed rules (sha256 `92286cdb3af2`):

| Figure | Measured against | v5 | v6 |
| --- | --- | --- | --- |
| Clean constructed items passed | by construction | 20 of 20 | 20 of 20 |
| Planted faults rejected | by construction | 18 of 20 | 18 of 20 |
| Same label as the expert (`evalbench run`) | expert | 47 of 72 | 47 of 72 |
| Expert-labelled verdicts changed | expert | | 0 |
| Unlabelled system outputs moved | counted by script | | 2, both partial to supported |
| Papers, development half: clean passed, faults rejected | by construction | 67 of 67, 66 of 67 | 67 of 67, 66 of 67 |
| Papers, held-out half (scored once each) | by construction | 58 of 58, 54 of 58 | 58 of 58, 54 of 58 |

The two moved items, by AI reading, are both correct: `sys-569d367719b3` ("include, but are
not limited to", rule J) and `sys-1ff6b691a2cb` ("exposing" against "exposed", rule K). The
counts over the 160 system outputs go from 99, 18, 43 to 101, 16, 43; the second-opinion table
in `docs/prooflayer/VERIFY.md` moves from 121 and 104 to 123 and 106. The papers held-out
result of version 6 is `benchmarks/papers/results/held_out_v6.json`.

## 4. The fresh sample

The rule (`benchmarks/verifier_v6/FRESH-SAMPLE-RULE.md`) was written and committed (72f492e)
before any rule changed. Pool: every fact frozen version 5 does not call `supported` in the
saved runs of the landscape benchmark (Q01 to Q16), the prosecution runs, the unseen
prosecution runs and round-2 retrieval Q01 to Q10, leaving out the 16 tuning facts and every
fact from their documents. Pool 580 (15 tuning facts and 103 facts from tuning documents left
out), seed `patentflow-verifier-v6-fresh`, 40 drawn. `draw_fresh.py --check` redraws the same 40.

Each fact was read once against its cited passage, after version 6 was committed. "correct":
the passage says what the statement says. "partly": part of it is not in the passage, or it
says more than the passage. "wrong": the passage says something else. One fact cites a passage
missing from its run and could not be read; it is in neither number.

| Reading (AI) | n | v6 releases |
| --- | --- | --- |
| correct | 34 | 6 |
| partly | 3 | 0 |
| wrong | 2 | 0 |
| no passage | 1 | 0 |

What still holds back the 28 correct facts that stay held back (counted by script, by the
first failed check): the quote is not the passage's text word for word in 13 (a joined quote,
a dropped list item, a comma or semicolon where the quote has a period, an invisible character),
the share of the statement's words in the quote in 12 (one of them, item 11, pushed under the
bar by rule L; one also needs a formula from the sentence), numbers in the passage but not in
the quote in 2 (one is a times sign stored as a lambda), and a negation in 1 ("without
operating"). Loosening the word-for-word match
further would let joined quotes through, and a joined quote can join two things the source
keeps apart; that was not done.

Per item (AI reading; v5 = frozen version 5, v6 = the committed rules):

| # | fact | kind | AI reading | v5 | v6 | note |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `F_412c0dff593c` | prosecution | correct | partial | supported | rule L |
| 2 | `F_02d9a9c21a8c` | prosecution | correct | unsupported | unsupported | the reason is in the passage, not in the quote |
| 3 | `F_203228364c20` | landscape | correct | unsupported | unsupported | source has a comma where the quote ends with a period |
| 4 | `F_1f0daef3ddf0` | landscape | correct | unsupported | unsupported | quote joins two parts of one sentence |
| 5 | `F_2a732d404edb` | prosecution | correct | partial | supported | rule L |
| 6 | `F_89684dfa52a3` | prosecution | correct | partial | supported | rule L |
| 7 | `F_d42678419c33` | prosecution | correct | partial | supported | rule L |
| 8 | `F_fe3474df6f50` | landscape | correct | partial | partial |  |
| 9 | `F_ef5502423341` | landscape | correct | unsupported | unsupported | source has a doubled comma |
| 10 | `F_f36ce9f656dc` | prosecution | partly | partial | partial | the quote is claim text; it does not say the examiner identified anything |
| 11 | `F_c9f8cdba6262` | prosecution | correct | partial | unsupported | rule L lowers the share of words (2/4 to 1/3) |
| 12 | `F_8c9940f5c947` | landscape | partly | unsupported | unsupported | source lists the formula as one of several; the statement says it is the formula |
| 13 | `F_98d886c50363` | prosecution | correct | partial | partial |  |
| 14 | `F_12332a49572a` | landscape | correct | unsupported | unsupported | reference numbers are in the passage, not in the quote |
| 15 | `F_308c45a9914f` | prosecution | correct | unsupported | unsupported |  |
| 16 | `F_e4ad4bebf5c9` | landscape | correct | unsupported | unsupported |  |
| 17 | `F_925860601071` | landscape | correct | partial | partial |  |
| 18 | `F_6aa4c6c0c9af` | landscape | wrong | unsupported | unsupported | 615 Hv is not in the cited passage |
| 19 | `F_2b4b486f3099` | landscape | correct | partial | partial |  |
| 20 | `F_1906ed295e09` | landscape | correct | unsupported | unsupported |  |
| 21 | `F_7ecccf85f6cf` | landscape | correct | unsupported | unsupported | quote leaves out item (a) |
| 22 | `F_829da452744f` | landscape | correct | unsupported | unsupported |  |
| 23 | `F_65436b24fa2e` | landscape | correct | unsupported | unsupported | quote leaves out item (a) |
| 24 | `F_2ca7785457b8` | landscape | correct | unsupported | unsupported |  |
| 25 | `F_f27188238508` | prosecution | partly | unsupported | unsupported | the cited passage ends before the second reference |
| 26 | `F_494c88df7dba` | landscape | correct | unsupported | unsupported | the formula in the source carries an invisible character |
| 27 | `F_a6b521004377` | prosecution | wrong | unsupported | unsupported | the passage gives a 103 rejection; no 112(b) rejection is in it |
| 28 | `F_af740ac694f2` | landscape | correct | unsupported | unsupported | quote joins two parts of a list |
| 29 | `F_7e7b03fcb121` | prosecution | correct | unsupported | unsupported |  |
| 30 | `F_e6eeb4cbee66` | prosecution | correct | partial | partial |  |
| 31 | `F_b3c70204b922` | landscape | correct | unsupported | unsupported | quote leaves out items (a) and (b) |
| 32 | `F_3ab1d957cb6e` | prosecution | correct | unsupported | unsupported |  |
| 33 | `F_1c856cd8ae8a` | prosecution | correct | partial | partial | "without operating" is read as a negation |
| 34 | `F_be0bf9c173a1` | landscape | correct | partial | supported | rule J |
| 35 | `F_67f7d1c665ef` | landscape | correct | unsupported | unsupported | the source gives 250 and, preferably, 300 |
| 36 | `F_678e0a714bd3` | landscape | correct | unsupported | unsupported | the source writes the times sign as a lambda |
| 37 | `F_2a84f7501a86` | landscape | correct | unsupported | unsupported | quote leaves out the outer range |
| 38 | `F_75b5df5797db` | landscape | no passage | invalid_citation | invalid_citation | the cited passage is not in the run |
| 39 | `F_9868d2ef0585` | prosecution | correct | partial | supported | rule L |
| 40 | `F_97c392a2d2e9` | landscape | correct | unsupported | unsupported | source has a semicolon where the quote ends with a period |

## 5. Limits

- Every reading in sections 1 and 4 is an AI's, one pass, no person. Not expert labels.
- The tuning result (7 of 7 still-held correct facts released, 0 of 8 bad ones) is by design.
- 5 bad facts in the fresh sample: the 0 of 5 bound reaches 0.43. It does not show the rules
  are safe on wrong statements; the planted faults (by construction) are the stronger check
  there, and those did not move.
- 17 of the 40 come from landscape runs, 16 from unseen prosecution runs, 7 from round-2 runs.
  4 of the 6 releases are "Claim N was canceled" in prosecution runs (rule L).
