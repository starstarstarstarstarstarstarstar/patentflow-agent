# ProofLayer: evaluation record

Every engine change that could move quality is run through EvalBench against a named baseline
and written down here, losses beside wins (CONTRACT decision D10). Newest entry last.

Every figure says what it was measured against: `expert` (the 72 labels, limits in
`docs/evalbench/LABEL-LOG.md`), `by construction` (planted faults), or `provisional AI`.
How to read a difference between two runs: `docs/evalbench/EXPERIMENTS.md`.

## 1. The rule-based checker moved into the engine (build step 08, 2026-11-26)

Change: `src/patentflow/pipeline/verification.py` became `src/prooflayer/verify/rules.py`
plus a thin PatentFlow layer. Intended effect on quality: none.

Baseline: the checker at commit 62e1d23 (version 4, before the move).

| What was compared | Baseline | After the move |
| --- | --- | --- |
| Verdict, checks and warnings on all 200 items (one sha256 over the dump) | `273941c2b265...` | the same |
| Constructed items, by construction: clean passed | 20 of 20 | 20 of 20 |
| Constructed items, by construction: planted faults rejected | 18 of 20 | 18 of 20 |
| The 160 system outputs: supported / partial / unsupported or invalid | 99 / 18 / 43 | 99 / 18 / 43 |
| `compare_verifier.py` output (50 lines) | as printed in `docs/evalbench/CHECKER-V4.md` | 49 lines identical; line 2 names the new file and its sha256 |

The same through EvalBench (`evalbench compare A B --markdown`, support rows; the retrieval
rows do not touch the checker and read `no difference` or `not comparable`).
A = `rep-20261126T084524Z-99e037` (commit 9d53cf3, before the move),
B = `rep-20261126T093203Z-4472c9` (commit 6a09a39, after it):

| Measure | Measured against | A | B | B - A | Reading |
|---|---|---|---|---|---|
| Support verdicts: accuracy against expert labels | expert | 0.653 = 47 of 72 (0.538 to 0.752) | 0.653 = 47 of 72 (0.538 to 0.752) | +0.000 | no difference |
| Support verdicts, 'supported' precision: of the items it calls supported, how many the expert does | expert | 0.976 = 40 of 41 (0.874 to 0.996) | 0.976 = 40 of 41 (0.874 to 0.996) | +0.000 | no difference |
| Support verdicts, 'supported' recall: of the items the expert calls supported, how many it lets through | expert | 0.800 = 40 of 50 (0.670 to 0.888) | 0.800 = 40 of 50 (0.670 to 0.888) | +0.000 | no difference |
| Constructed controls: clean items passed | by construction | 20 of 20 | 20 of 20 | +0 | no difference |
| Constructed controls: planted faults rejected | by construction | 18 of 20 | 18 of 20 | +0 | no difference |
| Support verdicts: accuracy against AI-written labels (a change detector only, never a result) | provisional AI | 0.925 = 37 of 40 (0.801 to 0.974) | 0.925 = 37 of 40 (0.801 to 0.974) | +0.000 | no difference |

Item by item on the 72 expert-labelled items: only A agrees with the label on 0, only B on 0.

Result: no verdict moved. Not a win and not a loss; the expert figures in
`docs/evalbench/LABEL-LOG.md` stand as they were.

## 2. The optional second-opinion judge (build step 08, 2026-11-26)

Change: `JudgeVerifier` may drop a `supported` claim to `partial`. It is OFF by default.

Baseline: `rules/4` alone. Compared with: `rules/4+judge/1`, COMPUTED from the stored answers
of the EvalBench judge (provisional AI, Qwen 3.5 9B, one run); no model was called and
`JudgeVerifier` itself was not run over the items.

| Measured against | What | rules/4 alone | rules/4 + judge |
| --- | --- | --- | --- |
| (count) | of 200 items, verdict `supported` | 121 | 104 |
| by construction | clean items passed | 20 of 20 | 18 of 20 |
| by construction | planted faults rejected | 18 of 20 | 19 of 20 |
| expert, n=72 | passes the labeller also calls supported | 40 of 41 (0.874 to 0.996) | 35 of 35 (0.901 to 1.000) |
| expert, n=72 | labeller-supported items that pass | 40 of 50 (0.670 to 0.888) | 35 of 50 (0.562 to 0.809) |
| expert, n=72 | same label as the labeller, four labels | 47 of 72 (0.538 to 0.752) | 43 of 72 (0.482 to 0.703) |

Of the 17 statements the judge would drop, the answer is known for 6: 2 right drops, 4 wrong
drops. 11 are unlabelled.

Result: every pair of intervals overlaps, so no difference is shown. The point estimates
lean towards a loss (fewer good statements pass). Decision: the judge stays off by default.
Full output and limits: `docs/prooflayer/VERIFY.md`. Reproduce:
`.venv/bin/python benchmarks/evalbench/second_opinion_effect.py`.

