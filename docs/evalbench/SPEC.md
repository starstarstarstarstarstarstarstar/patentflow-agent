# EvalBench MVP: agreed specification

Agreed with the owner on 2026-11-25, before any code was written. This file is the plan of
record. A change to it is a decision, not a tidy-up: note the date and the reason.

## What this is

An expert-labelled patent benchmark, a thin reusable evaluation harness, and measured findings.
It is not a general RAG evaluation framework and does not compete with Ragas, DeepEval, Inspect
or promptfoo. The scarce part is a patent examiner's judgment of whether a quote supports a
statement; the harness exists to carry that judgment reproducibly.

## Decisions

**1. Shape.** A package `src/evalbench/` in this repository. It may import PatentFlow in one
adapter file only (`evalbench/adapters/patentflow.py`); `tests/test_evalbench_boundary.py`
fails the build otherwise. A dummy adapter in the tests proves the harness runs with no patent
code.

- 2026-11-25: built. The contract is `evalbench/adapters/base.py` (rank documents for a question,
  judge one support item, optionally run a whole question). `tests/evalbench_dummy.py` is the
  dummy; one test runs `evalbench validate` and `evalbench run` with it in a fresh Python process
  and checks that no `patentflow` module was loaded.

**2. Test items.** Two types under one versioned schema (`evalbench/schema.py`).

- Support item: statement + quote + cited passage, graded supported / partial / unsupported /
  invalid citation. Scores citation verification.
- Question item: a question over the frozen corpus, with graded relevant documents and a list
  of required facts, each tied to the passage and quote that prove it. Scores pooled Recall@K
  and required-fact recall.
- PatentFlow gets no question-answering mode just to fit standard metrics.

**3. Corpus.** Public published US applications whose main CPC class is C01B, C01G, C02F,
C25B, B01D or B01J.

- Provisional rule: the first publication week of 2021; floor of 300 documents; below the
  floor, add the following weeks in order; if too large to commit, cut by hash order, never by
  hand. The rule and the week are frozen in `SELECTION.md` before any system is evaluated.
- 2026-11-25: the rule is no longer provisional. It was committed in
  `datasets/patent-chem-v1/SELECTION.md` before any document was fetched, then applied: the
  first week gave 103 documents, so two more weeks were added; 325 documents after exclusions,
  no size cut. Measured numbers are in that file and in `build_info.json`.
- The repository carries the corpus, a manifest with checksums, and a rebuild script.
- Redistribution terms are verified and any restricted document is excluded before publication.
- The 16 earlier landscape runs stay as separate historical results.

**4. Relevance.** Per question, the top 10 documents from three retrievers (keyword search on
the question's words, keyword search on the model's planned terms, vector search) are pooled,
shuffled and graded blind at document level: 2 = discloses what was asked, 1 = on topic only,
0 = not relevant.

- An unjudged document is unknown. It is never a verified negative.
- Pooled Recall@K = grade-2 documents retrieved / grade-2 documents known in the judged pool.
  It is always labelled as not exhaustive corpus recall.
- Every score reports the share of its top K that has been judged.
- A system that surfaces unjudged documents is not scored against others until the expert has
  judged them.
- Questions and required facts are frozen before any retriever runs on the corpus.
- 2026-11-25: 12 AI-drafted questions wait in `datasets/patent-chem-v1/drafts/` (not pinned, not
  frozen). Freezing is `benchmarks/evalbench/question_drafts.py freeze --confirm`. It refuses
  while a question still carries the word DRAFT in its notes, so each question needs the owner's
  own sign-off; while a quote is not in its passage; and if frozen questions already exist.
  Reason: a question nobody reviewed must not become part of the benchmark by accident.
- 2026-11-26: the 12 questions were FROZEN WITHOUT item-by-item expert review, on the owner's
  instruction (the owner closed all review and labelling work for this version and ordered the
  build to continue). An AI wrote every question, every required fact, every statement and
  every choice of quote; the only checks they passed are the mechanical ones of
  `check_questions` (each quote is in its passage, key terms and values are in the quote, no
  patentability wording). Nobody with expert knowledge has confirmed that a statement is a
  fair reading of its quote, that a fact is one a good answer must contain, or that a question
  is one a searcher would ask. The DRAFT marker in each question's `notes` was replaced by a
  sentence saying exactly that, so the frozen file carries it. What follows from this: every
  score built on these questions (required-fact coverage, pooled recall) is measured against
  AI-written, unreviewed questions and must say so beside the figure; it is not an `expert`
  figure. The sign-off rule of the line above was overridden once, by the owner, on purpose;
  the freeze command still enforces it for any later dataset.
