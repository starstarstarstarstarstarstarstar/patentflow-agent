# The LLM judge for support items: built, measured, failed

Written 2026-11-26. Every figure here comes from `evalbench run` on the real dataset
(`citation_verification.llm_judge` in the result file). A test fails if the verdict or a kappa
in this file stops matching the run (`tests/test_evalbench_judge.py`).

Since build step 08 the judge's prompt and answer shape live in the ProofLayer engine
(`src/prooflayer/verify/judge.py`), which offers the same judge as an optional second opinion;
EvalBench imports them through `src/evalbench/adapters/prooflayer_judge.py`. They are the
same bytes as in the run described here (`tests/test_prooflayer_judge.py` pins their sha256).

**Verdict: FAIL**, by the rule that was fixed before the judge saw any item. The judge's labels
are stored as provisional AI labels and score nothing: no figure in any EvalBench report is
computed with them.

## What the judge is

A support item is a statement, the quote offered as its evidence, and the cited passage. The
judge gives it one of the four labels of the labelling guide and one reason.

- Code: `src/evalbench/judge.py`. Model client: `src/evalbench/llm.py` (one OpenAI-compatible
  client, the answer is a Pydantic model sent as a JSON schema).
- Model: `qwen/qwen3.5-9b` (Q4_K_M), on this machine. Temperature 0, fixed seed.
- It sees the whole labelling guide (`GUIDE.md` 1.0), the statement, the quote and the passage.
  It never sees the checker's verdict and never sees a human label. The run script does not
  open `labels/` and does not run the checker.
- The guide's first question, "is the quote in the cited passage?", is answered by code, not
  by the model: spacing, line breaks and quotation marks are evened out, then the quote must be
  found in the passage. A small model is poor at exact string matching and code is exact. 30 of
  the 200 items were decided this way (`invalid_citation`), without a model call.
- The second question, "does the quote back the whole statement?", goes to the model. It
  writes one short sentence first (kept in the record's note), then the label, then the reason.

## The rule, fixed before the run

Commit a33e4f7 holds the judge and this rule and was made before any benchmark item was
judged. The rule is SPEC decision 7, with two points settled in writing beforehand:

1. Cohen's kappa between the judge and the expert, over the four labels, at least 0.70. It
   must hold on all 72 expert labels and also on the 56 labels that were not AI-led, so the 16
   labels that follow an AI's answer cannot carry a pass.
2. At most 0.10 below the expert's own retest kappa. No retest exists (the owner dropped it;
   the same-day second look at 20 items is not a retest). This half is therefore "not
   measurable": neither met nor failed.
3. An item the judge cannot answer counts as a disagreement. (There was none.)

The prompt was not tuned on any benchmark item. It was tried on two worked examples made from
the guide, to check that an answer comes back in the right shape, and then frozen
(`JUDGE_PROMPT_VERSION = 1`). So all 72 labelled items are unseen test items, and no
development set was split off.

## What was measured

Judge against expert. Kappa is agreement beyond chance: 1 is perfect, 0 is chance.

| Group | Items | Kappa, four labels (95% interval) | Same label (95% interval) | Passes 0.70 |
|---|---|---|---|---|
| All expert labels | 72 | 0.562 (0.411 to 0.705) | 54 of 72, 0.750 (0.639 to 0.836) | no |
| Labels that were not AI-led | 56 | 0.426 (0.229 to 0.619) | 42 of 56, 0.750 (0.623 to 0.845) | no |
| System outputs only | 32 | 0.518 (0.251 to 0.761) | 25 of 32, 0.781 (0.612 to 0.890) | not part of the rule |

Kappa intervals: percentile bootstrap, 2000 resamples of the items, fixed seed. Agreement
intervals: Wilson. The intervals are wide because the samples are small.

Confusion matrix, all 72 (rows: expert label, columns: judge label):

| Expert \ Judge | supported | partial | unsupported | invalid citation | Total |
|---|---|---|---|---|---|
| supported | 40 | 6 | 4 | 0 | 50 |
| partial | 0 | 2 | 5 | 3 | 10 |
| unsupported | 0 | 0 | 3 | 0 | 3 |
| invalid citation | 0 | 0 | 0 | 9 | 9 |

Per label, on all 72: the judge said `supported` 40 times and the expert agreed 40 times; of
the expert's 50 `supported` items the judge accepted 40. The judge never accepted an item the
expert rejected (0 of 22). Every one of the 18 disagreements has the judge on the stricter
side.

With the four labels folded into two (supported or not), kappa is 0.710 on all 72 and 0.595 on
the 56. That is not the rule. It is shown so nobody has to wonder, and it does not change the
verdict.

The judge section of the report on the real dataset, as `evalbench report` draws it:

![The judge section of the real report on 2026-11-26: failed, and its labels score nothing](img/report-judge-failed.png)

### The 40 constructed items, by construction

These need no human label: 20 items were written clean and 20 carry one planted fault.

| | Judge | Checker (version 4), for comparison |
|---|---|---|
| Clean items called supported | 18 of 20 (0.699 to 0.972) | 20 of 20 |
| Planted faults rejected | 19 of 20 (0.764 to 0.991) | 18 of 20 |

- The judge refused two clean items (`con-E001`, `con-E006`), both as `partial`,
  `over_generalised`. Those are judge errors: the items are clean by construction.
- It let one planted fault through (`con-E037`). The checker lets the same item through.
- On the 6 planted faults that only reading finds, which the labeller met alone: the labeller
  caught 0 in the first pass and 3 after a second look. The judge rejects 6 of 6.

## Reading the 18 disagreements

