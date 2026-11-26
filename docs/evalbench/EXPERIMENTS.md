# Experiment tracking and comparison

What this is: a list of every run (`evalbench runs`) and a command that holds two of them
side by side and says whether the difference is larger than the noise (`evalbench compare`).
Why it is a text file and not MLflow: [`docs/DECISIONS.md`](../DECISIONS.md), entry 1.
Everything below was run on 2026-11-26 (the compared runs were made at commit 9d53cf3); the
tables are pasted from the command's own `--markdown` output, no number was typed by hand.

## The commands

```
.venv/bin/evalbench run                       # scores, writes the result, adds one line to the registry
.venv/bin/evalbench runs                      # the registry: one run per line, with the settings that differ
.venv/bin/evalbench runs --add FILE.json      # register a result made before the registry existed
.venv/bin/evalbench compare RUN_A RUN_B       # side by side; B - A is the difference shown
.venv/bin/evalbench compare RUN@keyword_question RUN@vector_search    # two retrievers of ONE run
.venv/bin/evalbench compare RUN_A RUN_B --markdown        # a table to paste into a document
.venv/bin/evalbench compare RUN_A RUN_B --json OUT.json   # the same as data
.venv/bin/evalbench report RESULT.json --compare RUN_A RUN_B   # adds the comparison section to the page
```

`RUN` is a run id, the unambiguous start of one, or the path of a result file.

## The registry

`var/evalbench/runs/index.jsonl`, one JSON line per run, appended by every `evalbench run`
(both tiers). The fields: `id`, `tier`, `started_at`, `created_at`, `dataset` (name, version, sha256 of the
manifest), `adapter`, `config`, `model` (or `model_note` saying that no model was called),
`git_commit`, `git_dirty`, `complete`, `repeats`, `is_result`, `result_path`,
`result_sha256`, `registered_at`. It holds no score: the result file is the evidence.

Four things to know:

1. The id is made from what the run WAS (tier, the time it began, dataset, adapter, settings,
   commit), not from what it scored. A recorded run keeps one id from its first repeat to its
   last (DEBUGGING-NOTES 23 is the bug that taught this). Example: `rep-20261126T084524Z-99e037`; `rep` = reproducible, `rec` =
   recorded.
2. The registry keeps its own copy of each result (`var/evalbench/runs/<id>.json`), because
   `evalbench run` writes to the same default path every time.
3. The file is append-only. A recorded run registers after every repeat under the same id and
   the last line wins, so a run that died is listed as UNFINISHED.
4. `var/` is not in git. The registry is the record of this machine. A recorded run started
   before the registry existed is added with `evalbench runs --add FILE`.

## How a difference is read

Two numbers that differ are not yet two systems that differ. Each row of a comparison gets
one of these readings, and the output says which rule gave it:

| Reading | Meaning |
|---|---|
| no difference | The two figures are the same, item by item or question by question where that is known. |
| inside the noise | The difference is NOT shown to be real. It is not shown to be zero either. |
| outside the noise | The difference is larger than the rule below explains by chance. |
| changed | An exact count on fixed items moved (planted faults rejected). Real for those items, no interval. |
| noise not measured | A recorded run with fewer than 2 repeats, or a figure with no interval. |
| not comparable | One side has no value (for example: awaiting expert labels). |

The rules, sharpest first:

1. **The same questions on both sides** (two retrievers): the difference is taken question by
   question, and a bootstrap over the questions (2000 resamples, fixed seed) gives its 95%
   interval. Inside the noise = the interval contains 0.
2. **Recorded runs** (a model, repeated): inside the noise = the ranges of the repeats
   overlap. With 3 repeats a side, ranges that do not overlap still happen by chance 1 time
   in 10 when nothing changed: there are 20 ways to deal 6 values into two hands of 3, and 2
   of them put all the high ones in one hand. So "outside the noise of 3 repeats" is a hint.
