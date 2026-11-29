# EvalBench

EvalBench is three things in one folder of this repository:

1. **A frozen dataset** (`datasets/patent-chem-v1/`): 325 published US patent applications,
   200 "does this quote support this statement?" items, and 12 questions with a judging pool
   each. An AI wrote the questions; they were frozen on 2026-11-26 without expert review.
2. **A small harness** (`src/evalbench/`): it checks the dataset, runs a system against it, and
   writes one JSON result and one HTML page.
3. **A labelling page** (`ui/evalbench_label.py`): where a patent expert gives the judgments
   that turn the dataset into a benchmark.

The scarce part is the expert's judgment. The harness exists to carry that judgment
reproducibly. It is not a general evaluation framework and does not compete with Ragas,
DeepEval, Inspect or promptfoo.

> **Status on 2026-11-26: Stage A (the harness) is complete. 72 support items carry an expert
> label, from one labeller, with known faults in the labels.** Read
> [LABEL-LOG.md](LABEL-LOG.md) before quoting any figure. `evalbench run` on 2026-11-26
> (checker version 4): n = 72, accuracy 0.653 (Wilson 95%: 0.538 to 0.752); for `supported`,
> precision 40 of 41 (0.874 to 0.996) and recall 40 of 50 (0.670 to 0.888), measured against
> `expert` labels. Beside it, by construction and with no human label: the checker passes 20
> of 20 clean constructed items and rejects 18 of 20 planted faults. The labeller caught 0 of 6
> planted faults that only reading finds in the first pass and 3 of 6 after a second look, and
> 16 of the 72 labels follow an answer the labeller asked an AI for. **This is a pilot reading,
> not a validated accuracy.** The 12 questions are frozen and each has a judging pool, but no
> relevance judgment and no retest exists: every retrieval cell reads "awaiting expert labels"
> (unknown, not zero). The questions were written by an AI and frozen on the owner's instruction
> without item-by-item expert review, so no figure built on them is an `expert` figure. The 40 AI-written
> labels in `provisional/` are a change detector for the code, not a measurement.
>
> The report prints an expert figure only together with those controls. A result that does
> not carry them (`evalbench run --label-facts`, default
> [label-log-facts.json](label-log-facts.json)) shows no expert figure at all.

The plan of record, with every decision and its reason, is [SPEC.md](SPEC.md). Back to the
[front page](../../README.md); how the harness sits beside the engine and the service:
[ARCHITECTURE.md](../ARCHITECTURE.md), section 6.

## Run it locally

No model, no API key and no graphics card are needed for any command in this section.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

.venv/bin/evalbench validate            # is the dataset intact? schema, checksums, labels, pools
.venv/bin/evalbench run                 # reproducible run -> var/evalbench/patent-chem-v1-0.1.0.reproducible.json
.venv/bin/evalbench report var/evalbench/patent-chem-v1-0.1.0.reproducible.json
                                        # -> one self-contained HTML page next to the JSON
