# The LLM judge for support items: version 1 failed, version 2 scored on a held-out half

Written 2026-11-26. Two parts, in the order things happened.

- **Part 1, version 1.** Built, measured on all 72 expert labels, failed: kappa 0.562 where
  0.70 was needed. The text of Part 1 is this file as it stood after that run. Its figures are
  untouched.
- **Part 2, version 2.** Why version 1 disagreed with the expert, what was changed, the rule
  fixed before the test, and the result on a half of the items that version 2 was not shaped
  on. **Version 2 verdict: not run yet at this commit.** The judge, its model and its rule are
  frozen here; the held-out half has not been judged.

Neither version scores anything. The labels of both are provisional AI labels: no expert
figure in any EvalBench report is computed with them.

## Part 1. Version 1, as measured (2026-11-26)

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

### What the judge is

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

### The rule, fixed before the run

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

### What was measured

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

#### The 40 constructed items, by construction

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

### Reading the 18 disagreements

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

### Limits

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

### What the run cost

200 items in 1,068 seconds on the processor (the graphics card was in use by another job):
170 model calls. Counting the two shape-check calls made before the run, the server read
60,683 prompt tokens (the guide is cached after the first call of each slot) and wrote 5,732. $0 in API charges. That is not $0 in total cost: it used
this machine's electricity and 18 minutes of its time.

### Run it again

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

### What would have to change for a judge to be usable

Not done in this step, and none of it may wait for the owner:

- A second model as judge, so the judge is not the writer of the statements.
- Labels with a lower miss rate. The 40 constructed items are the only ground truth here that
  does not depend on the labeller; more constructed items with planted faults can be written
  without anyone's labelling time.
- A prompt change is allowed only as a new prompt version, tested on documents that were not
  used to design it (`sampling/dev_docs_1.json` names the development documents of the checker
  work; the 18 disagreements above now count as seen).

## Part 2. Version 2 (2026-11-26)

Version 1 failed. This part says why it disagreed with the expert, what was changed, the rule
version 2 had to meet, and what came out. The order of the commits is the order of this part:
the split first, then the judge and its rule, then one run.

### The split, fixed before any look

Version 1 was tuned on no benchmark item, so all 72 labelled items were test items. Version 2
is shaped on real disagreements, and a judge scored on the items it was shaped on shows
nothing. So the 72 expert-labelled items were cut into two halves by source document before
any item was read (commit 86ef12d, `sampling/judge_split_2.json`).

| Half | Items | Documents | Constructed | System outputs | AI-led | Not AI-led | Clean | Planted fault |
|---|---|---|---|---|---|---|---|---|
| Development | 35 | 10 | 20 | 15 | 5 | 30 | 11 | 9 |
| Held out | 37 | 24 | 20 | 17 | 11 | 26 | 9 | 11 |

The rule, in words (`src/evalbench/judge_split.py`; `benchmarks/evalbench/split_judge.py
--check` compares the file with it):

1. A document whose labelled items are system outputs is development when it is one of the
   seven documents of `sampling/dev_docs_1.json` (the checker was designed on them, so they
   count as seen), and held out otherwise.
2. The documents of the constructed items are sorted by id as plain text and taken in that
   order. Each goes to the half that holds fewer constructed items at that moment; a tie goes
   to the held-out half. (Taking every second document would have given 27 against 13,
   because one document holds 13 of the 40 constructed items.)

The rule reads document ids, the kind of an item and counts. It reads no statement, no quote,
no passage, no label and no judge answer. No document is in both halves.

What was known about held-out items before the split, said plainly:

- The label log and Part 1 above name some items and their labels (the 16 AI-led items, the
  six planted faults the labeller missed, four label and reason pairs that do not fit, two
  clean items version 1 refused). Those two texts were read before the split, as background.
  Some of the named items are in the held-out half.
- The section "Reading the 18 disagreements" in Part 1 was not read while version 2 was made.
- Part 1 prints version 1's table for all 72 items. Taking away the development half's table
  gives the held-out half's table for version 1. So how version 1 did on the held-out half as
  a whole could be worked out. No held-out statement, quote, passage, label or judge record
  was opened before the one scoring run.

### Why version 1 disagreed

On the development half version 1 gave the expert's label on 24 of 35 items (kappa 0.432). The
11 disagreements were read one by one and sorted into four kinds
(`benchmarks/evalbench/judge_halves.py development` prints the list with a reason for each).