3. **The same items judged by both runs** (two checkers on the 72 labelled items): only the
   items where exactly one run agrees with the label count. If the two were equally good, each
   such item would be a coin toss; the exact McNemar test gives the chance of a split at least
   that uneven. Outside the noise = under 0.05. Five items better and none worse is 0.0625:
   still inside.
4. **Otherwise, two 95% intervals**: inside the noise = they overlap. A cautious rule: it can
   call a real difference noise.

The kind of a figure (`expert`, `by construction`, `provisional AI`) is printed on every row.
A comparison never turns a provisional figure into a result.

## Two controls first: comparisons where nothing should be found

A tool that reads differences has to be shown reading none where there is none.

1. **The same system, run twice** (checker version 4 at commit 6b76fbb and again at 9d53cf3;
   `evalbench compare rep-20261126T084153Z-6bbd6b rep-20261126T084524Z-99e037`). The only
   setting that differs is `git_commit`. Of 12 rows: 9 read "no difference", 3 read "not
   comparable" (awaiting expert labels), none reads anything else.
2. **The one recorded run, against itself, while unfinished** (`rec-20261126T075851Z-4cd51c`,
   1 of 3 repeats on the disk). The output warns UNFINISHED on both sides and all 10 rows read
   "noise not measured": one repeat has no range, so the tool refuses to call two equal
   numbers "no difference". This is the only time the repeats rule has met a real run.

## Demonstration 1: checker version 3 against version 4

No model, no new label: the same system with the old checker (the frozen copy, through
`benchmarks/evalbench/checker_v3_adapter.py`) and with the current one.

```
.venv/bin/evalbench run --out var/evalbench/step06/checker-v4.json
PYTHONPATH=benchmarks/evalbench .venv/bin/evalbench run \
    --adapter checker_v3_adapter:PatentFlowCheckerV3 --out var/evalbench/step06/checker-v3.json
.venv/bin/evalbench compare rep-20261126T084527Z-a326aa rep-20261126T084524Z-99e037 --markdown
```

A = `rep-20261126T084527Z-a326aa`, B = `rep-20261126T084524Z-99e037`

- differs: `config.support_judge`: frozen copy of the checker, version 3 (benchmarks/evalbench/frozen/verification_v3.py; rules, no model) -> patentflow.pipeline.verification.check_fact (rules, no model)
- differs: `config.verifier_version`: 3 -> 4

| Measure | Measured against | A | B | B - A | Reading |
|---|---|---|---|---|---|
| Support verdicts: accuracy against expert labels | expert | 0.611 = 44 of 72 (0.496 to 0.715) | 0.653 = 47 of 72 (0.538 to 0.752) | +0.042 | inside the noise |
| Support verdicts, 'supported' precision: of the items it calls supported, how many the expert does | expert | 1.000 = 37 of 37 (0.906 to 1.000) | 0.976 = 40 of 41 (0.874 to 0.996) | -0.024 | inside the noise |
| Support verdicts, 'supported' recall: of the items the expert calls supported, how many it lets through | expert | 0.740 = 37 of 50 (0.604 to 0.841) | 0.800 = 40 of 50 (0.670 to 0.888) | +0.060 | inside the noise |
| Constructed controls: clean items passed | by construction | 20 of 20 | 20 of 20 | +0 | no difference |
| Constructed controls: planted faults rejected | by construction | 18 of 20 | 18 of 20 | +0 | no difference |
| Support verdicts: accuracy against AI-written labels (a change detector only, never a result) | provisional AI | 0.925 = 37 of 40 (0.801 to 0.974) | 0.925 = 37 of 40 (0.801 to 0.974) | +0.000 | no difference |
| Retrieval, keyword_question: mean pooled Recall@10 against expert grades | expert | awaiting expert labels | awaiting expert labels |  | not comparable |
| Retrieval, keyword_planned_terms: mean pooled Recall@10 against expert grades | expert | awaiting expert labels | awaiting expert labels |  | not comparable |
| Retrieval, vector_search: mean pooled Recall@10 against expert grades | expert | awaiting expert labels | awaiting expert labels |  | not comparable |
| Retrieval, keyword_question: mean pooled Recall@10 against provisional AI grades (AI-written, unreviewed questions) | provisional AI | 0.871 (0.748 to 0.972) | 0.871 (0.748 to 0.972) | +0.000 (+0.000 to +0.000) | no difference |
| Retrieval, keyword_planned_terms: mean pooled Recall@10 against provisional AI grades (AI-written, unreviewed questions) | provisional AI | 0.788 (0.623 to 0.939) | 0.788 (0.623 to 0.939) | +0.000 (+0.000 to +0.000) | no difference |
| Retrieval, vector_search: mean pooled Recall@10 against provisional AI grades (AI-written, unreviewed questions) | provisional AI | 0.852 (0.731 to 0.958) | 0.852 (0.731 to 0.958) | +0.000 (+0.000 to +0.000) | no difference |

