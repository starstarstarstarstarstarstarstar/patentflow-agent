# Roadmap: EvalBench, ProofLayer, ProofLayer Cloud

Date: 2026-11-25. This is a plan. **No code for anything below has been written.**

## How to read this

Every milestone is marked one of two ways.

- **EVIDENCE-BACKED**: the need is shown by something that exists in this repository today (a
  measured number, a recorded gap, a decision in `docs/evalbench/SPEC.md`). The evidence is
  named.
- **PROPOSAL**: a reasoned idea with no evidence yet that it is needed or wanted. It should not
  be built until the stated evidence exists.

Two honest warnings before the list:

1. **"ProofLayer" and "ProofLayer Cloud" have no written definition anywhere in this
   repository.** `SPEC.md` names them only as things outside the first version. The working
   definitions below were written by an AI to make a plan possible. The owner should correct
   them before relying on anything in sections 2 and 3.
2. **Nothing here has a customer.** The project's stated purpose is learning. Sections 2 and 3
   say what evidence would change that; until it exists they are exercises, not a business plan.

Priority order across all three: **E1, E2, E3, E5, E4, E6, P1, P2, P3, E7, C1, C2.** The
order follows one rule: do the step that produces evidence before the step that depends on it
(E4 audits claims that only E5 produces, so E5 comes first).

---

## 1. EvalBench (remaining)

Stage A, the harness, is complete (`docs/evalbench/README.md`, "Stage A check"). What remains:

### E1. Stage B: the first expert-verified numbers. EVIDENCE-BACKED

Evidence: `evalbench run` reports `expert_verified: 0`; every result cell reads "awaiting
expert labels". Every later milestone needs these labels.

| | |
|---|---|
| Features | None to build. The owner settles the guide, labels 60 support items, freezes questions, builds pools, judges relevance, does the retest after seven days. The exact steps are in `docs/evalbench/README.md`. |
| Files | Written by the labelling page: `datasets/patent-chem-v1/labels/support.jsonl`, `labels/relevance.jsonl`. Edited by the owner: `GUIDE.md`, `dataset.json`, `drafts/questions.jsonl`. |
| Depends on | Nothing. It can start today. |
| Acceptance | `evalbench validate` reports 0 problems; the result's expert section has scores with intervals for at least 40 items; the retest section shows at least 12 pairs; the report's provisional box is still separate. |
| Tests | None new. The existing tests already cover every path with made-up labels on a test dataset. |
| Owner learns | Writing a labelling guide that survives contact with real items; why a judgment needs a frozen guide; reading a confusion matrix and a confidence interval about one's own work. |

### E2. Push the branch; CI green on three Python versions. EVIDENCE-BACKED

Evidence: the one Stage A line marked NOT MET. The CI steps exist and pass locally on Python
3.13, but the workflow itself has never run them.

| | |
|---|---|
| Features | None. A push and, if a version fails, the fix. |
| Files | `.github/workflows/tests.yml` |
| Depends on | The owner's decision to push (the repository is private; pushing is not a public release). |
| Acceptance | One CI run, green, on 3.11, 3.12 and 3.13, with the three EvalBench steps in its log. |
| Tests | The workflow is the test. |
| Owner learns | Reading a CI log; why "works on my machine" and "works on a clean machine" differ. |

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

### Public release. Not a milestone, three closed gates

A public release needs all of: the ethics office's answer; the two UNVERIFIED points in
`datasets/patent-chem-v1/REDISTRIBUTION.md` settled (and the 40 constructed items' source
snippets checked); a deny-list scan of the full git history on the day. None is open today.

---

## 2. ProofLayer. PROPOSAL throughout

**Working definition (to be confirmed by the owner):** the claim-checking part of PatentFlow,
lifted out as a small library that works on any document type. Input: a statement, a quote, a
passage. Output: a verdict (supported, partial, unsupported, invalid citation) and the reason
for each check. No model is needed to run it.

Why it might be worth having: `docs/AUDIT.md` section 7 finds the verifier is already a set of
pure functions with a version number. Why it might not: the only evidence about its quality
is on AI-written labels.

### P1. Know how good the verifier is, and fix its largest measured fault. EVIDENCE-BACKED

This is the one ProofLayer item with evidence behind it. The README records that the word
check has no stemming and attributes 101 of 135 held-back facts in the unseen prosecution set
to it.