.venv/bin/pytest                        # every test of the repository, about 2 minutes
```

Exit codes are the same for every command: 0 = done, 1 = refused or problems found, 2 = could
not start. `evalbench --help` lists the commands; every command takes `--dataset FOLDER`
(default `datasets/patent-chem-v1`).

What the two files hold today, on the real dataset:

- The **expert** section scores the checker against the 72 expert labels, and prints first
  what must be read beside that score: the constructed controls, the labeller attention check,
  the count of AI-led labels and one sentence of limits. A score that does not exist is JSON
  `null`, never 0.
- The **provisional** section scores PatentFlow's verifier against the 40 AI-written labels.
  It is drawn in its own dashed box titled "NOT A RESULT".
- The **LLM judge** section says whether the judge passed its calibration against the expert
  labels. Today it says FAILED, and that its labels score nothing (`JUDGE.md`). That is
  version 1. A second section shows **version 2**, which was shaped on half of the labelled
  items and scored once on the other half: PASSED, kappa 0.898 on 37 held-out items and 0.783
  on the 26 that were not AI-led, with wide intervals. Its labels score nothing either.
- **Retrieval** has no expert score: the 12 questions are frozen and pooled, but no document
  has an expert relevance judgment, so every expert retrieval cell says "awaiting expert
  labels".
- The **provisional retrieval** section shows pooled Recall@10 per retriever against the
  grades of an LLM judge that cannot be calibrated (no expert relevance label exists). It is
  drawn in its own dashed box titled PROVISIONAL (`RELEVANCE-JUDGE.md`).
- The **recorded** section shows a run only when its result file is handed to the report
  (`evalbench report RESULT.json --recorded var/evalbench/recorded/run-1.recorded.json`). The
  first full run with the real model finished on 2026-11-26 with its three repeats in
  (`RECORDED-RUN-1.md`). A run whose repeats are not all in prints UNFINISHED above its
  numbers. A run on fewer than all questions prints
  SUBSET, and every run on the present questions prints "AI-written, unreviewed questions".
- The **comparison** section appears when two runs are named (`evalbench report RESULT.json
  --compare RUN_A RUN_B`). It shows both runs side by side, what differs in their settings,
  and for each figure whether the difference is inside or outside the noise. Every
  `evalbench run` is listed in a run registry (`evalbench runs`); see
  [EXPERIMENTS.md](EXPERIMENTS.md).

![The expert section of the real report on 2026-11-26: the controls stand above the scores](img/report-real-expert-with-controls.png)

The picture above is the expert section as `evalbench report` writes it today. The same result
without its controls shows no figure at all:

![The same section when the result carries no controls: every figure is withheld](img/report-expert-withheld.png)

The whole page as it was on 2026-11-25, before any expert label existed:

![The report on the real dataset before any label: every expert cell awaits labels](img/report-real-empty.png)

The page below shows what the report looks like once numbers exist. It was built from a
4-document TEST dataset with MADE-UP labels and carries a banner saying so. Nothing in it is a
measurement; never quote it.

![Demonstration page built from made-up labels on a test dataset](img/report-demo-made-up-labels.png)

### The labelling page

```bash
EVALBENCH_LABELER_ID=<a pseudonym> .venv/bin/streamlit run ui/evalbench_label.py \
    --server.address 127.0.0.1 -- --dataset datasets/patent-chem-v1
```

Keep `--server.address 127.0.0.1`: without it the page listens on every network interface.
The pseudonym is written into every label record, so do not use a real name.

| Key | Does |
|---|---|
| S / P / U / I | supported / partial / unsupported / invalid citation |
| 1 to 7 | the reason for a label that is not "supported" (7 = other, needs a note) |
| 0 / 1 / 2 | relevance of a document to a question |
| B | back, to choose a different label before the reason is given |
| Z | undo the last answer (the old record stays; the new one names it as replaced) |

The side bar chooses the task (support or relevance) and the pass (first pass, retest,
adjudication, recheck). The page is blind: it shows no AI label, no verifier verdict, no retriever name
and, for a support item, no id at all. Every key press is saved at once to
`labels/support.jsonl` or `labels/relevance.jsonl`; closing the browser loses nothing.

**Recheck (a second look on the same day).** Start the page with the same command and choose
the pass "Recheck" in the side bar. It serves a fixed list of 20 already-labelled support
items, one at a time ("Recheck · item N of 20"), with the same keys. The earlier label is not
shown. Each answer is saved as a correction of the earlier record, with a note that starts
with `recheck:`, even when the label is the same. Z undoes the last recheck answer only. This
is a correction pass, not the seven-day retest; the rule and its limits are in
[LABEL-LOG.md](LABEL-LOG.md), "Recheck 1".

```bash
# the page: same command as above, then side bar > Pass > Recheck
EVALBENCH_LABELER_ID=<a pseudonym> .venv/bin/streamlit run ui/evalbench_label.py \
    --server.address 127.0.0.1 -- --dataset datasets/patent-chem-v1