How each reading was made:
- the same items, item by item: only the items where exactly one run agrees with the label count (exact McNemar test); outside the noise = p under 0.05 (72 items: only A agrees on 0, only B on 3, p = 0.250). Used for: Support verdicts: accuracy against expert labels.
- the two 95% intervals overlap or not; both runs score the same items, so this is a cautious reading that can call a real difference noise. Used for: Support verdicts, 'supported' precision: of the items it calls supported, how many the expert does; Support verdicts, 'supported' recall: of the items the expert calls supported, how many it lets through.
- the two figures are equal. Used for: Constructed controls: clean items passed; Constructed controls: planted faults rejected.
- the same items, item by item: only the items where exactly one run agrees with the label count (exact McNemar test); outside the noise = p under 0.05 (40 items: only A agrees on 0, only B on 0, p = 1.000). Used for: Support verdicts: accuracy against AI-written labels.
- one side has no value. Used for: Retrieval, keyword_question: mean pooled Recall@10 against expert grades; Retrieval, keyword_planned_terms: mean pooled Recall@10 against expert grades; Retrieval, vector_search: mean pooled Recall@10 against expert grades.
- difference per question, 95% bootstrap interval over the questions; inside the noise = the interval contains 0 (12 questions). Used for: Retrieval, keyword_question: mean pooled Recall@10 against provisional AI grades; Retrieval, keyword_planned_terms: mean pooled Recall@10 against provisional AI grades; Retrieval, vector_search: mean pooled Recall@10 against provisional AI grades.

**What it shows.** Version 4 agrees with the expert on 3 more of the 72 items and on none
fewer. Three items one way and none the other happens by chance 1 time in 4 (p = 0.250), so
the gain is inside the noise. The planted-fault controls did not move.

**What the test cannot know, and matters more.** All 3 items that changed sit in the 7
development documents, the ones read to design version 4 (checked on 2026-11-26 against
`sampling/dev_docs_1.json`). So even a small p here would not show that version 4 is better
on documents it was not designed on. This agrees with `CHECKER-V4.md`, which reached "not
shown to be better" by another route (`benchmarks/evalbench/compare_verifier.py`).

## Demonstration 2: the three retrievers, on the provisional judgments

One run holds all three retrievers, so they are compared inside it with `RUN@retriever`.
There is no hybrid retriever in the repository yet (it belongs to the ProofLayer engine), so
there is none in this table.

A = `rep-20261126T084524Z-99e037@keyword_question`, B = `rep-20261126T084524Z-99e037@vector_search`

- differs: `retriever`: keyword_question -> vector_search

| Measure | Measured against | A | B | B - A | Reading |
|---|---|---|---|---|---|
| Retrieval, the chosen retriever: mean pooled Recall@10 against expert grades | expert | awaiting expert labels | awaiting expert labels |  | not comparable |
| Retrieval, the chosen retriever: mean pooled Recall@10 against provisional AI grades (AI-written, unreviewed questions) | provisional AI | 0.871 (0.748 to 0.972) | 0.852 (0.731 to 0.958) | -0.019 (-0.155 to +0.103) | inside the noise |

