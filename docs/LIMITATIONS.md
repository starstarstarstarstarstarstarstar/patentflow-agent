# Limitations: every known weakness in one place

This page collects what is weak, what was measured against weak ground, and what was never run.
Each line points to the page that has the detail. If a claim elsewhere in this repository
seems stronger than a line here, this page is the one to believe.

Back to the [front page](../README.md).

## 1. Who wrote and who checked

- **An AI coding agent wrote almost all of the code and the documents**, under the owner's
  direction, most of it in one unattended run of 23 steps on 2026-11-26
  ([BUILD-REPORT.md](history/BUILD-REPORT.md)). The owner is a patent expert who is learning Python.
- **No person reviewed the code of the web service, its security, or any picture of a page.**
  Two parts of the service were read a second time by an AI, which found 15 faults; that is
  evidence that a first version has faults, not evidence that the second has none.
- **"Tested" means a named test passed.** Nowhere in these pages does it mean secure, reliable
  or correct in general.

## 2. The labels (the ground everything expert stands on)

Detail: [evalbench/LABEL-LOG.md](evalbench/LABEL-LOG.md).

- **72 labels, one labeller.** No second expert, so no agreement between experts was measured.
  No retest exists, so the labeller's agreement with themselves was not measured either.
  Labelling is closed; these will not improve.
- **The labeller missed planted faults.** Of 6 planted faults that only reading finds, 0 were
  caught in the first pass and 3 after a second look. Three labels known to be wrong are still
  in the key the scores use (con-E025, con-E027, con-E030).
- **16 of the 72 labels follow an answer the labeller asked an AI for.** They are an AI's
  reading confirmed by the expert, not a blind judgment.
- **The checker's current rules were designed on seven of the documents the labelled items
  come from.** The expert figure is therefore partly a score on material the rules were shaped
  on.
- **So: accuracy 0.653 (0.538 to 0.752), precision 40 of 41 and recall 40 of 50 are a pilot
  reading.** They say how often the checker agrees with this labeller. They are not a validated
  accuracy.
- Intervals treat every item as independent. They are not adjusted for several items coming
  from one document and not weighted back to the strata the items were drawn from.
- 5 label records made before the reason rule pair a label with a reason that does not belong
  to it. They are kept as recorded; `evalbench validate` prints them as a note.

## 3. The questions and everything built on them

- **The 12 questions and their 50 required facts were written by an AI and frozen without
  item-by-item expert review**, on the owner's instruction. No figure built on them is an
  expert figure.
- **No expert relevance judgment exists and none will.** Every retrieval figure rests on a
  model judge that is not calibrated and cannot be. The expert retrieval cells read "awaiting
  expert labels", which means unknown, not zero.
- **Pooled recall is not recall over the corpus.** A relevant document no retriever nominated
  is invisible to it.
- **The required-fact matcher is rule-based and nobody audited it.** It is neither a lower nor
  an upper bound.
- **12 questions is few.** Most differences between systems are inside the noise; where one is
  outside, it is one look among several.
- **The LLM support judge: version 1 failed its calibration, version 2 passed on a held-out
  half, and neither scores anything.** Version 1: kappa 0.562 on 72, 0.426 on the 56 labels
  that are not AI-led; 0.70 was needed on both. Version 2 (2026-11-26) was shaped on 35 of the
  labelled items and scored once on the other 37: kappa 0.898 (interval 0.740 to 1.000), and
  0.783 on the 26 not AI-led (interval 0.465 to 1.000). On those same 37 items version 1 scored
  0.668 and 0.605. What stands beside the pass: it is a point estimate on few items against
  one labeller with a measured miss rate; 11 of the 37 labels are AI-led; on the half it was
  shaped on it scores 0.624; the held-out half was the easier half for version 1 as well; it
  lets through 2 of 20 planted faults (version 1: 1 of 20); it calls 152 of 200 items
  `supported` where version 1 called 130, and 15 of the 22 that moved have no expert label.
  On 200 new constructed items (2026-11-27, by construction, not expert, never added to the
  37) it scores kappa 0.887 (0.828 to 0.939), 99 of 100 planted faults rejected and 100 of 100
  clean accepted; but those items are easy (whole-sentence quotes, one change each), and the
  162 real faults counted by script were all decided by its address check, not by the model.
  Its labels score nothing ([evalbench/JUDGE.md](evalbench/JUDGE.md)).