- 2026-11-25: a required fact's key terms and key values must appear in its own evidence quote
  (`evalbench.questions.check_questions`). Reason: the matcher must never look for something
  the evidence does not say. No schema change.
- 2026-11-25: pooling was built (`evalbench.pools`, commands `evalbench freeze-questions` and
  `evalbench build-pools`). Of the three retrievers only keyword search on the question's words is
  built. Keyword search on the model's planned terms and vector search are NOT BUILT: both need a
  model, so neither can run in the reproducible tier; the pool index records them as not built.
  Until they exist a pool holds one retriever's top 10, and "pooled" recall of that retriever
  against its own pool says little: do not compare systems on it.
- 2026-11-25 (later): the two missing retrievers were built, so a pool can now come from all
  three. `vector_search` = meaning-based search with the embedding model the art search already
  uses (bge-small, on the processor), exact comparison with every passage, a document scoring
  as its best passage; the passage vectors are cached under `var/evalbench/dense/` in a folder
  named after a hash of the corpus content and the model settings. `keyword_planned_terms` =
  keyword search on the terms PatentFlow's plan stage writes; each plan is recorded once in
  `pools/plans/<question id>.json` (model name, question hash, terms), pinned in the manifest
  and read back afterwards. Both are local-only: when the model files, the optional packages
  or a plan are missing, the retriever is skipped, the reason is written into
  `pools/index.json` (`skipped`), and `evalbench validate`, the result file and the HTML report
  call the pool a "partial pool (N of 3 retrievers)". A skipped retriever is never replaced by
  another one. Only `evalbench build-pools` may write a plan; a scoring run only reads them.
  Reason: with one retriever a pool is just that retriever's own top 10, and recall against it
  says little. No change to `schema.py`. The adapter contract (`adapters/base.py`) gained
  optional methods only: `use_dataset`, `files_written`, `retrievers_planned`, and the
  exception `RetrieverSkipped`. Pool index entries gained `planned`, `contributed`, `skipped`.
  The real drafts are still not frozen and no real pool exists: the owner does both.
- 2026-11-26: the real pools were built, after the frozen questions were committed (f522f8e)
  and before any retriever had been run on them. 12 full pools (3 of 3 retrievers, top 10
  each), 225 documents in all, 15 to 23 a question; nothing was skipped. `vector_search` read
  the cached passage vectors (43,101 passages, built 2026-11-25), which matched the corpus and
  model facts. `keyword_planned_terms` used plans written by the local model
  (`Qwen3.5-9B-Q4_K_M.gguf`, temperature 0, thinking off) served by llama.cpp on the
  processor, not by LM Studio on the graphics card as planned: the card was in use by another
  job and LM Studio could not load the model. Same model file, another server. Three things a
  reader of a later score must know. (1) A planned search term is searched as an exact
  phrase, so on three questions the planned terms found few documents (pcv1-q05: 1, q06: 3,
  q07: 2); the retriever ran, it was not skipped. (2) Of the 27 documents the questions cite
  as evidence, 26 are in their question's pool; one cited by pcv1-q09 is not, so a judgment
  made from the pools alone never sees it. (3) All three retrievers belong to the one system
  under test, so pooled recall on these pools says which of the three found what the others
  found too. It is not recall over the corpus.
- 2026-11-25: a pool that is current is never rebuilt, and a stale pool of a question that
  already has relevance judgments cannot be rebuilt at all (the edited question needs a new id).
  Reason: a judgment is about one question text and one document. Adding nominations from a
  later retriever to an existing pool is not built yet.
- 2026-11-26 (build step 11): topping up IS built now. `evalbench top-up-pools --adapter M:C`
  appends to each current pool the top-K documents of a later system that are not in it yet.
  It never changes or removes an existing entry and never rebuilds a pool; what it added is
  written under `top_ups` in `pools/index.json` and the files are pinned again. It was used
  twice: the four ProofLayer retrievers added 70 documents (4, 7, 6, 0, 3, 7, 12, 10, 9, 3, 3,
  6 for q01 to q12), then the same keyword search on PostgreSQL added 27 (1, 2, 1, 2, 3, 3,
  7, 0, 2, 3, 1, 2): 322 in all, and the provisional judge graded all 97 before any
  comparison (`docs/prooflayer/EVAL.md` section 3). The dataset version did not change: no
  question, corpus document or existing pool entry changed (`docs/DECISIONS.md` entry 17).
  A document that was already pooled keeps its old line; that a later retriever also
  proposed it is counted in `top_ups`, not written on that line.

**5. Labelling.**