## Step 10: chunking and storage (no EvalBench run; said here so nobody looks for one)

Step 10 added the chunker and the two stores. No pipeline uses them yet, so there is nothing
EvalBench could score, and no row was added to the tables above. What step 10 did measure is
of two other kinds, both in `docs/prooflayer/STORE.md` and `docs/prooflayer/CHUNKING.md`:

- exact checks: 214 of 214 chunks of three real papers read back from both databases at
  their spans; a second ingest changed no row count;
- checks by construction: a phrase copied out of a chunk finds that chunk first 188 of 203
  times on SQLite and 180 of 203 on PostgreSQL. The query is cut from the answer, so this
  is not retrieval quality.

Owed by the retrieval step (D10): chunk size and overlap (1200 and 150 are starting values),
and SQLite's BM25 against PostgreSQL's `ts_rank`, each run through EvalBench against a named
baseline.

## 3. Retrieval: the engine's four retrievers against PatentFlow's three (build step 11, 2026-11-26)

**Read this first.** Every figure in this section is `provisional AI`: the grades come from a
language model (local Qwen 3.5 9B, prompt version 1) that is NOT calibrated and cannot be,
because no expert relevance label exists. The 12 questions are AI-written and were frozen
without expert review. Nothing here is an expert figure and nothing here is a headline.
What the section can honestly say is whether two retrievers were told apart on these grades.

### What was run

- The system under test is the engine as built: each of the 325 corpus documents written out
  as plain text (title, then its passages), parsed by `PlainTextParser`, cut by
  `StructureChunker` (1200 characters, 150 overlap) into 24,693 chunks, saved in a
  `SqliteStore`, each chunk embedded with bge-small-en-v1.5. A document's place is the place
  of its best chunk. Adapter: `src/evalbench/adapters/prooflayer.py`.
- Baseline: PatentFlow's three retrievers, unchanged (`src/evalbench/adapters/patentflow.py`).
  They rank whole documents (keyword) or 43,101 original passages (vector); the engine ranks
  its own chunks. So this compares two systems end to end, not one setting.
- Pools were topped up first, as EvalBench SPEC decision 4 requires. The four new retrievers'
  top 10 held 70 (question, document) pairs nobody had graded. `evalbench top-up-pools`
  appended them to the pools; the same judge graded them (70 of 70; one document failed on
  the first pass with an HTTP 400 from the model server and was graded on a second start).
  Their grades: 22 not relevant, 46 on topic only, 2 disclose what was asked. The pool now
  holds 295 pairs, all graded: 80 / 160 / 55.
- Because 2 more grade-2 documents are now known (55, was 53), PatentFlow's own figures moved
  a little from step 04 (0.871 / 0.788 / 0.852 then). The figures below are all on the same
  295 grades.

### The table

Measured against: provisional AI (AI-written, unreviewed questions). K = 10. Judged = share
of each top 10 that has a grade.

| System | Retriever | Mean pooled Recall@10 over 12 questions (95% interval) | Grade-2 documents found, all questions together (95% interval) | Judged | Questions with fewer than 10 documents returned |
| --- | --- | --- | --- | --- | --- |
| patentflow | `keyword_question` | 0.863 (0.726 to 0.972) | 40 of 55 = 0.727 (0.598 to 0.827) | 1.00 | none |
| patentflow | `keyword_planned_terms` | 0.778 (0.609 to 0.932) | 36 of 55 = 0.655 (0.523 to 0.766) | 1.00 | q05, q06, q07 |
| patentflow | `vector_search` | 0.842 (0.708 to 0.950) | 40 of 55 = 0.727 (0.598 to 0.827) | 1.00 | none |
| prooflayer | `pl_keyword` | 0.826 (0.668 to 0.944) | 37 of 55 = 0.673 (0.541 to 0.782) | 1.00 | none |
| prooflayer | `pl_vector` | 0.887 (0.781 to 0.972) | 43 of 55 = 0.782 (0.656 to 0.871) | 1.00 | none |
| prooflayer | `pl_hybrid` | 0.908 (0.794 to 1.000) | 44 of 55 = 0.800 (0.676 to 0.884) | 1.00 | none |
| prooflayer | `pl_hybrid_rerank` | 0.854 (0.737 to 0.955) | 42 of 55 = 0.764 (0.637 to 0.856) | 1.00 | q06 (5), q11 (9) |

Pooled Recall@10 = grade-2 documents in the top 10 / grade-2 documents known in the judged
pool. It is not recall over the corpus: a relevant document nobody nominated is invisible.
Two questions have 11 known grade-2 documents, so no retriever can reach 1.0 on them.

