# ProofLayer: verification

Written 2026-11-26 (build step 08). The folder is `src/prooflayer/verify/`.

## What it does, in plain words

A model drafts a statement and offers a quote for it. Verification answers two questions
without trusting the model:

1. Is that quote really in the text it is said to come from, and where exactly?
2. Does the quote carry the statement: its numbers, its units, its formulas, its words, and
   the same yes or no?

The answer is one of four words. `supported`: the quote is there and carries the statement.
`partial`: something is carried and something is not, a person should read it.
`unsupported`: the quote is not there, or a number, unit or formula is not in it, or (since
rules version 5) the statement puts another name or another unit in the place of the quote's.
`invalid_citation`: the text the quote points at does not exist.

## The four files

| File | What it holds |
| --- | --- |
| `rules.py` | The rule-based checker, version 5 (version 4 when this page was first written; what changed is in the section "Version 5" below). `check_support(statement, quote, passage_text)` on plain strings. No model, no network, the same answer every time. |
| `locate.py` | `find_quote(text, quote)`: where a found quote sits in the ORIGINAL text, so a reader can be shown the exact characters. |
| `rule_verifier.py` | `RuleVerifier`: the rules behind the engine's `Verifier` interface (`Claim` in, checked `Claim` out). This is the default verifier. |
| `judge.py` | `JudgeVerifier`: an OPTIONAL second opinion from a language model, and the prompt (`SYSTEM_INTRO`, `JudgeAnswer`) it shares with EvalBench's judge. Off unless an application builds one. |

```python
from prooflayer.verify import RuleVerifier

checked = RuleVerifier().verify(claim, {chunk.chunk_id: chunk})
checked.support        # SupportStatus.supported, partial, unsupported or invalid_citation
checked.checks         # every check with its name, passed or not, and a detail text
checked.evidence[0].spans   # page number and character offsets of the quote, if it was found
```

## The move: what was proven

The rule code was written for PatentFlow (`src/patentflow/pipeline/verification.py`, 584
lines). It was cut out of that file by line number, not retyped. Of the 464 lines moved, 4
differ, and only by two names (`passage.text` became `passage_text`, `fact.quote` became
`quote`). `patentflow.pipeline.verification` now imports every name it used to define, so
PatentFlow, EvalBench, the benchmark scripts and the frozen copy of version 3 call the same
functions under the same names. `VERIFIER_VERSION` is still 4: no rule changed.

Checked on 2026-11-26, before the move and after it:

| Check | Result |
| --- | --- |
| Every verdict, every check with its detail text and every warning, on all 200 benchmark items | The two dumps are the same file (sha256 `273941c2b265...`). Held by `tests/test_verification_moved.py`. |
| `benchmarks/evalbench/compare_verifier.py`, 50 lines of output, against the block printed in `docs/evalbench/CHECKER-V4.md` | 49 lines identical. Line 2 differs, as it must: it names the file the new checker is read from and that file's sha256, and the file is now `src/prooflayer/verify/rules.py`. |
| `compare_verifier.py --windows`, 12 lines | Identical. |
| The 160 system outputs under version 4: 99 supported, 18 partial, 43 unsupported or invalid | Unchanged (`tests/test_evalbench_adapter_patentflow.py`). |
| The engine's `RuleVerifier` against PatentFlow's `check_fact`, item by item, on the 200 items | The same verdict on 200 of 200 (`tests/test_prooflayer_verify.py`). |

"The same verdicts" is what was shown. It is not a claim that the checker is right: how often
it agrees with the expert labels is in `docs/evalbench/LABEL-LOG.md` and
`docs/evalbench/CHECKER-V4.md`, with their limits, and none of those figures moved.

## Version 5 (2026-11-26, after the build)

Everything above this line describes the move, which was made with rules version 4. The rules
changed once since: version 5 adds two checks for a statement that copies its quote and
exchanges one word. Rule E: a name for another name ("DFT" becomes "GGA"). Rule F: another
word right after the same number ("12 kPa" becomes "12 MPa"), which is how a changed unit is
found without a list of units. Both give `unsupported`. Every result carries one more check
at the end, `names_supported`; a changed unit is reported in `units_supported`.