## 4. The datasets

- `patent-chem-v1`: 325 applications from three publication weeks of January 2021 in six
  chemistry classes. Nothing here says how a system behaves on other fields.
- The 160 drawn support items come from runs on a 2024 publication week; their documents are
  not in the corpus, and each item carries its own passage text.
- The 40 constructed items probe chosen failure modes and are easier than real output. Their
  statements have a median of 2.5 content words, which is why they never showed the two
  blind spots the papers showed (section 5).
- Redistribution: two points in the dataset's `REDISTRIBUTION.md` are marked UNVERIFIED.
- `papers-mini-v0`: 15 arXiv papers. **By construction only.** No label exists, none may be
  added, and no figure on it may be called accuracy.
- One of the 15 papers (2503.01022, public, CC BY) carries the word "CONFIDENTIAL" in a page
  header of its PDF, and that word is in the corpus text. Kept; for the owner to decide.
- **Financial filings: nothing is built.** One paragraph describes the work
  ([evalbench/README.md](evalbench/README.md)).

## 5. The checker

Detail: [prooflayer/VERIFY.md](prooflayer/VERIFY.md), [prooflayer/EVAL.md](prooflayer/EVAL.md) section 7.

- **Rules version 4 let a swapped name through (0 of 28 caught) and a swapped unit (0 of 13).**
  A statement passes when 8 in 10 of its words are in the quote, and the checker knows 11
  units, all from battery chemistry. In a sentence-long statement one wrong word is inside that
  margin.
- **Rules version 5 (2026-11-26) rejects both, by construction only:** unit 7 of 7 and name
  16 of 16 on the development papers, 6 of 6 and 12 of 12 on the held-out papers, scored once.
  Both halves were made by the same planting script, so this shows the rule holds across
  papers, not across the kinds of mistake a real model makes. The script replaces exactly one
  word and the rule looks for exactly one replaced word. Detail:
  [evalbench/CHECKER-V5.md](evalbench/CHECKER-V5.md).
  Before and after, by construction (a script planted each fault; this is not accuracy):

  | What was counted | Before (rules version 4) | After (rules version 5) |
  |---|---|---|
  | Held-out papers: swapped units caught | 0 of 6 | 6 of 6 |
  | Held-out papers: swapped names caught | 0 of 12 | 12 of 12 |
  | Held-out papers: all planted faults caught | 36 of 58 | 54 of 58 |
  | Held-out papers: clean items passed | 58 of 58 | 58 of 58 |
  | Development papers: swapped units caught | 0 of 7 | 7 of 7 |
  | Development papers: swapped names caught | 0 of 16 | 16 of 16 |
  | Development papers: all planted faults caught | 43 of 67 | 66 of 67 |
  | Development papers: clean items passed | 67 of 67 | 67 of 67 |
  | Patent controls: clean passed, planted faults caught | 20 of 20, 18 of 20 | 20 of 20, 18 of 20 |
  | Patent items where the checker agrees with the labeller | 47 of 72 | 47 of 72 |
  | Patent items whose verdict changed | | 0 of 200 |

- What version 5 still lets through: an ordinary word swapped for another ("silicon" for
  "germanium"), a name written like an ordinary word, two words swapped in a row, and any swap
  in a statement that does not follow its quote word for word.
- What version 5 wrongly rejects (made-up text, pinned by tests): "2 hours" for "2 h", two
  abbreviations of one material, a list of two names in the other order with words between.
- On the 160 real PatentFlow outputs the new rules fire 0 times. No cost there, and no
  evidence there either.
- 5 of 30 added conditions pass as supported, and 10 more pass as "partial".
- 2 of 20 planted faults in the patent controls pass (con-E036, con-E037).
- It holds back true statements. Recall for "supported" against the labeller is 40 of 50.
- The word check is literal. Rules version 6 (round 2) folds -ing, -ed and a final e ("adding" and "Added"),
  nothing more: other forms of a word are still different words to it.
- The name and unit gap was closed in rules version 5 (above). Rules version 6 (round 2) released 6 of
  34 correct held-back facts in a fresh sample (AI reading). **Nothing else in this list was fixed**:
  added conditions, the two patent controls and recall against the labeller (40 of 50) are as they were.
- The optional model judge beside the rules is off and was never run with a model.