| Kind | Count | Items |
|---|---|---|
| (a) The judge is wrong by the guide | 6 | `con-E001`, `con-E006`, `sys-589f1a2fcd1f`, `sys-a7cbfdd36680`; and, for the grade only, `con-E023`, `con-E024` |
| (b) The expert label is doubtful or known to be wrong | 3 | `con-E025`, `con-E030`, `sys-01f0e7651876` |
| (c) The code step decided it | 2 | `sys-0ac5b1c26efc`, `sys-256602db1132` |
| (d) The guide leaves it open | 0 alone | it is part of `con-E023`, `con-E024` and of both (c) items |

**(a) The judge punished a statement for saying less than its quote.** `con-E006` is clean by
construction. The quote is "calcination at 745° C. for 10 h in a tube furnace under a nitrogen
atmosphere", the statement "Calcination at 745° C. for 10 h under a nitrogen atmosphere".
Version 1 called it `partial`, because the statement "omits the 'tube furnace'". The guide
asks whether the quote backs the statement. It does not ask the statement to repeat the quote.
`con-E001` is the same mistake.

**(a) The judge wanted the subject inside the quote.** `sys-a7cbfdd36680`: the quote is
"(4.2-6.5)% Ti", one entry of a list in a sentence that begins "A nickel based active brazing
material ... comprising in weight percentage". Version 1 called the statement `unsupported`
because the quote "lacks the subject phrase". The owner ruled the other way (guide, worked
call C): the passage may supply the subject of a bare value. `sys-589f1a2fcd1f` is the same.

**(a) and (d) The grade of a wrong number.** `con-E024` says 12 h where the quote says 10 h.
The judge and the expert both reject it with the reason `wrong_number`; the judge chose
`unsupported`, the expert `partial`. The guide's only worked call for a wrong number (C) is
`partial`, and its label table calls `partial` "less exact". But the guide never says in
words which label a wrong number takes, so the model had to guess. `con-E023` is the same.

**(b) Two labels are wrong by construction.** `con-E025` gives 745 K where the quote says
745° C.; `con-E030` gives nm where the quote says μm. Both carry a planted fault, the expert
accepted both twice (`LABEL-LOG.md`), and the judge rejected both. No honest change to the
judge can make these two agree, and none was tried.

**(b) One label goes against an owner ruling.** `sys-01f0e7651876` says the samples were
tensile tested "after standard radiographic examination, which did not" show cracks. The
quote is "tensile testing at 927° C. (1700° F.)". The examination is in the passage, not in
the quote. Owner ruling D calls that `partial`, `over_generalised`, which is what the judge
said. The expert said `supported`, twice.

**(c) and (d) A shortened quote.** In `sys-0ac5b1c26efc` the quote is the opening words of a
claim joined directly to its item (g), with items (a) to (f) cut out. The code looks for the
quote as one piece, does not find it, and answers `invalid_citation`. By the letter of the
guide that is right: the quote as given is not in the passage. The expert wrote the reason
`quote_not_in_passage` (so the expert saw the same thing) but the label `partial`, a pair the
guide rules out. Two other shortened quotes were labelled `invalid_citation` after discussion
with an AI (`LABEL-LOG.md`). The guide has no rule for a shortened quote, and the key answers
it both ways. **The code step was read and no fault was found in it, so it was not changed.**
Teaching it to accept a stitched quote would have been a new rule that the guide does not
contain, chosen to match some labels and contradict others.

**What this means for the bar.** Take the expert's own labels on the development half and
replace five of them by what the guide or the construction says (the three (b) items and the
two (c) items). That is a judge that follows the guide and agrees with the expert everywhere
else. Against the expert it scores kappa 0.697 on all 35 items (30 of 35 the same label) and
0.531 on the 30 that were not AI-led. Both are under 0.70. So on the development half the bar
could not be reached by following the guide. This is a side figure. It rests on an AI's
reading of the guide that nobody checked, on 35 items, and it changes neither the rule nor
the verdict.

### What changed in version 2

1. **The model no longer chooses a label.** It answers five yes-or-no questions, one for each
   reason in the guide's table, in the guide's order. Code turns the answers into the label
   (`label_from_answers` in `src/evalbench/judge_v2.py`): five times no is `supported`;
   otherwise the first yes is the reason, and the reason gives the label the way the guide's
   worked calls do (negation, background art and wrong entity are `unsupported`; wrong number
   and over-generalised are `partial`). This removes the guess about the grade.
2. **The reading rules stand in front of the questions.** Start from the statement, not from
   the quote. The statement may say less than the quote, never more. The passage supplies the
   subject of a bare value, but every number, unit, material and condition must be in the
   quote itself. Wording may differ; numbers, signs and units may not. These are the guide's
   question 2 and owner rulings B, C and D, said once more where a small model cannot miss
   them.
