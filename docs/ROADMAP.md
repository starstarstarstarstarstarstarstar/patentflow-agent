# Roadmap: EvalBench, ProofLayer, ProofLayer Cloud

First written 2026-11-25 as a plan with no code behind it. Status marks added 2026-11-26.

## What changed on 2026-11-26

1. **The owner ordered ProofLayer and ProofLayer Cloud built.** The first version of this
   roadmap called both a PROPOSAL, used working definitions written by an AI, and put a demand
   test (C1) in front of any hosted service. The owner has replaced all three: the definitions
   are now the owner's own (sections 2 and 3), and both are to be built without waiting for a
   demand test. The purpose is a portfolio a hiring manager can inspect, not a business.
2. **Some EvalBench milestones are done**, some in part. Each one below carries a status line
   that says what exists and where the evidence is.
3. **Public release has two gates, not three** (see the end of section 1).

## How to read this

Every milestone is marked one of two ways.

- **EVIDENCE-BACKED**: the need is shown by something that exists in this repository today (a
  measured number, a recorded gap, a decision in `docs/evalbench/SPEC.md`). The evidence is
  named.
- **PROPOSAL**: a reasoned idea with no evidence yet that it is needed or wanted.

A status line says DONE, DONE IN PART or NOT BUILT, with the date and the file to read. A
milestone with no status line has not been started.

One warning stands as written on 2026-11-25: **nothing here has a customer.** Sections 2 and 3
are built as engineering evidence. No figure in this repository is a claim about demand.

---

## 1. EvalBench

Stage A, the harness, is complete (`docs/evalbench/README.md`, "Stage A check").

### E1. Stage B: the first expert-verified numbers. EVIDENCE-BACKED

**Status 2026-11-26: DONE IN PART, and closed for this version.** 72 support items carry an
expert label (one labeller, guide 1.0). The labels have known faults: 16 follow an AI's answer,
3 are known to be wrong, and the labeller caught 0 of 6 planted faults that only reading finds
in the first pass (3 of 6 after a second look). Read `docs/evalbench/LABEL-LOG.md`. The report
prints those facts beside every expert figure and prints no expert figure without them
(`tests/test_evalbench_beside_score.py`). DONE 2026-11-26, with a limit: the 12 questions are frozen
WITHOUT expert review (an AI wrote them; the owner ordered the freeze), and 12 full pools are
built from three retrievers (225 documents, none judged by an expert; all 225 graded by an
LLM judge on 2026-11-26 as provisional AI grades that cannot be calibrated, see
`docs/evalbench/RELEVANCE-JUDGE.md`). NOT DONE and not planned: expert
relevance judgments, the seven-day retest (the owner replaced it with a same-day second look
at 20 items, which is a correction pass and not a consistency measure). The owner has closed
labelling: nothing below may wait for another label.

What that does to the milestones below: E4, E5 (its retrieval part), E6 and E7 were written to
depend on frozen questions, judged pools or many more expert labels. None of those will come
from the owner. Where one of them is built anyway, it is measured `by construction` (planted
faults) or against `provisional AI` judgments, it says so beside every figure, and it is never
called expert-verified. The "Depends on" lines are kept as first written.

| | |
|---|---|
| Features | None to build. The owner settles the guide, labels 60 support items, freezes questions, builds pools, judges relevance, does the retest after seven days. The exact steps are in `docs/evalbench/README.md`. |
| Files | Written by the labelling page: `datasets/patent-chem-v1/labels/support.jsonl`, `labels/relevance.jsonl`. Edited by the owner: `GUIDE.md`, `dataset.json`, `drafts/questions.jsonl`. |
| Acceptance (as first written) | `evalbench validate` reports 0 problems; the result's expert section has scores with intervals for at least 40 items; the retest section shows at least 12 pairs; the report's provisional box is still separate. |
| Met | 0 problems; scores with intervals for 72 items; the provisional box is separate. Not met: the retest pairs (0). |

### E1a. The report is honest by itself. EVIDENCE-BACKED