### Pair by pair (`evalbench compare`, difference per question, 95% bootstrap interval over the 12 questions)

| A | B | A | B | B - A | Reading |
| --- | --- | --- | --- | --- | --- |
| patentflow `keyword_question` | prooflayer `pl_keyword` | 0.863 | 0.826 | -0.037 (-0.130 to +0.050) | inside the noise |
| patentflow `vector_search` | prooflayer `pl_vector` | 0.842 | 0.887 | +0.045 (-0.011 to +0.116) | inside the noise |
| patentflow `keyword_question` | prooflayer `pl_hybrid` | 0.863 | 0.908 | +0.045 (-0.041 to +0.164) | inside the noise |
| prooflayer `pl_hybrid` | prooflayer `pl_hybrid_rerank` | 0.908 | 0.854 | -0.054 (-0.137 to +0.000) | inside the noise |
| prooflayer `pl_keyword` | prooflayer `pl_hybrid` | 0.826 | 0.908 | +0.082 (+0.023 to +0.164) | outside the noise |

### What this does and does not show

- **No engine retriever was told apart from a PatentFlow retriever.** Three comparisons, all
  inside the noise. The engine's keyword search leans lower than PatentFlow's (37 against 40
  documents found), its vector search and hybrid lean higher (43 and 44 against 40). A lean
  is not a result.
- **The reranker did not help, and leans towards a loss.** Hybrid found 44, hybrid plus
  rerank 42; the interval ends exactly at zero. It lost one document on q02 and one on q08.
  On the two questions where it returned fewer than 10 documents it lost nothing (2 of 2 and
  1 of 1 found). Decision: the reranker stays off by default. This is the loss D10 asks to
  be written beside the wins.
- **Hybrid against the engine's own keyword search is the one difference outside the noise**
  (+0.082). Treat it with care: it is one of five comparisons, the five pairs were chosen
  after the seven means had been printed, there are 12 questions, and the grades are an AI's.
  With five looks at a 95% interval, one false alarm is not rare.
- **Why the engine's keyword search may trail PatentFlow's (not tested):** PatentFlow scores a
  whole document with its title weighted three times and drops the question's filler words;
  the engine scores single chunks and keeps every word. Nobody ran either change alone.

### Limits

- Provisional AI grades from an uncalibrated judge, on AI-written, unreviewed questions. A
  different judge could reorder every row.
- 12 questions. Every interval is wide: the smallest spans 0.19.
- The grades were given in two sittings (225 pairs in step 04, 70 in this step) by the same
  model and prompt. The model server was loaded again in between; the two sittings were not
  checked against each other by regrading any pair.
- The 70 appended documents were proposed only by the engine's retrievers. All seven top 10
  lists are fully graded, so the rows are comparable in EvalBench's sense, but a pool built
  from seven lists still misses whatever all seven missed.
- One run. Retrieval here has no randomness (exact search, fixed tie-breaks), so a repeat on
  this machine should give the same lists; that was not checked by running it twice, and
  another processor can change a cosine in the last decimals.
- `pl_hybrid_rerank` reads 100 chunks per question; on two questions those held fewer than
  10 different documents, so its list was shorter than the others'.
- SQLite only. PostgreSQL's `ts_rank` keyword ranking was NOT run through EvalBench
  (`docs/prooflayer/STORE.md` says why the two differ). Still owed.
- One chunk setting (1200 / 150). Chunk size and overlap were NOT compared. Still owed.
- The engine's parser saw plain text made from the corpus passages, not the original patent
  XML or a PDF, so nothing here measures ingest.
- No speed figure. Building the store (chunking and embedding 24,693 chunks on the processor,
  on a machine busy with other work) took 862 seconds, once; a search was not timed.

### Reproduce

    .venv/bin/evalbench top-up-pools --adapter evalbench.adapters.prooflayer:ProofLayerAdapter   # adds nothing now
    .venv/bin/evalbench run --out var/evalbench/step11/patentflow.json
    .venv/bin/evalbench run --adapter evalbench.adapters.prooflayer:ProofLayerAdapter --out var/evalbench/step11/prooflayer.json
    .venv/bin/python -I benchmarks/prooflayer/retrieval_table.py var/evalbench/step11/patentflow.json var/evalbench/step11/prooflayer.json
    .venv/bin/evalbench compare RUN_A@keyword_question RUN_B@pl_hybrid --markdown

Runs in the registry on this machine: `rep-20261126T105927Z-7db819` (patentflow) and
`rep-20261126T110009Z-52df64` (prooflayer). The first run builds the store (about 15 minutes);
it needs the embedding model in the Hugging Face cache and, for the fourth retriever, the
reranker (`benchmarks/prooflayer/fetch_reranker.py`). Without them the missing retrievers are
reported as not built and nothing stands in for them.