# the list: check that the committed files are what the rule gives (writes nothing)
.venv/bin/python benchmarks/evalbench/build_recheck.py --check
```

The page **refuses to show an item while the guide version ends in `-draft`**. That is on
purpose: a judgment given under a guide that later changes cannot be compared with the next one.

| | |
|---|---|
| ![A support item](img/label-support.png) | ![Choosing the reason](img/label-support-reason.png) |
| ![Coming back after closing the page](img/label-resumed.png) | ![Undo](img/label-undo.png) |

Screenshots whose file name contains `demo` (`label-retest-demo.png`,
`label-adjudication-demo.png`, `label-relevance-demo-draft-question.png`) show made-up state on
a temporary copy of the dataset, because when they were taken the real dataset had no retest,
no frozen question and no pool to show. `label-relevance-empty.png` is what the relevance task
showed on the real dataset before the questions were frozen and the pools built (2026-11-26);
no screenshot of the relevance task on the real pools has been taken.

## Stage B: what the owner does, in order

Stage B is the first expert-verified benchmark. None of it can be done by an AI: every step
below is either the expert's judgment or the expert's sign-off.

"Measured" means somebody ran it and the time is in a step report or a README of this
repository. "Estimate" means **nobody timed it** when the table was written. Steps 2 to 5 have
since been done (72 items, see [LABEL-LOG.md](LABEL-LOG.md)); labelling is closed for this
version. Steps 6 and 7 were done on 2026-11-26 by the build queue, on the owner's instruction:
the questions were frozen as drafted, WITHOUT the review step 6 describes (the record is in
[LABEL-LOG.md](LABEL-LOG.md), "Questions frozen without expert review"), and the pools were
built. Steps 8 to 12 are open and not planned.

| # | Step | Command or file | Time |
|---|---|---|---|
| 1 | Nothing to do. This step was removed on 2026-11-26 (see "Before any public release" below). The other steps keep their numbers so that references to them still hold. | none | None. |
| 2 | **DONE 2026-11-25.** The owner settled the guide's five open questions; they are recorded in it as "Owner ruling" lines and the guide is version `1.0`. It stays fixed while labels are collected. | `datasets/patent-chem-v1/GUIDE.md`, `dataset.json` | Estimate: 1 hour. |
| 3 | Re-pin the changed files, check, commit. | `.venv/bin/python benchmarks/evalbench/build_corpus.py manifest` then `.venv/bin/evalbench validate` | Seconds. |
| 4 | Label batch 1 of the support items: 60 items (the 40 constructed items and the first block of 20 drawn from stored runs). Task "Support", pass "First pass". | the labelling page, above | Estimate: 1 to 2 hours (1 to 2 minutes an item). |
| 5 | Commit `labels/support.jsonl`. Run and read the first expert numbers. | `.venv/bin/evalbench run` then `.venv/bin/evalbench report ...` | Run measured: about 0.15 s. |
| 6 | Review the 12 draft questions: edit, drop, and delete the DRAFT marker from each one that is now the owner's own. Freeze. **Freeze before step 7, never after.** | [drafts/README.md](../../datasets/patent-chem-v1/drafts/README.md); `.venv/bin/evalbench freeze-questions --confirm` | Estimate: 2 to 3 hours (10 to 15 minutes a question; each has 2 to 5 facts to check against the passage). |
| 7 | Build the judging pools with all three retrievers. Read the output for the word `SKIPPED` **before** committing: a built pool is never rebuilt. | "Build the pools" in [drafts/README.md](../../datasets/patent-chem-v1/drafts/README.md) | Measured: about 6 s a question for the model's search terms. The passage vectors are already cached on the owner's machine; the first build took 24 minutes on a busy machine. Measured 2026-11-26 with the model on the processor instead (the graphics card was in use): 50 to 102 s a question, 819 s for the 12. |
| 8 | Judge relevance, a few questions at a time. A full pool holds between 10 and 30 documents a question. Task "Relevance". | the labelling page | Estimate: 30 to 60 minutes a question. For scale: the 12 unedited drafts pooled 224 documents in a trial on a temporary copy. |
| 9 | **At least seven days after step 4:** the blind retest. 12 of the 60 batch-1 items come back (one in five, fixed in advance). Pass "Retest". | the labelling page | Estimate: 15 to 25 minutes. |
| 10 | Adjudicate the items where the first pass and the retest disagree. Pass "Adjudication". | the labelling page | Depends on how many disagree: unknown. |
| 11 | Run and report again. The report now shows the retest agreement (Cohen's kappa is marked "too small to interpret" under 30 pairs, and 12 is under 30). | `.venv/bin/evalbench run`, `.venv/bin/evalbench report ...` | Seconds. |
| 12 | Optional, once questions are frozen: one recorded run with the local model, three repeats. | `evalbench run --tier recorded --repeats 3 --quantisation <as loaded>` with the model loaded | About two hours on the owner's machine (one question took 216 s and 222 s in the smoke tests of 2026-11-26). Start it with `bash benchmarks/evalbench/start_recorded_run.sh`; write it up with `python -m evalbench.recorded_doc`. |

More support items after batch 1 come in blocks of 20, each a stratified sample on its own, so
labelling can stop after any block. 200 items is a target, not a requirement.

Stage B is reached when: 40 to 60 support items carry expert labels, some questions carry
relevance judgments, expert-only scores are reported with intervals, sample sizes and
limitations, and the delayed retest is complete (SPEC decision 9).

## Add another document type

The harness knows nothing about patents. `tests/test_evalbench_boundary.py` fails the build if
any file in `src/evalbench/` other than `adapters/patentflow.py` imports PatentFlow, and one
test runs `validate` and `run` with a dummy adapter in a fresh process and checks that no
PatentFlow module was loaded.

A new document type (papers, contracts, filings) needs two things and no change to the harness:

1. **A dataset folder** in the same format: `corpus.jsonl.gz` (documents made of passages),
   `support_items.jsonl`, `dataset.json` (the manifest of checksums). The record shapes are in
   `src/evalbench/schema.py`. Nothing in them is patent-specific.
2. **One adapter class**, a subclass of `Adapter` in `src/evalbench/adapters/base.py`:

   | Method | Needed for | What it does |
   |---|---|---|
   | `prepare(corpus)` | always | receives the frozen documents once |
   | `judge_support(item)` | citation scores | returns the system's verdict on one statement, quote and passage |
   | `retrievers()` and `retrieve(question, retriever, k)` | pools and retrieval scores | returns the top K documents, ranked |
   | `run_question(question)` and `model_facts()` | the recorded tier only | runs the whole system on one question and says which model it used |

   Run it with `--adapter your.module:YourClass`.

`tests/evalbench_dummy.py` is a complete adapter in about a page, with a 4-document dataset
and the hand-worked numbers its tests expect. Copy it to start.

Not built: no second adapter exists, so "one adapter is enough" is shown for the dummy only.

### Financial filings: what a third kind of document would need (not built)

Nothing below exists in this repository; it is the list of work, so nobody takes the paragraph
for a feature. The source would be company filings on SEC EDGAR, which are public, but EDGAR's
access rules ask each client to say who it is and to keep to a request limit, so that has to be
read and decided before the first download. Filings are HTML with tagged numbers (inline XBRL),
not PDF, so the engine would need an HTML parser that fills the same `Document` model, and most
of the content is tables: a figure means nothing without its row label, its column header, the
period ("2023" against "2022") and the scale line ("in millions"). The tags would give something
neither patents nor papers have: for each number, a machine-readable value, unit, period and
scale, so support items could be made by construction with faults that matter in finance (the
right number from the wrong year, thousands for millions, a loss printed in brackets read as a
gain). The checker would need all of that first. Today it compares numbers as printed, knows
eleven units from battery chemistry, and has no idea of a period or a scale; and the papers
dataset has already shown that it let a swapped name through in a long sentence, which in a
filing is the wrong company or the wrong line item (rules version 5 rejects a swapped name
written with capitals or digits, by construction only; a company name written like ordinary
words would still pass, `CHECKER-V5.md`). Until that is built and measured, no claim
about financial documents is made here.

## Limitations

Read these before quoting anything.

**About the numbers**

- 72 expert labels exist, from one labeller. 16 follow an AI's answer and 3 are known to be
  wrong (planted unit swaps accepted twice). The figures on them are a pilot reading; the
  limits are in [LABEL-LOG.md](LABEL-LOG.md) and are printed in the report beside the score.
- The 40 provisional labels were written by an AI, and two of the verifier's checks were added
  after looking at those same 40 items. Scores against them (precision 0.909, recall 1.000,
  accuracy 0.925) are provisional, pending expert verification, and optimistic by construction.
- There is one labeller and labelling is closed. No second expert and no retest exists, so
  neither agreement between experts nor the labeller's agreement with themselves was measured.
- Intervals treat every item as independent. They are not weighted back to the strata the
  items were drawn from and are not adjusted for several items coming from one document. Both
  corrections are owed before a headline number.
- Pooled recall counts relevant documents among those some retriever nominated. A relevant
  document nobody nominated is invisible to it. It is not recall over the whole corpus.
- The required-fact matcher is rule-based and has not been audited by the expert. It is neither
  a lower nor an upper bound. No tool for that audit exists yet.
- The 40 constructed items were written to probe chosen failure modes and are easier than real
  system output. Read results by origin, not only in total.

**About the dataset**

- The corpus is 325 applications from three publication weeks of January 2021 in six chemistry
  classes. Nothing here says how a system behaves on other fields or document types.
- The 160 drawn support items come from runs on a 2024 publication week. Their documents are
  not in the 2021 corpus; each item carries its own passage text.
- The 12 questions, their required facts and the guide's proposed calls were drafted by an AI.
  While drafting, only the documents each question cites were opened, and only in part.
- The three retrievers have already been run once over the 12 unedited drafts, on a temporary
  copy, to count how much their results overlap. The draft file has not been changed since it
  was first committed. The owner should edit the drafts without consulting that output.
- Redistribution: two points in `REDISTRIBUTION.md` are marked UNVERIFIED, and the snippets
  behind the 40 constructed items were never checked against USPTO text.
- The corpus rule excludes applications the labeller examined. That exclusion is only as
  complete as a private list kept on the owner's machine.

**About the code**

- The recorded tier (full runs with a model) met the real model on 2026-11-26: one question
  end to end, twice. A full run of 12 questions and 3 repeats finished the same day; read
  `RECORDED-RUN-1.md` for its numbers and for what they may not be used for. There is no resume: a run that
  dies starts again from repeat 1 (the repeats already written stay in its file).
  Tokens are measured per question, not per stage.
- Vector search and planned-terms search need files that exist only on the owner's machine. In
  CI they are skipped by design and tested with stand-ins; a pool built without them is called
  a "partial pool" everywhere it appears.
- A later retriever's nominations are added to an existing pool with `evalbench top-up-pools`
  and are graded by the same uncalibrated judge before that retriever is compared.
- Pooled recall of the documents a full run read is not computed.
- The check that no table runs off the page lives in `benchmarks/evalbench/report_shots.py`,
  not in the tests: CI will not catch it.
- Real key presses on the labelling page are checked by a browser script
  (`benchmarks/evalbench/label_page_shots.py`), not by the tests.
- The deny-list scan of git history cannot see inside old versions of a compressed file.
- An LLM judge for support items exists and FAILED its calibration on 2026-11-26 (kappa 0.562
  against the 72 expert labels, 0.70 needed; `JUDGE.md`). Its labels are provisional AI and no
  score uses them.
- Version 2 of that judge passed the same mark on a held-out half later the same day (kappa
  0.898 on 37 items, interval 0.740 to 1.000; 0.783 on the 26 not AI-led, interval 0.465 to
  1.000). That is a point estimate on few items against one labeller with a measured miss
  rate; it lets through 2 of 20 planted faults; its labels are provisional AI and no score
  uses them (`JUDGE.md`, Part 2).
- A relevance judge graded all 225 pooled (question, document) pairs on 2026-11-26. It is not
  calibrated and cannot be; its grades are provisional AI and feed the provisional retrieval
  section only (`RELEVANCE-JUDGE.md`). Later the same day the pools were topped up with 97
  documents found by the ProofLayer retrievers (`evalbench top-up-pools`) and the same judge
  graded those too: 322 pairs now.
- No second model, no experiment tracker, no PDF or OCR input: out of scope (SPEC, "Not in
  the MVP").

**Before any public release, two gates are still closed** (SPEC decision 8): the
redistribution check and a deny-list scan of the full git history on the day of release.
The repository is private.

Every weakness of the whole repository, this project's included, is collected in
[../LIMITATIONS.md](../LIMITATIONS.md).

## Stage A check (SPEC decision 9, line by line)

Checked on 2026-11-25 against a fresh clone of this branch in an empty folder, with a new
virtual environment (`pip install -e ".[dev]"`, no optional packages) and an environment
holding nothing but `PATH`, `LANG` and an empty home folder: no key, no model files, no
private list.

The first clean clone was not clean: one test failed there that passed in the working copy,
because it depended on optional packages being installed (DEBUGGING-NOTES 12). The test was
fixed and the clone was made again; the table describes the second clone.

| Stage A line | Verdict | Evidence |
|---|---|---|
| A clean clone runs `evalbench run` with no credentials and no GPU | MET | In the clone: `evalbench validate` exit 0, `evalbench run` exit 0. No model was loaded and no key was set. |
| ...and writes valid JSON and HTML reports | MET | The JSON parses and names schema `evalbench.result/1`; `evalbench report` wrote one HTML file. The page itself was rendered in a browser and looked at (the two pictures above). |
| CI passes schema, checksum, metric and integration tests | MET on 2026-11-25 | The branch `evalbench-mvp` was pushed to the private repository at commit 318de0e and the CI run finished with success on Python 3.11, 3.12 and 3.13 (checked again with `gh run list` on 2026-11-26). When this table was first written the line was NOT MET: the steps had only run locally on 3.13. |
| The labelling page works and saves progress | MET | 24 tests, plus a browser script that presses the real keys, closes the page and reopens it (`label-resumed.png`). |
| No unverified number appears as a headline result | MET | Result and report keep AI-label scores in a separate, flagged section; README, docs/history/PROGRESS.md, docs/history/TRANSFER-CHECK.md and VERIFIER-V3.md now call the old figure provisional; the CI step is named a change detector. |
| PatentFlow's behaviour is unchanged | MET | `git diff 83b46c3 HEAD -- src/patentflow` is empty; the eight PatentFlow test files are unchanged and pass. |

All six lines are met since the push of 2026-11-25.

## Where things are

| Path | What |
|---|---|
| `docs/evalbench/SPEC.md` | every decision, dated, with its reason |
| `docs/evalbench/DEBUGGING-NOTES.md` | twenty-three real bugs from the build, each with a short exercise |
| `docs/evalbench/EXPERIMENTS.md` | the run registry and `evalbench compare`: the commands, how a difference is read, two demonstrations, the limits |
| `docs/DECISIONS.md` | choices that could have gone the other way, each with its reason (entry 1: a JSONL index, no MLflow) |
| `docs/evalbench/JUDGE.md` | the LLM judge for support items: version 1 (its rule, the measurement, FAIL), why it disagreed, version 2 (its rule, the held-out result, PASS), the limits of both |
| `docs/evalbench/RELEVANCE-JUDGE.md` | the relevance judge for pooled documents: its rules, why it cannot be calibrated, the provisional recall table, the limits |
| `datasets/patent-chem-v1/` | corpus, items, guide, selection rule, redistribution record, drafts |
| `src/evalbench/` | schema, label resolution, metrics, matcher, pools, runner, recorded tier, report, run registry (`registry.py`), comparison (`compare.py`), deny-list, LLM judge (`judge.py`), relevance judge (`relevance_judge.py`) and their model client (`llm.py`) |
| `src/evalbench/adapters/` | the adapter contract and the one PatentFlow adapter |
| `ui/evalbench_label.py` | the labelling page |
| `benchmarks/evalbench/` | scripts run by hand: corpus build, the draw, question drafts, pool overlap, screenshots |
| `tests/test_evalbench_*.py` | the tests; `tests/evalbench_dummy.py` is the dummy adapter and tiny dataset |

## A second dataset: `papers-mini-v0` (support items by construction, no label)

`datasets/papers-mini-v0` holds fifteen open-access arXiv papers and 250 support items made by a
script: 125 statements that repeat their quote, and the same 125 with one planted fault of a
known kind. Read `datasets/papers-mini-v0/README.md` before quoting anything from it. Three
things in the harness changed so that a second dataset fits:

- **Faults by kind.** A facts file may carry `planted_fault_kinds` (item id to kind). The
  constructed controls of a result then also hold `by_fault_kind` and `clean_failed`. A facts
  file without it gives exactly the block it gave before. The kinds must name every planted item
  and no other, or the block is withheld with the reason.
- **`evalbench.planted`** plants the faults: pure functions, no model, no random numbers.
- **`evalbench validate`** no longer prints STALE for a recorded run that is about another
  dataset. It counts those on its last line ("about another dataset: N"). A file named with
  `--recorded` is still checked in full.

The ProofLayer adapter can now judge a support item (`judge_support`), so the reproducible tier
runs against the engine without PatentFlow in between. Results: `docs/prooflayer/EVAL.md`,
section 7.