**Status 2026-11-26: DONE.** Evidence for the need: `LABEL-LOG.md` proposal 2 ("report the
planted-fault items as an attention check beside every expert score") and proposal 3 ("the
page should refuse a reason that does not belong to the label").

| | |
|---|---|
| Features | `evalbench run` works out the constructed controls, the labeller attention check and the count of AI-led labels and writes them into the result; `evalbench report` prints them above the expert scores with one sentence of limits, and withholds every expert figure when they are missing. The labelling page and `evalbench validate` refuse a reason that does not belong to the label for new records; older records are listed in a note. |
| Files | `src/evalbench/label_facts.py`, `docs/evalbench/label-log-facts.json`, `src/evalbench/report.py`, `src/evalbench/runner.py`, `src/evalbench/schema.py` (`reason_mismatch`), `src/evalbench/labelling.py`, `ui/evalbench_label.py` |
| Tests | `tests/test_evalbench_beside_score.py`, `tests/test_evalbench_reason_rule.py`, three tests at the end of `tests/test_evalbench_labelling.py`. |

### E2. Push the branch; CI green on three Python versions. EVIDENCE-BACKED

**Status 2026-11-25: DONE.** Branch `evalbench-mvp` was pushed to the private repository at
commit 318de0e; the CI run finished with success on Python 3.11, 3.12 and 3.13 (checked with
`gh run list` on 2026-11-26). Later branches are local until the owner asks for a push.

### E3. Intervals that match how the items were drawn. EVIDENCE-BACKED

Evidence: SPEC decision 6 says both corrections are "owed before a headline number"; the
result's `interval_method` field says they are missing. The 160 drawn items come from four
strata of unequal size and several items share a document.

| | |
|---|---|
| Features | Weight each drawn item back to the size of its stratum; treat items from one document as a cluster (for example a bootstrap that resamples documents, not items); report both the plain and the corrected interval. |
| Files | `src/evalbench/metrics.py`, `src/evalbench/runner.py`, `src/evalbench/report.py`; reads `sampling/support_draw_strata.json` (the runner may open it; the labelling page must never). |
| Depends on | E1, for real labels to run on. The code can be written and tested before. |
| Acceptance | On a hand-built dataset with two strata of known sizes, the weighted estimate equals the hand-worked value; with every item in its own document the clustered interval equals the plain one. |
| Tests | Hand-worked cases in `tests/test_evalbench_metrics.py`; one test seen to fail first. |
| Owner learns | Stratified sampling; why correlated items make an interval too narrow; the bootstrap. |

### E4. An audit of the fact matcher. EVIDENCE-BACKED

Evidence: SPEC decision 7 requires the expert to audit the matcher "before it is described as a
lower bound". No tool for that audit exists; the matcher already returns its near misses.

| | |
|---|---|
| Features | A third task on the labelling page: show a required fact, one claim and the matcher's decision hidden; the expert says "same fact" or "not". Report the matcher's false positives and false negatives. |
| Files | `ui/evalbench_label.py`, `src/evalbench/labelling.py`, `src/evalbench/matching.py`, an additive record type in `src/evalbench/schema.py`. |
| Depends on | E1 (frozen questions) and E5 (claims from a real run to audit). |
| Acceptance | The audit page is blind (no matcher verdict visible); the report states the matcher's error counts with their sample size; the words "lower bound" appear only if the audit found no false positive. |
| Tests | Labelling tests for the new task; a rendered check of the page. |
| Owner learns | Auditing an automatic metric; additive schema change. |

### E5. The first recorded run with the real model. EVIDENCE-BACKED

Evidence: step reports state that the recorded tier "has never met a real model": it was
tested with a mock and a scripted stand-in only.

**Status 2026-11-26: DONE, ONE RUN.** The full run (12 questions, 3 repeats, Qwen 3.5 9B
Q4_K_M) finished the same day with all three repeats in and no failed question. Its account is
`docs/evalbench/RECORDED-RUN-1.md`, written from the result file by
`python -m evalbench.recorded_doc`; read its "Read this before quoting a number" list first.
Required-fact recall there is provisional: an unaudited matcher on AI-written, unreviewed
questions. It is never an expert figure and never a headline. How it came about: one question
ran end to end with the real model twice (once through the adapter, once through the command line). What
that showed was fixed first (`docs/evalbench/DEBUGGING-NOTES.md`, notes 19 to 21): the result
is written after every repeat, an unforeseen error fails one question and not the run, latency
per stage is recorded, the manifest carries the run settings. The full run was then
started detached with `benchmarks/evalbench/start_recorded_run.sh`; it took about 100 minutes.
Not built: pooled recall for the documents a full run read; a second recorded run to compare
with.

| | |
|---|---|
| Features | Run `evalbench run --tier recorded --repeats 3` with the local model on the frozen questions; fix what breaks; compute pooled recall for the documents a full run read (not built). |
| Files | `src/evalbench/recorded.py`, `src/evalbench/adapters/patentflow.py`, `src/evalbench/report.py` |
| Depends on | E1 (frozen questions, judged pools). |
| Acceptance | Three repeats, each with a complete manifest; the summary shows every repeat's value, the mean and the range; documents the run surfaced that nobody judged are listed as unjudged and the run is marked not comparable until they are judged. |
| Tests | Existing recorded-tier tests, plus one for the new recall with hand-worked values. |
| Owner learns | Run-to-run variation of a model at temperature 0; what a run manifest must hold to make a number repeatable. |

### E6. Topping up a pool. EVIDENCE-BACKED

Evidence: SPEC decision 4, "Adding nominations from a later retriever to an existing pool is not
built yet." Without it, a new system's unjudged documents can never be added for judging.

| | |
|---|---|
| Features | `evalbench build-pools --top-up`: add a new retriever's or a full run's documents to an existing pool without touching existing entries or judgments. |
| Files | `src/evalbench/pools.py`, `src/evalbench/cli.py` |
| Depends on | E5. |
| Acceptance | After a top-up every earlier judgment still resolves; only the added documents appear as unjudged on the labelling page. |
| Tests | `tests/test_evalbench_pools.py`, hand-worked. |
| Owner learns | Append-only data design; why pooled evaluation is biased toward the systems that built the pool. |

### E7. The LLM-judge test. PROPOSAL (agreed in outline, SPEC decision 7)

**Status 2026-11-26: BUILT AND MEASURED, THE JUDGE FAILED.** `src/evalbench/judge.py` judges a
support item with local Qwen 3.5 9B; its 200 labels are in
`datasets/patent-chem-v1/provisional/support_judge_labels.jsonl` as provisional AI labels. Against
the 72 expert labels kappa is 0.562 (0.411 to 0.705), and 0.426 on the 56 labels that were not
AI-led; 0.70 was needed, the rule was committed before the run. By construction: 18 of 20 clean
items accepted, 19 of 20 planted faults rejected. Not as first written below: no development
and held-out split was made, because the prompt is the guide and was tuned on no item, so all
72 labels were test items; the judge is the same model that wrote the system-output statements.
No score uses the judge's labels. Read `docs/evalbench/JUDGE.md`.

The pass marks are already frozen in the SPEC: kappa against the expert of at least 0.70 and no
more than 0.10 below the expert's own retest kappa. It needs enough expert labels to split by
document into a development set and a held-out set. With 60 labels it would be too small to
mean anything; this waits for more labelled blocks.

| | |
|---|---|
| Features | A judge adapter; development and held-out split by source document; kappa, confusion matrix, per-label results. |
| Files | new `src/evalbench/judge.py`; `src/evalbench/runner.py` |
| Depends on | E1 extended to well beyond 60 expert labels; E3. |
| Acceptance | The frozen pass marks, on the held-out set only, with intervals. A fail is reported as a fail. |
| Tests | Split is by document (no document on both sides); the judge is never the model being graded. |
| Owner learns | Held-out evaluation; agreement statistics; why a judge needs its own validation. |

### Public release. Not a milestone, two closed gates

A public release needs both of: the two UNVERIFIED points in
`datasets/patent-chem-v1/REDISTRIBUTION.md` settled (and the 40 constructed items' source
snippets checked); a deny-list scan of the full git history on the day. Neither is open today.
A third gate in the first version of this roadmap was dropped by the owner on 2026-11-26
(`docs/evalbench/README.md`, "Before any public release"). One more technical point: the
history of the private repository holds lines that must not be public, so a release is a
fresh copy with squashed history, not this repository made visible.

### P1. Know how good the verifier is, and fix its largest measured fault. EVIDENCE-BACKED

(Moved here from the old ProofLayer section: it is about the checker PatentFlow already has.)

**Status 2026-11-25: DONE IN PART.** `docs/evalbench/FAILURE-ANALYSIS-1.md` read the ten real
outputs the labeller accepts and the checker rejects. Checker version 4 changed four rules,
each from a failing test on made-up text, and was measured against version 3
(`docs/evalbench/CHECKER-V4.md`, `benchmarks/evalbench/compare_verifier.py`). **Version 4 is
not shown to be better:** every disagreement it was built on sits in the seven development
documents, so the held-out documents cannot show a gain (13 of 13 before and after). NOT
BUILT: stemming or an alias table in the word check, which the README still names as the
largest measured fault on the prosecution set.

| | |
|---|---|
| Features | Stemming or a small alias table in the word check, as a new verifier version, measured on expert labels before and after. |
| Files | `src/prooflayer/verify/rules.py`, where the rules live since build step 08 (this changes PatentFlow's behaviour: a new verifier version, with `benchmarks/evalbench/compare_verifier.py` output). |
| Acceptance | On EvalBench expert labels: citation recall rises and citation precision does not fall by more than its interval; no planted fault that is rejected today is passed. Decided before the run, written down first. |
| Tests | `tests/test_verification.py`, one case per rule, each seen to fail first. |

### E8. Experiment tracking and comparison. EVIDENCE-BACKED

**Status 2026-11-26: DONE.** Every `evalbench run` adds one line to a run registry
(`var/evalbench/runs/index.jsonl`) and `evalbench compare RUN_A RUN_B` holds two runs side by
side with a reading of each difference: inside or outside the noise, and by which rule. Shown
on checker version 3 against 4 (3 more of 72 items agree with the expert, none fewer, p =
0.250: inside the noise) and on the three retrievers against the provisional AI grades (no
pair shown to differ). Read `docs/evalbench/EXPERIMENTS.md`; why no MLflow:
`docs/DECISIONS.md`. NOT DONE: a comparison of two recorded runs on real data (one recorded
run exists).

---

## 2. ProofLayer: a document intelligence engine. ORDERED BY THE OWNER 2026-11-26

**Status 2026-11-26: SPECIFIED; DATA MODEL AND VERIFICATION BUILT.** `docs/prooflayer/SPEC.md`
is the plan of record. `src/prooflayer/` holds the data model, the eleven interfaces, stable
ids and the verification folder. No parser, no store, no search, no model call and no API
exists yet. Each part gets its status line here when it is
built and run.

- Data model and interfaces: BUILT (build step 07). The interfaces have only been exercised
  with stand-ins; the first real implementation of each may change it.
- Verification: BUILT (build step 08). The rule-based checker (version 4 then, version 5 since
  2026-11-26, `docs/evalbench/CHECKER-V5.md`) moved from
  PatentFlow into `src/prooflayer/verify/` with the same verdict, checks and warnings on all
  200 benchmark items; PatentFlow imports it back. The LLM judge is there as an optional
  second opinion that may only lower a verdict. It is off by default: it failed its
  calibration, and switching it on leans towards a loss (computed from stored answers, no
  model run). `docs/prooflayer/VERIFY.md`, `docs/prooflayer/EVAL.md`.

The owner's definition, in the owner's words: PDF ingestion, parsing, and OCR when needed;
layout-aware text extraction; tables and structured information extraction; document chunking
with preserved source locations; semantic search and embeddings; hybrid BM25 and vector
search; reranking; retrieval-augmented generation; agentic workflows using LangGraph or a
justified alternative; structured outputs with Pydantic; exact source citations and supporting
passages; evidence verification and uncertainty handling; FastAPI endpoints; database
persistence; modular architecture.

Two rules the owner set for it:

- "Use PatentFlow as the first real application running on ProofLayer."
- "All major improvements must be evaluated through EvalBench, with baseline comparisons."
  Every such comparison says what it was measured against: `expert` (the 72 labels, with
  their limits), `by construction` (planted faults), or `provisional AI` (a model's judgment,
  never a headline).

Where it will live: `src/prooflayer/` (the engine, importing neither `patentflow` nor
`evalbench`), docs under `docs/prooflayer/`, each dependency explained in `docs/DECISIONS.md`
when it is added.

## 3. ProofLayer Cloud: the engine as a service. ORDERED BY THE OWNER 2026-11-26

**Status 2026-11-26: NOT BUILT.** No code exists under `src/prooflayer_cloud/` or `cloud/`.

The owner's definition, in the owner's words: React and TypeScript frontend; secure
authentication and authorization; document upload and analysis; evidence inspection interface;
evaluation dashboard; background task processing; API error handling and retries; PostgreSQL
and pgvector; Docker; CI/CD with GitHub Actions; cloud deployment; application logging and
observability; OpenTelemetry or Langfuse tracing; cost and latency monitoring; rate limits,
input validation, and security controls; automated unit, integration, and end-to-end tests.
"Choose technologies based on real engineering requirements. Avoid unnecessary infrastructure
or complexity."

Limits that hold while it is built: everything runs on the owner's machine; no paid or
recurring service, no sign-up, no public deployment. Deployment files are written and checked
offline, and the docs will say "not deployed" until something is. A local model is reported as
"$0 in API charges", never as "$0 in total cost".

**The honest position, kept from the first version.** There is no evidence anyone wants a
hosted service, and the project cannot rely on paid distribution or outbound sales. Building
it shows engineering; it does not show demand. The first version's demand test is not a gate
any more, but its question stays open and unanswered.

### Superseded on 2026-11-26

From the first version of this roadmap, replaced by the owner's order above:

- The working definition "the claim-checking part of PatentFlow, lifted out as a small
  library". The checker stays in PatentFlow; ProofLayer is the wider engine.
- P2 (a second document type through the adapter) and P3 (the library): not built. The
  owner's brief asks that EvalBench be designed to take scientific papers and financial
  documents later; that is the same need as P2 and is still open.
- C1 (a demand test before any build) and C2 (the hosted service, blocked on C1).

---

## What would change this plan

- An EvalBench comparison shows an engine change makes results worse: the change is reported
  as a loss and is not adopted.
- The owner corrects a definition in section 2 or 3: the section is rewritten to it.
- The redistribution check fails for the corpus: the dataset stays private and a public
  release needs a different corpus.