- The guide is versioned and final before any expert judgment is collected.
- The labelling page is blind: no AI label, no verifier verdict, no retriever identity. One key
  per label; progress is saved with every keypress.
- Label records are append-only. A correction is a new record that names the one it replaces.
- Expert labels and provisional AI labels are never mixed in a score.
- 20% of items are re-labelled blind after at least seven days. Reported: Cohen's kappa, raw
  agreement, disagreements by category.
- A non-supported label carries one reason: wrong number, wrong entity, negation, background
  art, over-generalised, quote not in passage, or other (with a note).
- 2026-11-25: the page was built (`ui/evalbench_label.py`, rules in `evalbench.labelling`).
  Choices made while building it, recorded here because they fix what the data will mean:
  - A support item is shown without any id (the item id and the passage address give the
    origin away). A pooled document is shown with its public number and title.
  - A non-supported label is written only once its reason is chosen, as one record. "Undo last"
    shows the item again; the new answer is a record whose `supersedes` names the old one.
  - The retest sample is one item out of every five consecutive items of the labelling order,
    the one with the smallest hash, fixed in advance. Reason: any whole number of fives labelled
    so far holds exactly 20% retest items, and membership never changes as labelling goes on.
    The seven days run from the live first-pass record.
  - Relevance order: questions in their frozen order, the documents of one question shuffled by
    hash. Reason: the shuffle hides retriever rank; one question at a time keeps it in mind.
  - Expert labels are refused while the guide version ends in "-draft", unless
    `EVALBENCH_ALLOW_DRAFT_GUIDE=1` is set for a demo on a temp copy. No schema change.
- 2026-11-25 (later): a same-day "recheck" was added (pass "Recheck" on the page, rules in
  `evalbench.labelling`, list written by `benchmarks/evalbench/build_recheck.py`). Reason: the
  first pass of batch 1 was fast and missed six planted faults (LABEL-LOG.md), and the guide
  lets a plain slip be corrected with a new record.
  - It is a correction pass on a fixed list of 20 items: every item labelled alone whose label
    differs from the checker's verdict (13), plus 7 agreeing items chosen by hash so that the
    list is not an answer sheet. The 16 labels made after discussion with an AI are left out.
  - The page shows a recheck item exactly as in the first pass, plus one reminder line. The
    earlier label, the verdict and the group are not shown; the group file is never opened.
  - A recheck answer is a first-pass record whose `supersedes` names the earlier record and
    whose note starts with `recheck:`. It is written even when the label is unchanged. No
    schema change.
  - The retest rule above is unchanged: 20% of items, blind, after at least seven days. A
    recheck is not a retest and gives no pair for Cohen's kappa.

**6. Two tiers of result, never blurred.**

- Reproducible (CI, no model, no key, no GPU): schema and checksum checks, metric tests,
  citation evaluation on expert labels, keyword retrieval.
- Recorded (the owner's machine, Qwen 9B): full PatentFlow runs. Each carries a manifest (git
  commit, dataset version, corpus checksum, model and quantisation, temperature, verifier
  version, prompt hash, hardware), three repeats, and a stale warning when the dataset has moved
  on.
- Local inference is reported as $0 in API charges, not $0 in computing cost.
- The mock model tests infrastructure only; its scores are never shown as results.
- One real arm for the MVP: stock Qwen 9B.
- 2026-11-25: the reproducible tier was built (`evalbench validate`, `evalbench run`, result
  schema `evalbench.result/1`). `run` refuses a dataset that does not validate. A score with
  nothing to measure is null with a reason; the provisional-AI section is separate and flagged;
  every support score is also broken down by origin kind. Intervals are Wilson intervals on the
  labelled items as they are: not weighted back to the strata of the draw, not adjusted for
  several items from one document. Both corrections are owed before a headline number.
- 2026-11-25: the recorded tier is not built. The adapter can run the full pipeline for one
  question (`run_question`), tested with the mock model only; the three repeats, the run
  manifest and the stale warning are still to do.
- 2026-11-26: the recorded tier met the real model for the first time (Qwen 3.5 9B, Q4_K_M,
  local). Choices made then, recorded here because they fix what a recorded file means:
  - The result file is written after EVERY repeat, to the same path, with `"complete": false`
    until the last repeat is in. An unfinished file is shown as UNFINISHED and is not written
    up without `--allow-unfinished`. Reason: one question takes about 220 s, a full run about
    two hours, and a run that dies must not take its finished repeats with it.
  - Any error in one question fails that question only. An error the adapter did not raise
    on purpose is recorded as `unexpected <kind>: ...` and its traceback goes to the log.
  - `scope` says which questions were run. A run on a subset (`--questions`) is a smoke test:
    the report prints SUBSET and `evalbench.recorded_doc` refuses to write it up.
  - `scope.questions_unreviewed` counts the questions whose own notes say they were frozen
    without item-by-item expert review; when it is not zero, every page and document that
    prints required-fact recall prints "AI-written, unreviewed questions" beside it.
  - Latency per stage comes from the system's own stage timings (`stage_latency_s`). A stage
    tried twice counts twice. The stages need not add up to the total.
  - The manifest of each repeat carries `settings`: the values the adapter says change what a
    full run produces (documents read, passages a document, output tokens, timeouts).