On the 200 patent items no verdict and no warning moved from version 4 to version 5. The
dump of all checks is a different file now (sha256 `6eac2b747dc8...`), for two reasons that
`tests/test_verification_moved.py` spells out item by item: the new check is one more row on
every item, and the unit check of two planted faults that failed before now says more. The
frozen copy of version 4 (`benchmarks/evalbench/frozen/rules_v4.py`) still gives the old dump.

Why the rules changed, what was measured on the papers and what it cost:
`docs/evalbench/CHECKER-V5.md`.

## Generic over document type: what that means and what it does not

`check_support` takes three strings and knows nothing about patents. `RuleVerifier` takes a
`Claim` and `Chunk`s, which any parser and chunker can produce.

The word lists are not universal and do not pretend to be. The unit table, the element table
and the formula pattern come from chemistry. The list of words that only label a statement
holds a few patent words ("publication", "patent"). On a text with no units and no formulas
those checks find nothing to compare and pass. An application adds its own label words:
`RuleVerifier(extra_label_words=frozenset({"examiner", "applicant"}))`.

NOT measured when this was written: the checker on any document type other than the 200
patent items. Since then it was run on fifteen papers, by construction only:
`docs/prooflayer/EVAL.md` section 7 and `docs/evalbench/CHECKER-V5.md`.

## Placing a quote

The rules compare text after evening out spacing, line breaks, capitals and quotation marks.
A citation needs the place in the text as the document wrote it. `find_quote` keeps a map from
each character of the evened-out text back to the original, and the verifier hands the
result to `Chunk.locate`, which turns it into a page number and two character offsets.

The verifier never keeps a position that came in with the claim. It works the position out
from the stored text, or leaves it empty.

Counted on the 200 items: 3 have no passage, 27 have a quote that is not in the passage, 170
have a quote that is. All 170 were placed to the character (the text read back from the span
is the quote). None needed the fallback.

The fallback: for a few rare texts (an accent stored as its own character) the map cannot be
trusted. The verifier then marks the whole chunk and adds a warning that says so. It never
returns a position that may be wrong.

## Several quotes for one statement

PatentFlow's facts have one quote each, and every measured figure is on one-quote items. A
`Claim` may carry several. The rule chosen: each quote is checked ALONE and the best single
verdict wins. Numbers are not added up across quotes. A statement "stirred for 2 hours and
dried at 300 °C" with one quote for each half is `unsupported`; one quote that holds both
halves is `supported`. The check `evidence_used` says which quote decided.

This is the strict reading, and it will reject some true statements. It was chosen because
the looser reading (pool all quotes) is a new rule nobody has measured.
`docs/DECISIONS.md` entry 7.

## The second-opinion judge

READ THIS BEFORE SWITCHING IT ON. The judge is the LLM judge from EvalBench (same prompt, same
answer shape, held to the same bytes by `tests/test_prooflayer_judge.py`). With Qwen 3.5 9B it
FAILED its calibration: kappa 0.562 against the 72 expert labels, 0.70 needed
(`docs/evalbench/JUDGE.md`). It is not evidence that a statement is right.

What it is allowed to do is narrow:

- It is shown only claims the rules already call `supported`.
- If it agrees, nothing changes except a `model_judge` check on the claim.
- If it disagrees, or gives no usable answer in two tries, the claim drops to `partial`:
  "a person should read this".
- It can never raise a verdict. A test tries every answer the judge can give on four kinds of
  claim and checks the verdict is never better than the rules gave.

```python
from prooflayer.verify import JudgeVerifier, RuleVerifier

verifier = JudgeVerifier(RuleVerifier(), client, guide_text)   # name: "rules/5+judge/1"
```

`client` is anything with `model` and `complete(system, user, answer_model, max_tokens)`.
`guide_text` is the labelling guide the judge applies; there is no default, because a judge
with no written guide would be judging by a rule nobody can read.

### What switching it on would do (computed, not run)

The judge's answers on all 200 items already exist
(`datasets/patent-chem-v1/provisional/support_judge_labels.jsonl`: provisional AI, one run,
Qwen 3.5 9B). So the effect can be worked out without calling a model:

```
.venv/bin/python benchmarks/evalbench/second_opinion_effect.py
```