This is an AI's reading of the disagreements, written after the verdict. It is analysis, not
a set of labels, and it changes nothing above.

| What happened | Items | Count |
|---|---|---|
| A planted fault the labeller accepted and the judge rejected. The judge is right by construction. | `con-E025`, `con-E027`, `con-E030` (the three labels known to be wrong), `con-E036` (AI-led) | 4 |
| A clean item the judge refused. The judge is wrong by construction. | `con-E001`, `con-E006` | 2 |
| A planted fault both reject; the labeller says `partial`, the judge `unsupported`. | `con-E023`, `con-E024`, `con-E028`, `con-E031`, `con-E034` | 5 |
| The labeller's own reason is `quote_not_in_passage` but the label is `partial`. The address check gives `invalid_citation`. These are three of the label and reason pairs the label log lists as not fitting. | `sys-0ac5b1c26efc`, `sys-14cf794a7734`, `sys-256602db1132` | 3 |
| A system output the labeller accepts and the judge calls `partial` or `unsupported`. Nobody knows who is right: a system output has no answer by construction. | `sys-01f0e7651876`, `sys-23f685864c8f`, `sys-589f1a2fcd1f`, `sys-a7cbfdd36680` | 4 |

About the last row. On two of the four (`sys-589f1a2fcd1f`, `sys-a7cbfdd36680`) the judge's
own sentence says the quote gives the value but does not name the subject. The guide's owner
ruling C says the passage may supply the subject of a bare-range quote. The judge had that
ruling in front of it and did not apply it: that is a judge error in reasoning, whatever the
right label is. On the other two (`sys-01f0e7651876`, `sys-23f685864c8f`) the judge says the
statement asserts more than the quote carries; for `sys-01f0e7651876` that is also how
`FAILURE-ANALYSIS-1.md` read the item. The checker rejects two of the four as well
(`sys-01f0e7651876`, `sys-589f1a2fcd1f`, both `partial`) and passes the other two.

## Limits

- **The yardstick has a measured miss rate.** The 72 labels come from one labeller who caught
  0 of 6 read-only planted faults in the first pass and 3 of 6 after a second look, and 16
  labels follow an AI's answer (`LABEL-LOG.md`). Agreement with this labeller is not the same
  as being right. Part of the judge's failure is the labeller's (4 of the 18 disagreements are
  the judge being right by construction, 3 are label and reason pairs that do not fit). That
  does not turn the fail into a pass: the rule was fixed first, and the judge has errors of
  its own (2 clean items refused, and on 2 real outputs a reason that owner ruling C rules
  out).
- **The same model wrote what it judges.** All 160 system-output statements were written by
  `qwen/qwen3.5-9b`, and the judge is `qwen/qwen3.5-9b`. A model may read its own wording more
  kindly or more harshly than another reader would. What EvalBench grades on support items is
  the rule-based checker, not this model, but the judge is not independent of the text. No
  second local model was available in this step.
- **One run.** Temperature 0 and a fixed seed, on one machine, one quantisation. The run was
  not repeated, so there is no measure of run-to-run change.
- **Small samples.** 72, 56 and 32 items. The interval of the main kappa runs from 0.411 to
  0.705, so the data cannot tell "clearly bad" from "just under the mark".
- **The address check is code.** 30 labels are a string search, not a model judgment. A quote
  that the extractor shortened or stitched together is `invalid_citation` here even when a
  reader would recognise it (the label log notes that the guide has no rule for a condensed
  quote).
- **No retest reference.** The second half of the rule could not be applied.
- **The 128 unlabelled items** carry judge labels too (90 supported, 16 partial, 4 unsupported,
  18 invalid citation). Nobody has checked them. They are provisional AI labels of a judge
  that failed its calibration.

## What the run cost

200 items in 1,068 seconds on the processor (the graphics card was in use by another job):
170 model calls. Counting the two shape-check calls made before the run, the server read
60,683 prompt tokens (the guide is cached after the first call of each slot) and wrote 5,732. $0 in API charges. That is not $0 in total cost: it used
this machine's electricity and 18 minutes of its time.

## Run it again

```bash
# a model server with an OpenAI-compatible API; this is the one that was used
CUDA_VISIBLE_DEVICES="" ~/ai/llama.cpp/llama-server \
  -m ~/.lmstudio/models/lmstudio-community/Qwen3.5-9B-GGUF/Qwen3.5-9B-Q4_K_M.gguf \
  -c 16384 -ngl 0 -t 16 --host 127.0.0.1 --port 8611 --alias qwen/qwen3.5-9b --reasoning off

EVALBENCH_LLM_BASE_URL=http://127.0.0.1:8611/v1 \
  .venv/bin/python benchmarks/evalbench/run_support_judge.py judge --workers 3
```

The published file `datasets/patent-chem-v1/provisional/support_judge_labels.jsonl` is pinned
in the manifest and is not overwritten: `publish` refuses when it exists. A new judge (another
model, another prompt) is a new prompt version and a new file in a new dataset version.
`evalbench run` then prints the judge line and `evalbench report` draws the judge section,
with no model needed.

## What would have to change for a judge to be usable

Not done in this step, and none of it may wait for the owner:

- A second model as judge, so the judge is not the writer of the statements.
- Labels with a lower miss rate. The 40 constructed items are the only ground truth here that
  does not depend on the labeller; more constructed items with planted faults can be written
  without anyone's labelling time.
- A prompt change is allowed only as a new prompt version, tested on documents that were not
  used to design it (`sampling/dev_docs_1.json` names the development documents of the checker
  work; the 18 disagreements above now count as seen).
