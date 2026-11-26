# Failure analysis 1: ten real outputs the labeller accepts and the checker rejects

2026-11-25. Dataset patent-chem-v1 0.1.0, labels at commit 2425a8b, checker
`patentflow.pipeline.verification.check_fact` (verifier version 3, rules only, no model).

After recheck 1 the labeller calls 25 system outputs `supported`. The checker passes 15 of them
and rejects 10. This note names the rule that fired on each of the 10 and says what it shows
about the checker.

**How to read the third column.** "Reading against the guide" is an AI's reading of GUIDE.md
1.0, written to analyse the checker. It is not a label, it changes no label, and it does not
enter any score.

## The ten

| # | Item | Checker | Rule that fired | Reading against the guide | Cause |
|---|---|---|---|---|---|
| 1 | `sys-01f0e7651876` | unsupported | `negation_consistent` | Statement is the whole sentence, quote is five words of it. The rest ("which did not revile cracks") is not in the quote: `partial`, added content. | C |
| 2 | `sys-33b49bc6a890` | unsupported | `terms_supported` 0 of 5 | Quote "0.1% ≤Si≤0.5%," carries the element and the range. The cited passage is those 14 characters and nothing else, so nothing on screen says "aluminium alloy" or "by weight": `partial`. | A |
| 3 | `sys-8ea31c244330` | unsupported | `terms_supported` 1 of 6 | Quote carries Mg and both ranges; the sentence ends "the remainder being Al". `supported` (owner ruling 2). | A |
| 4 | `sys-e69555e34c8a` | partial | `terms_supported` 7 of 9 | Statement is the quote with "The compound has a structure" in front. `supported`. | A |
| 5 | `sys-422e92d2f495` | partial | `terms_supported` 6 of 10 | "In this method" in the quote points at the thermal ALD method named one sentence earlier. `supported` under ruling 2; "thermal" is not in the quote, so `partial` can be argued. | A |
| 6 | `sys-589f1a2fcd1f` | partial | `terms_supported` 3 of 5 | The passage lists "the most common techniques" for making nanotubes and says how this "is usually done". That is an account of known methods: possibly `unsupported`, `background_art` (owner ruling 1). | E |
| 7 | `sys-698e76c8964a` | unsupported | `terms_supported` 1 of 6 | Same sentence and same shape as 3, for Ti. `supported`. | A |
| 8 | `sys-a7cbfdd36680` | unsupported | `terms_supported` 0 of 7 | Quote "(4.2-6.5)% Ti"; the subject and "weight percentage (wt. %)" are earlier in the same sentence. `supported`. | A, B |
| 9 | `sys-a1fc16b3df72` | unsupported | `formulas_supported`, `terms_supported` 4 of 10 | Quote carries the conductivity; the material it belongs to is the subject of the same sentence. `supported` (ruling 2). | D |
| 10 | `sys-a849ef0ffdb6` | partial | `terms_supported` 10 of 13 | Statement adds "In the primary energization step", which the quote does not carry: `partial`, added condition (ruling 3). | none |

Items 1 to 6 were accepted twice by the labeller (first pass and recheck). Items 7 to 10 were
looked at once.

**Count, by that reading.** The rejection is not justified on 6 (items 3, 4, 5, 7, 8, 9; item 5
can be argued). It is harsher than the guide on 2 (items 1 and 2: `unsupported` where `partial`
fits). It matches on 1 (item 10). On 1 (item 6) neither the checker nor the label reflects what
may be the real problem.

So the earlier open question has a first answer: on real outputs the checker is too strict, and
the labeller is also lenient on up to four of the ten (1, 2, 6, 10). Both are true at once.

## The causes

**A. Framing words are counted as content.** `terms_supported` takes every word of three or more
letters that is not in `LABEL_WORDS` and asks how many occur in the quote. For "The aluminium
alloy contains Mg in the range of 0.8% to 1.5% by weight, preferably 0.8% to 1.2%." the terms are
`aluminium, alloy, contains, range, weight, preferably`. A quote written in symbols
("0.8% ≤Mg≤1.5%") contains none of the first five, so the ratio is 1 of 6 and the verdict is
`unsupported`, although the quote carries the element and every number. The same rule turns
"The compound has a structure wherein ..." into `partial` because of "compound" and "has".
Any statement that puts a symbolic range into words fails this way.
`src/patentflow/pipeline/verification.py`, `content_terms` (line 289) and lines 365 to 394.

**B. The sentence around the quote is cut too early.** When the quote lacks words, the checker
looks in the sentence around it (`quote_context`, line 265). Sentences are cut at ". ", so
"(wt. %)" ends the sentence, and the window is 300 characters. Reproduction:

```python
from patentflow.pipeline.verification import normalize, quote_context
p = normalize("The nickel based active brazing material comprises in weight percentage "
              "(wt. %) of (4.5-8.5)% Cr, (4.2-6.5)% Ti, and nickel to balance.")
quote_context(p, normalize("(4.2-6.5)% Ti"))
# '%) of (4.5-8.5)% cr, (4.2-6.5)% ti, and nickel to balance.'   the subject is gone
```

The function's own comment calls a shorter context "the safe direction". It is safe against a
wrong pass; here it produces a wrong rejection. In item 8 the subject is also more than 300
characters before the quote, so the abbreviation alone is not the whole cause.

**C. Negation is a keyword test.** `negation_consistent` (lines 414 to 431) asks whether "not",
"no", "without" or "free of" occurs in the statement and in the quote. In item 1 the "not" sits
in a clause the quote does not cover. The quote is short, not contradicted. The verdict
`unsupported` is right that the statement goes beyond the quote and wrong about why and how far.

**D. A formula in the statement must be in the quote.** `formulas_supported` (lines 401 to 412)
makes any formula missing from the quote an automatic `unsupported`. That catches a changed
formula, which is the point. It also rejects item 9, where the formula is the subject of the
sentence and the quote is the measured value. Owner ruling 2 lets the passage supply the subject.
This is a policy difference between the checker and the guide, not a coding fault.

**E. The checker has no idea whose teaching a passage reports.** Item 6 may be background art.
No rule looks for that, so the checker can only be right about such an item by accident. Out of
reach for a rule-based checker; a candidate for the later judge.

## What this does not show

- Ten items, read by an AI. It names mechanisms. It is not a rate.
- The planted-fault result stands beside it: the same strict rules reject 18 of 20 constructed
  faults, and causes A and D are part of why. Loosening them will cost some of that.

## Before anyone changes the checker

The benchmark is meant to measure the checker. A fix shaped on these ten items and then scored on
the same items proves nothing. So:

1. The source documents of these ten items become development data. A fix is scored on items
   from other documents (SPEC decision 7: split by document, not by item).
2. Each fix starts with a failing test built from made-up text like the reproduction above, not
   from a benchmark item.
3. `VERIFIER_VERSION` goes up, and the report shows the old and the new version side by side,
   including the 20 planted faults.

Proposed order, smallest first: B (stop cutting at known abbreviations such as "wt.", "e.g.",
"Fig."), then A (a short list of framing words: contains, comprises, has, range, weight), then C
(a negation outside the quote's span gives `partial`, not `unsupported`). D waits for a ruling.

**Done 2026-11-25:** B, A, C and D are in checker version 4. What changed, the old-against-new
table and what it cost: `CHECKER-V4.md`.