## 6. The engine

- **PDF parsing has no accuracy figure.** Three papers were parsed and the output read by an
  AI: 5 of 7 tables found in one paper, with merged rows; formulas in fragments; page numbers
  and figure words kept; page headers inside sentences; no References heading found in 6 of 15
  papers ([prooflayer/INGEST-LIMITS.md](prooflayer/INGEST-LIMITS.md)).
- **OCR was run on one made page.** No real scan.
- Chunk size and overlap were never compared. The cuts were judged by nobody.
- "Found first 188 of 203" (SQLite) and "180 of 203" (PostgreSQL) in the storage page are a
  self-check with the query cut out of the chunk. They are not retrieval quality.
- PostgreSQL keyword ranking is `ts_rank`, not BM25; it scored lower than SQLite's BM25 on the
  provisional figures (0.778 against 0.818).
- pgvector's approximate search (HNSW) was never compared with exact search.
- The reranker leaned to a loss on the provisional figures and is off.
- **The plain answer pipeline matched 5 of 50 required facts** where PatentFlow's pipeline
  matched 15. More chunks did not help. The evidence quote was inside the shown chunks for only
  12, 23 and 34 of 50 facts at 8, 24 and 80 chunks.
- **The agent matched 9 of 50** for about 3.4 times the time and 5.8 times the model calls.
  Better on 3 of 12 questions, the same on 9. 10 of 13 extra rounds added no fact. The control
  "extra rounds with no rewrite" was not run, so "the rewrite helped" is a guess.
- The engine's own API has no sign-in, no rate limit and keeps ingest records in memory.
- **On a new machine vector search does not work until one script is run**
  (`benchmarks/prooflayer/fetch_embedder.py`): the engine never downloads a model. Seen in a
  clean clone on 2026-11-26.
- The engine looks for its models in `~/.cache/huggingface/hub` only. It does not follow the
  `HF_HOME` variable, so a model kept in another folder is reported as not installed. Seen in
  the same clean clone; not changed.
- Speed: no figure anywhere is a benchmark. Every time given is one observation on one machine.
- PyMuPDF is under the AGPL or a paid licence; two of its dependencies state no licence, not
  verified ([DECISIONS.md](DECISIONS.md), entry 9).

## 7. PatentFlow on the engine

- The engine path is the default by a rule written before the results, not because it was
  shown better: 7 of 17 required facts in every arm, on 4 questions and 1 repeat.
- By construction, at 15 passages a document the engine path kept the evidence passage for 24
  of 50 facts against 25 on the old path (a loss); at 40 passages, 47 against 42.
- All 12 questions with 3 repeats were never run on the engine path.
- PatentFlow's own published figures ([patentflow/README.md](patentflow/README.md)) were graded
  by a second model, not by an expert, and its page lists what they do not show.

## 8. The web service

Detail: [cloud/SECURITY.md](cloud/SECURITY.md) section 11, [cloud/SPEC.md](cloud/SPEC.md) section 5.

- **Not deployed. Never behind a real domain.** HTTPS, the redirect to it and the secure cookie
  were never run. No certificate was ever obtained.
- **No review by a person. No penetration test. No load test.**
- No password reset, no email confirmation, no way to change a password, no second factor.
- **The parser runs unsandboxed inside the worker**, which holds the database password and can
  read every user's uploads. A PDF that breaks the parser breaks out into that.
- Two fixes in the job queue have no test: the lock order, and the retry of a duplicate upload
  against a delete.
- Several worker processes under load, and a kill during a database write, were never run.
- The service believes `X-Forwarded-For` from one fixed address on the Docker network.
- The database container is the stock image and runs as root inside the container.
- The cost table only grows; nothing deletes old rows. Tracing overhead was not measured.
- **Langfuse and an OTLP collector were never sent anything.** A test builds the exporters;
  there was no account and no collector to send to.
- No metrics (counters, histograms), only traces and logs.
- Cost: only a local model was ever called. No API model has a price in the price file, so no
  dollar figure for a paid model exists here.
- The dashboard module is said to do no arithmetic and a test holds that for `+ - * /` and the
  usual functions; it does count two lists with `len()`.
- One service file imports `evalbench`, on purpose ([DECISIONS.md](DECISIONS.md), entry 30).

## 9. The page