- 2026-11-25 (later the same day): the recorded tier and the HTML report were built
  (`evalbench.recorded`, `evalbench.report`; commands `evalbench run --tier recorded --repeats 3`
  and `evalbench report RESULT.json [--recorded FILE]`). Tested with the mock model and a
  scripted stand-in only: no real model has run and no recorded result exists. Choices that fix
  what the data will mean:
  - A recorded run is refused unless the questions are frozen, and a real model is refused
    until its quantisation is stated (`--quantisation`), before the first model call. Reason: no
    API reports the quantisation, and a manifest with a gap is not a manifest.
  - Result schema `evalbench.recorded/1`: one manifest per repeat; the summary gives every
    repeat's value, the mean and the range. If any repeat lacks a value, the mean and range are
    null. Reason: an average over the repeats that happened to work reads as an average of all.
  - STALE means: the dataset name, its version, the corpus checksum or the frozen-questions
    checksum differs. A manifest that changed for another reason (a pool was added) is a note.
    `evalbench validate` prints STALE lines and counts them; it does not change the exit code.
    Reason: a stale result is a fault of that result file, not of the dataset.
  - Cost: the built-in price table holds no model. A local model is $0 in API charges and
    "not measured" in computing cost; an API model with no price in the table has an unknown
    charge (null), never $0.
  - Required-fact recall in a recorded run counts only the claims the system put in its final
    report. Pooled recall of the documents a full run read is not computed yet.
  - Result schema `evalbench.result/1` gained two fields, both additive:
    `citation_verification.expert.error_reasons` and `.consistency_retest` (kappa, raw
    agreement, disagreements, `too_small_to_interpret` under 30 pairs). The adapter contract
    gained one optional method, `model_facts()`. No change to `schema.py`.
  - The report prints a missing value in words, shows no score of a mock run, and keeps the
    provisional and recorded sections in their own boxes after the expert sections.

**7. Judge.** No LLM judge in any MVP score.

- Required-fact matching is rule-based (same passage, same key numbers and terms). The expert
  audits it for false positives and false negatives before it is described as a lower bound.
- 2026-11-25: built (`evalbench.matching`). A claim matches when it cites an evidence passage of
  the fact and its STATEMENT holds every key value and key term; a key found only in the claim's
  quote does not count (the statement is what the system asserts). Reason: the strict reading
  gives fewer false positives. Values keep their case ("5 M" is not "5 m"), terms do not, a
  plain plural of a term counts. A fact with no key is left unscored, not guessed. Every refusal
  that came close is returned as a near miss for the audit. Not audited yet: not a lower bound.
- The later judge test: development and held-out sets split by source document or family;
  confidence intervals, confusion matrices and per-label results reported; the judge is not the
  model being graded.
- Provisional pass marks, frozen before testing: kappa against the expert of at least 0.70 and
  no more than 0.10 below the expert's own re-test kappa. The re-test figure is a reference, not
  a ceiling. Passing is necessary, not sufficient, if the sample is small or unstable.
- 2026-11-26: built on the owner's order to build without stopping (`evalbench.judge`,
  `docs/evalbench/JUDGE.md`), earlier than this decision planned. The pass marks were applied
  as written and fixed in commit a33e4f7 before any item was judged, with three things settled
  beforehand: kappa must reach 0.70 on all expert labels and on the labels that were not
  AI-led; no retest exists, so the second mark is "not measurable", neither met nor failed;
  an unanswered item counts as a disagreement. No development set was split off: the prompt is
  the guide and was tuned on no benchmark item, so all 72 labels were test items. Result: FAIL
  (kappa 0.562 on 72, 0.426 on 56). The judge is the same model that wrote the system-output
  statements, which this decision said it should not be; that is a stated limit. Its labels are
  provisional AI and enter no score.