How each reading was made:
- one side has no value. Used for: Retrieval, the chosen retriever: mean pooled Recall@10 against expert grades.
- difference per question, 95% bootstrap interval over the questions; inside the noise = the interval contains 0 (12 questions). Used for: Retrieval, the chosen retriever: mean pooled Recall@10 against provisional AI grades.

A = `rep-20261126T084524Z-99e037@keyword_planned_terms`, B = `rep-20261126T084524Z-99e037@keyword_question`

- differs: `retriever`: keyword_planned_terms -> keyword_question

| Measure | Measured against | A | B | B - A | Reading |
|---|---|---|---|---|---|
| Retrieval, the chosen retriever: mean pooled Recall@10 against expert grades | expert | awaiting expert labels | awaiting expert labels |  | not comparable |
| Retrieval, the chosen retriever: mean pooled Recall@10 against provisional AI grades (AI-written, unreviewed questions) | provisional AI | 0.788 (0.623 to 0.939) | 0.871 (0.748 to 0.972) | +0.083 (-0.032 to +0.235) | inside the noise |

How each reading was made:
- one side has no value. Used for: Retrieval, the chosen retriever: mean pooled Recall@10 against expert grades.
- difference per question, 95% bootstrap interval over the questions; inside the noise = the interval contains 0 (12 questions). Used for: Retrieval, the chosen retriever: mean pooled Recall@10 against provisional AI grades.

A = `rep-20261126T084524Z-99e037@keyword_planned_terms`, B = `rep-20261126T084524Z-99e037@vector_search`

- differs: `retriever`: keyword_planned_terms -> vector_search

| Measure | Measured against | A | B | B - A | Reading |
|---|---|---|---|---|---|
| Retrieval, the chosen retriever: mean pooled Recall@10 against expert grades | expert | awaiting expert labels | awaiting expert labels |  | not comparable |
| Retrieval, the chosen retriever: mean pooled Recall@10 against provisional AI grades (AI-written, unreviewed questions) | provisional AI | 0.788 (0.623 to 0.939) | 0.852 (0.731 to 0.958) | +0.064 (-0.050 to +0.195) | inside the noise |

How each reading was made:
- one side has no value. Used for: Retrieval, the chosen retriever: mean pooled Recall@10 against expert grades.
- difference per question, 95% bootstrap interval over the questions; inside the noise = the interval contains 0 (12 questions). Used for: Retrieval, the chosen retriever: mean pooled Recall@10 against provisional AI grades.

**What it shows.** No pair of retrievers is shown to differ. The largest gap, planned terms
against the plain question (+0.083), has an interval from -0.032 to +0.235.

**What every figure in these three tables is.** Provisional AI: grades from a relevance judge
that is not calibrated and cannot be (`RELEVANCE-JUDGE.md`), on 12 AI-written, unreviewed
questions, in pools built from these same three retrievers. The expert row says "awaiting
expert labels" and will keep saying it. Never a headline, never an expert figure.

## The page

`evalbench report RESULT.json --compare A B` (repeatable) adds the section "COMPARISON" after
the recorded runs. As rendered on 2026-11-26 (Chromium, headless):

![The comparison section of the report](img/report-comparison.png)

## Limits

1. No comparison of two recorded runs has been made on real data. One recorded run exists
   (`rec-20261126T075851Z-4cd51c`, finished with 3 of 3 repeats and in the registry; the
   demonstration above was made while it had one); the repeats rule is tested on the tiny
   dataset.
2. Rule 3 needs `agrees_per_item` in both results. Results written before 2026-11-26 do not
   have it and fall back to rule 4.
3. Precision and recall of the "supported" gate are read with rule 4, the cautious one.
4. A bootstrap over 12 questions is rough. It is honest about being wide; it is not exact.
5. No correction for looking at many rows. With twelve rows read at 0.05, one "outside the
   noise" will turn up by chance now and then. Decide which row matters before looking.
6. "Inside the noise" is not "the same". With 72 items and 12 questions only large
   differences can be seen at all.
7. The registry is one machine's list (`var/` is not in git) and has no locking.