Output on 2026-11-28 under rules version 8. Under version 5 `all 200 items: verdict supported`
read 121 and 104; version 6 passed two more (`benchmarks/VERIFIER-V6.md`), 123 and 106, the
judge keeping both. Version 7 passes ten more, each a quote joined from two pieces of its passage
(`docs/evalbench/CHECKER-V7.md`); the judge drops all ten, so only the first column moves. Two of
the ten carry an expert label made under guide 1.0, which counted every splice as wrong; the
owner's ruling of 2026-11-28 (guide 1.1) accepts both, so "right drops" counts them under
the old guide. Under version 7 the first row read 133 and 106 and the judge dropped 27.
Version 8 (rule A, `docs/evalbench/GATE-V2.md` section 2) holds back 22 of the 133 as
`partial`, each a statement that puts words in front of its whole quote; six carry an expert
label (one `partial`, five `supported`):

```
The second-opinion judge: rules alone against rules + judge
  checker version 8; judge answers read from provisional/support_judge_labels.jsonl (200 items, provisional AI, one run); no model was called

                                                 rules alone                  rules + judge
  all 200 items: verdict `supported`             111                          93
    dropped to `partial` by the judge                                         18

By construction (the 40 constructed items; no human label involved)
  clean items passed                             20 of 20                     18 of 20
  planted faults rejected                        18 of 20                     19 of 20
  clean items the judge takes away: con-E001, con-E006
  planted faults only the judge catches: con-E036

Against the 72 expert labels (limits: docs/evalbench/LABEL-LOG.md); intervals are Wilson 95%
  passes the labeller also calls supported       35 of 37 (0.823 to 0.985)    32 of 32 (0.893 to 1.000)
  labeller-supported items that pass             35 of 50 (0.562 to 0.809)    32 of 50 (0.501 to 0.759)
  same label as the labeller (four labels)       43 of 72 (0.482 to 0.703)    40 of 72 (0.441 to 0.665)

The 18 items the judge drops, one by one where an answer is known
  right drops (the statement is NOT backed): 3: con-E036 (by construction), sys-3ad01ac67860 (expert label), sys-484dc4041dea (expert label)
  wrong drops (the statement IS backed): 2: con-E001 (by construction), con-E006 (by construction)
  no answer known (nobody has labelled them): 13
  note: the labeller called these planted faults `supported`, so the expert rows above count their drop as a loss: con-E036
```

How to read it:

- Under version 6 the judge would hold back 17 of the 123 statements the rules pass; under
  version 7, 27 of 133 (the ten new splices among them).
- Where the answer was known under version 6 (6 of the 17), 2 drops are right and 4 are wrong. It catches one
  planted fault the rules miss and takes away two clean items.
- Every pair of intervals overlaps. This does not show the judge helps and does not show it
  hurts. The point estimates lean towards a loss: 5 fewer good statements pass, for 1 bad
  one stopped among the labelled items.
- So it stays OFF by default. It is there for an application that would rather send more
  statements to a person than let one bad one through, and that accepts the price above.

Limits of this table: it is computed from stored answers, and `JudgeVerifier` itself was not
run over the 200 items (the graphics card was busy with the recorded run of step 05, and the
stored answers come from the same prompt). One run, one model. The 11 dropped items nobody has
labelled are unknown, not wrong. 6 known answers is a very small number.

### One judge, not two

EvalBench's judge and this second opinion are the same judge: one prompt, kept in the engine,
imported by EvalBench through `src/evalbench/adapters/prooflayer_judge.py`. A pipeline that
runs with the second opinion must not then be graded by EvalBench's judge with the same
model. That would be the judge agreeing with itself. `docs/DECISIONS.md` entry 8.

## Not built, not measured

- No model was called in this step. `JudgeVerifier` is tested with a scripted stand-in only.
- The engine has no model client yet (build step 12). Until then the only real client that
  fits is `evalbench.llm.OpenAICompatibleClient`, which the engine does not import.
- PatentFlow still calls `check_fact` on its own data types. It does not yet build `Claim`s and
  call `RuleVerifier` (build step 15).
- Nothing here checks a claim against a table cell or against text read by OCR.
- No type checker runs on this code.