- 2026-11-26, later: version 2 of the judge (`evalbench.judge_v2`, `JUDGE.md` Part 2). This
  time the split this decision asks for was made: the 72 labelled items in a development half
  (35) and a held-out half (37) by source document, fixed and committed before any item was
  read (`sampling/judge_split_2.json`). The judge was shaped on the development half and on
  made-up probes, frozen with its rule, then run once. The rule: the same 0.70, on the
  held-out half, on all its labels and on those not AI-led; the retest mark still "not
  measurable". Result: PASS (kappa 0.898 on 37, 0.783 on 26; intervals 0.740 to 1.000 and
  0.465 to 1.000). "Passing is necessary, not sufficient, if the sample is small" applies in
  full: 37 items, one labeller, 11 AI-led labels. The judge is a larger model of the same
  family as the writer of the statements, still not an independent model. Its labels are
  provisional AI and enter no score.

**8. Boundary with examining work.**

- A deny-list (`evalbench/denylist.py`) keeps the session card, the docket folder, the
  office-action material and docket application numbers out of the repository. Generic rules run
  in CI; the list of private terms lives outside the repository and is checked locally.
- The corpus uses an old week and excludes applications where the labeller is or was the
  examiner of record.
- Labels are information judgments (does a quote support a statement, does a document disclose
  a topic), never patentability.
- Labelling is done in a personal capacity on public data. The README says the labels are the
  author's own judgments and not USPTO determinations.
- Two gates before the repository is public: a deny-list scan of the full git history and the
  redistribution check. (A third gate was dropped by the owner on 2026-11-26; see the README,
  "Before any public release".)

**9. Finish lines.**

- Stage A, harness complete: a clean clone runs `evalbench run` with no credentials and no GPU
  and writes valid JSON and HTML reports; CI passes schema, checksum, metric and integration
  tests; the labelling page works and saves progress; no unverified number appears as a headline
  result; PatentFlow's behaviour is unchanged.
- Stage B, first expert-verified benchmark: 40 to 60 expert-verified support items to start
  (the 40 existing items plus the first 20 of one seeded draw of about 160 from the stored
  runs); relevance judgments added a few questions at a time; expert-only scores with intervals,
  sample sizes and limitations; the delayed re-test completed.
- 200 support items is a target, not a requirement. No example is invented to reach it.
- 2026-11-25: the draw was made (`benchmarks/evalbench/draw_support_items.py`, recipe and counts
  in `datasets/patent-chem-v1/sampling/support_draw.json`). 160 items from the 16 landscape runs,
  by hash order under a fixed seed, in four strata defined by the verifier's own output; the
  labelling order is in blocks of 20 with the same mix of strata, so "the first 20" is one whole
  block. Reason for blocks: labelling can stop after any block and still be a stratified sample.
- A performance gate is switched on only when the 95% interval on the gated metric is within
  plus or minus 5 points (provisional). Until then CI reports the number and does not fail on it.
- The earlier precision gate, which runs on AI-written labels, stays only as a change detector
  and is never presented as validated performance.
- 2026-11-25: CI wiring done (`.github/workflows/tests.yml`): `evalbench validate`, `evalbench run`
  and `evalbench report` run on every push with no gate on any score; the old precision step is
  now named "Change detector on AI-written labels (provisional, not validated performance)".
  The places that presented its figure as a result were reworded (README, docs/history/PROGRESS.md,
  docs/history/TRANSFER-CHECK.md, benchmarks/VERIFIER-V3.md). Reason: no expert label exists, so no gate is
  defensible, and a figure on AI-written labels must not read as a result.
- 2026-11-25: Stage A was checked line by line against a fresh clone; the table is in
  `docs/evalbench/README.md` ("Stage A check"). Five lines MET. One NOT MET as written: the CI
  steps pass locally but the branch has never been pushed, so CI itself has not run them.
  The first clean clone found one test that passed only where the optional vector-search
  packages were installed; the test was fixed (DEBUGGING-NOTES 12) and the clone repeated.

## Stage A build order

1. Git-ignore the session card; deny-list scanner and test.
2. Schema, label resolution, file handling, metric definitions, with hand-worked tests.
   **Owner reviews the schema here.**
3. Corpus: measure the count, freeze the rule, build, write manifest and checksums.
4. Import the 40 provisional items; make the seeded draw.
5. Labelling guide draft and question drafts, for the owner to edit.
6. Labelling page, verified by rendering it.
7. PatentFlow adapter, dummy adapter, runner, JSON and HTML reports.
8. CI wiring; written audit of PatentFlow; three-project roadmap; run instructions.

Work is on the branch `evalbench-mvp`, committed locally per step, not pushed.

## Not in the MVP

The LLM judge, a second model, MLflow, PDF or OCR ingestion, new retrieval methods, paper or
financial adapters, ProofLayer, the cloud application, any change to PatentFlow's behaviour,
and any public release.