- **Looked at by an AI only**, in one browser at one window size. No person, no phone, no
  second browser, no screen reader.
- **The real model was never driven through the page.** Every picture and every browser test
  used a script in the model's place.
- The browser test files are not type-checked.
- One unit test of the page failed once and passed in every later run, unexplained.

## 10. Containers, CI and deployment

Detail: [cloud/DEPLOY.md](cloud/DEPLOY.md) sections 8 and 9.

- **Both GitHub workflows have never run on GitHub.** They pass a linter. The branch was never
  pushed. A first run may fail on something a linter cannot see.
- The deploy job has never run. The production compose file was parsed, never started.
- Images are 1.3 GB and 1.8 GB. Package versions are lower bounds, not pinned; base images are
  named by tag, not by digest. No image was scanned for known vulnerabilities.
- No reboot test, no restore from a backup, no full disk, no arm64 build.
- The server prices in the deployment page were read by a tool on 2026-11-26 and checked by no
  person. The model's cost is not in them.
- The worker's healthcheck shows that it reaches the database, not that it takes jobs.

## 11. What the final check did and did not cover

On 2026-11-26 the branch was cloned into an empty folder and run with an empty home folder:
install, 1179 tests passed and 7 skipped, `evalbench validate`, `run`, `report`, the page's 57
tests and build, the containers, the 11 browser tests ([BUILD-REPORT.md](history/BUILD-REPORT.md)).

- It ran on the same machine that built everything: same operating system, same Docker, same
  Python 3.13, a warm package cache and already-built image layers. Python 3.11 and 3.12 are
  named in CI and were not run in that check.
- The 7 skipped tests did not run there: 3 need model files, 4 need private or large files.
- It checked that things run. It did not check that any answer is right.
- The full check (with the containers) tested the commit before these front pages were written.
  The commit that holds the pages was then cloned the same way and passed its tests (1185 passed,
  7 skipped); the containers were not started a second time.

## 12. Round 2 (2026-11-27)

Every figure with its source: [CASE-STUDY.md](CASE-STUDY.md). The weak points, in short:

- Retrieval: on-topic 151 of 160 is a CPC proxy, counted by script, one run per question. Q16 lost one on-topic
  document; 6 of 16 questions have a lower checker rate after (Q05 89.2% to 70.4%); not studied.
  [patentflow/RETRIEVAL-ROUND-2.md](patentflow/RETRIEVAL-ROUND-2.md).
- Checker version 6: 28 of 34 correct fresh facts still held back; the fresh audit is one AI reading of 40; the bound
  on wrong facts released (0 of 5) reaches 0.43. [../benchmarks/VERIFIER-V6.md](../benchmarks/VERIFIER-V6.md).
- Real faults: overclaim caught 1 of 3, and not for its fault; expert cells of 1 to 23; the frame is the runs
  version 6 was tuned on; expert and AI reader disagree on bare alloy lines.
  [evalbench/REAL-FAULTS.md](evalbench/REAL-FAULTS.md).
- Judge growth: the 200 constructed items are easy and the planting script mislabels 8 of them; the 162 real faults
  never reached the model; the judge still scores nothing. [evalbench/JUDGE.md](evalbench/JUDGE.md) Part 3.
- Parser on 16 unseen file wrappers: claim numbers continuous in only 8 of 16; double-bracket deletions not read
  (32 claims); all picks filed on one day; no fix made.
  [../benchmarks/prosecution/unseen-2/RESULTS.md](../benchmarks/prosecution/unseen-2/RESULTS.md).
- History: the art unit number is in 92 of 108 commits and on two pushed branches; the tree is clean. Nothing was
  rewritten. [HISTORY-SCRUB-PLAN.md](HISTORY-SCRUB-PLAN.md).

## 13. Checker version 8 (2026-11-28)

- Official checker (DECISIONS 35). On the owner's gate 1 labels: 0 of 106 released facts wrong (upper bound 4.3%,
  above the 2% limit, so PROVISIONAL); version 7 was 6 of 112 (6.0%, FAIL). True facts released 95.3% for both.
- Best case: rule A was designed on those 6 wrong facts. On labels it never saw (patent-chem-v1) it held back
  5 true facts for 1 wrong one. Not measured on new patents: the AI labeller failed calibration (kappa 0.27).
  [evalbench/CHECKER-V8.md](evalbench/CHECKER-V8.md).
