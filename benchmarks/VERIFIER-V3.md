# Verifier version 3: quotation-mark style is ignored

**The change.** Documents use curly apostrophes and quotation marks (’ “ ”). A model copying a
quote into JSON usually writes straight ones (' "). Versions 1 and 2 compared the two character
for character, so a word-for-word quote such as `An examiner's amendment to the record appears
below.` was reported as "not in the cited passage". Version 3 folds the curly marks to straight
ones on both sides before every comparison (`normalize` in `pipeline/verification.py`).
Nothing else changed.

**Effect on the stored runs** (`python benchmarks/rescore.py`, no model calls):

| Run set | Facts | Accepted v2 | Accepted v3 |
|---|---|---|---|
| landscape (16 questions) | 2,576 | 2,232 | 2,232 |
| prosecution (3 applications) | 79 | 65 | 68 |

No fact lost its accepted status. The 40-item evaluation set is unchanged (precision 0.909,
recall 1.000; measured on AI-written labels, provisional, pending expert verification).

**The 3 newly accepted facts** are all in application 18522056, Notice of Allowance of
2025-03-10, and each statement is the quoted sentence itself:

- "An examiner's amendment to the record appears below."
- "Authorization for this examiner's amendment was given in an interview with Justin Brask on 2/25/2025."
- "The following is an examiner's statement of reasons for allowance:"

Three facts are too few for a sampled audit. Each was compared with its passage by hand: the
only difference is the apostrophe. The first of them was in the blind audit sample of that run,
where the grader, who did not see the verifier's verdict, had graded it correct.

**Test.** `test_quotation_mark_style_does_not_decide_whether_a_quote_is_found` fails on version 2
and passes on version 3; it also checks that a quote with a different word is still rejected.

**Not changed.** A miscopied character that is not a quotation mark (the model wrote `#` where
the document has `§`) still fails the quote check, as it should.