| | |
|---|---|
| Features | Stemming or a small alias table in the word check, as a new verifier version, measured on expert labels before and after. |
| Files | `src/patentflow/pipeline/verification.py` (this changes PatentFlow's behaviour: a new verifier version, re-scored with `benchmarks/rescore.py`). |
| Depends on | E1. Without expert labels the change cannot be judged, only counted. |
| Acceptance | On EvalBench expert labels: citation recall rises and citation precision does not fall by more than its interval. Decided before the run, written down first. |
| Tests | `tests/test_verification.py`, one case per rule, each seen to fail first. |
| Owner learns | Changing a rule under measurement instead of by feel; the precision and recall trade. |

### P2. A second document type through the adapter. PROPOSAL

The claim "another document type needs one adapter" is shown only for a dummy today.

| | |
|---|---|
| Features | A small second dataset from a different kind of public document, and its adapter. |
| Files | new `datasets/<name>/`, new adapter module outside `src/evalbench/` |
| Depends on | E1 (to know the first one works end to end). A source whose redistribution terms are clear. |
| Acceptance | `evalbench validate` and `evalbench run` work on the new dataset with **zero** changes under `src/evalbench/`. If a change is needed, the adapter contract was wrong, and that is the finding. |
| Tests | The boundary test, extended to the new adapter. |
| Owner learns | Designing an interface by using it twice; what was accidentally patent-specific. |

### P3. The library itself. PROPOSAL

Build only if P1 shows the verifier is good enough on expert labels to be worth reusing, and P2
shows it works outside patents.

| | |
|---|---|
| Features | A package with one public function (`verify(statement, quote, passage)`), the unit and formula tables as replaceable data, a version number in every verdict. |
| Files | new package beside `src/patentflow/`; PatentFlow then imports it. |
| Depends on | P1, P2. |
| Acceptance | PatentFlow's stored runs re-score to exactly the same verdicts through the library (`benchmarks/rescore.py`, no fact changes). |
| Tests | The existing verification tests, moved; a test that the package imports nothing from PatentFlow. |
| Owner learns | Packaging; a stable public interface; semantic versioning of behaviour. |

---

## 3. ProofLayer Cloud. PROPOSAL throughout, and the weakest part of this plan

**Working definition (to be confirmed by the owner):** ProofLayer offered as a hosted service.

**The honest position.** There is no evidence anyone wants this. The project cannot rely on
paid distribution or outbound sales, so a hosted service starts cold: nobody will find it. The
audit also lists what a hosted service would need and PatentFlow does not have: authentication,
a job queue, an upgrade path for stored data (`docs/AUDIT.md` sections 5 and 6). And any
commercial step depends on the ethics office's answer, which is not in hand.

### C1. A demand test before any build. PROPOSAL

| | |
|---|---|
| Features | None. Publish the benchmark and the library (after the three release gates) and watch for real use: outside issues, outside adapters, a request for hosting. |
| Files | none |
| Depends on | The three public-release gates; P3. |
| Acceptance | Written down before publishing: what counts as demand (for example, three unrelated outside users who run it on their own documents) and by what date. If the mark is missed, C2 is not built. |
| Tests | none |
| Owner learns | Telling interest from demand; setting a stop rule before seeing the data. |

### C2. The hosted service. PROPOSAL, blocked on C1

| | |
|---|---|
| Features | An authenticated HTTP endpoint around `verify`; request limits; a queue for batches; stored results with a schema version and migrations. |
| Files | a new service package; nothing in `src/evalbench/` |
| Depends on | C1's mark being met; the ethics answer covering commercial activity. |
| Acceptance | To be written when C1 passes. Writing it now would be inventing requirements for users who do not exist. |
| Tests | To be written with the acceptance criteria. |
| Owner learns | Authentication, queues, migrations, operating a service: the gaps the audit names. |

---

## What would change this plan

- Expert labels show the verifier is much worse than the provisional figures suggest: P1 becomes
  the main work and P3, C1 and C2 stop.
- The retest shows the owner disagrees with themselves often: the guide is revised and
  labelling restarts under a new guide version before anything else.
- The ethics office says no to publication: E1 to E6 and P1 still stand as private learning;
  P2 onward and all of section 3 stop.