3. **Seven made-up worked examples**, one for each rule and reason. None is a benchmark item.
   A test reads all 200 items and fails if a statement or a quote of the dataset is found in
   the prompt.
4. **An answer that contradicts itself is asked about once more.** Seen on a made-up probe,
   not on a benchmark item: the model wrote what the quote did not carry and then answered no
   five times. Code now notices a named gap with five noes, shows the model its own words and
   asks once more. If the second answer is the same contradiction, the label is `partial`
   with the reason `other` and the model's words in the note.
5. **A larger model.** `qwen/qwen3.6-27b`, the 4-bit file (Q4_K_M, 17.48 GB), temperature 0,
   seed 0, context 16384, in LM Studio on the graphics card. Chosen on development data only,
   by a rule set before the comparison: more development items with the expert's label wins;
   on a tie, more made-up probes with the wanted label; on a second tie, the old model.

| Model (same version 2 prompt) | Development: same label as the expert | Made-up probes: wanted label | Probes: clean accepted, faults rejected |
|---|---|---|---|
| `qwen/qwen3.5-9b` (Q4_K_M), the model of version 1 | 29 of 35 | 23 of 24 | 8 of 8, 16 of 16 |
| `qwen/qwen3.6-27b` (Q4_K_M), **chosen** | 29 of 35 (the same 35 labels) | 24 of 24 | 8 of 8, 16 of 16 |
| `mistralai/magistral-small-2509` (Q4_K_M) | 28 of 35 | 21 of 24 | 5 of 8, 16 of 16 |

The two Qwen models gave the same label on every development item, so on this half the gain
over version 1 comes from the way the judge is asked, not from the bigger model. The 27B
model was run a second time on the development half: 35 of 35 labels the same.

**The probes** (`benchmarks/evalbench/judge_probes.py`) are 24 made-up items, 8 clean and 16
with one fault each, the right answer known by construction. They exist because the
development half is lopsided: 26 of its 35 items are `supported` and it holds no background
art item at all, so a prompt that drifted into saying yes to everything would not show there.
The first draft of the prompt missed two probes (a reagent called a component of the product;
an earlier patent document's method). The wording of two questions was sharpened, and point 4
was added. The development labels were the same 35 in every draft. The probes are a
development tool: no figure from them is a result on real data.

**What was not changed:** the guide (version 1.0, fixed), the expert labels, the address check
(the same function as in version 1), what the model is shown (the guide, the statement, the
quote, the passage; never the checker's verdict, never a human label).

**What version 2 was not allowed to learn:** the labeller's mistakes. The prompt says that a
changed unit is a wrong number, which is the guide's rule, although three expert labels say
the opposite. A test pins that. Nothing in the prompt was written to make `con-E025` or
`con-E030` agree, and they do not: version 2 rejects both.

**The engine's second opinion is not touched.** `prooflayer.verify.judge` still holds version 1
(`JUDGE_PROMPT_VERSION = 1` there, its bytes still pinned by a test), and the effect of that
second opinion was measured with version 1 (`docs/prooflayer/VERIFY.md`). Version 2 lives in
EvalBench (`src/evalbench/judge_v2.py`, `JUDGE_PROMPT_VERSION = 2`). Moving it into the engine
would be a new step with its own measurement.

### The rule of version 2, fixed before the held-out run

Written in `src/evalbench/judge_v2.py` and committed before the held-out half was judged. The
bar is the bar of version 1. Nothing was loosened.

1. Cohen's kappa between the judge and the expert, over the four labels, at least 0.70 **on
   the held-out half**. It must hold on all 37 held-out expert labels and also on the 26 that
   were not AI-led.
2. The gap to the expert's own retest kappa stays "not measurable": no retest exists.
3. An item the judge cannot answer counts as a disagreement.
4. The development half decides nothing. Its figures are shown under the words "tuned on, not
   evidence".
5. The held-out half is scored once. The judge is not changed after that score.

Said beside the rule, before any result: 37 items give a wide interval, about 0.2 to either
side of the kappa. A pass is a point estimate at or above 0.70 with that interval printed
beside it. It is not proof that the true agreement is above 0.70, and a fail by a small
margin is not proof that it is below.

Two side figures were also fixed before the run. Neither is the headline and neither can
turn a fail into a pass:

- **Without the three labels known to be wrong.** The label log names three expert labels
  that accept a changed unit on an item built to carry that fault: `con-E025`, `con-E027`,
  `con-E030`. Two are in the development half and one is held out. The figure leaves them
  out. The list comes from the label log and was not added to.
- **The judge against construction**, on the 40 constructed items, per half: clean items
  accepted, planted faults rejected. No human label is used.

### What was measured

Not run yet at this commit. This section is filled in by the commit that holds the run.
