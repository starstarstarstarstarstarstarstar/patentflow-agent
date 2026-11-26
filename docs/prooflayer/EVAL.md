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

## 3. Retrieval: the engine's retrievers against PatentFlow's three (build step 11, 2026-11-26)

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
  of its best chunk. Adapter: `src/evalbench/adapters/prooflayer.py`, class `ProofLayerAdapter`.
- The same 24,693 chunks were also saved in PostgreSQL and searched by keyword only
  (`ProofLayerPostgresAdapter`, retriever `pl_keyword_pg`): the comparison of SQLite's BM25
  with PostgreSQL's `ts_rank` that step 10 left owed.
- Baseline: PatentFlow's three retrievers, unchanged (`src/evalbench/adapters/patentflow.py`).
  They rank whole documents (keyword) or 43,101 original passages (vector); the engine ranks
  its own chunks. So this compares two systems end to end, not one setting.
- Pools were topped up first, as EvalBench SPEC decision 4 requires. The new retrievers' top
  10 held documents nobody had graded: 70 pairs from the four SQLite-backed retrievers, then
  27 more from the PostgreSQL keyword search. `evalbench top-up-pools` appended them and the
  same judge graded all 97 (one document failed on the first pass with an HTTP 400 from the
  model server and was graded on a second start).

  | Sitting | Pairs | Not relevant (0) | On topic only (1) | Discloses what was asked (2) |
  | --- | --- | --- | --- | --- |
  | Step 04, the three PatentFlow retrievers | 225 | 58 | 114 | 53 |
  | Step 11, four engine retrievers on SQLite | 70 | 22 | 46 | 2 |
  | Step 11, engine keyword search on PostgreSQL | 27 | 15 | 11 | 1 |
  | All | 322 | 95 | 171 | 56 |

- Because 3 more grade-2 documents are known now (56, was 53), PatentFlow's own figures moved
  a little from step 04 (0.871 / 0.788 / 0.852 then). Every figure below is on the same 322
  grades.

### The table

Measured against: provisional AI (AI-written, unreviewed questions). K = 10. Judged = share
of each top 10 that has a grade.

| System | Retriever | Mean pooled Recall@10 over 12 questions (95% interval) | Grade-2 documents found, all questions together (95% interval) | Judged | Questions with fewer than 10 documents returned |
| --- | --- | --- | --- | --- | --- |
| patentflow | `keyword_question` | 0.858 (0.722 to 0.972) | 40 of 56 = 0.714 (0.585 to 0.816) | 1.00 | none |
| patentflow | `keyword_planned_terms` | 0.775 (0.604 to 0.932) | 36 of 56 = 0.643 (0.512 to 0.755) | 1.00 | q05, q06, q07 |
| patentflow | `vector_search` | 0.833 (0.705 to 0.949) | 40 of 56 = 0.714 (0.585 to 0.816) | 1.00 | none |
| prooflayer | `pl_keyword` (SQLite BM25) | 0.818 (0.663 to 0.939) | 37 of 56 = 0.661 (0.530 to 0.771) | 1.00 | none |
| prooflayer | `pl_vector` | 0.877 (0.778 to 0.962) | 43 of 56 = 0.768 (0.642 to 0.859) | 1.00 | none |
| prooflayer | `pl_hybrid` | 0.897 (0.784 to 0.983) | 44 of 56 = 0.786 (0.662 to 0.873) | 1.00 | none |
| prooflayer | `pl_hybrid_rerank` | 0.845 (0.724 to 0.946) | 42 of 56 = 0.750 (0.623 to 0.845) | 1.00 | q06 (5), q11 (9) |
| prooflayer-postgres | `pl_keyword_pg` (`ts_rank`) | 0.778 (0.629 to 0.903) | 37 of 56 = 0.661 (0.530 to 0.771) | 1.00 | none |

Pooled Recall@10 = grade-2 documents in the top 10 / grade-2 documents known in the judged
pool. It is not recall over the corpus: a relevant document nobody nominated is invisible.
Two questions have 11 known grade-2 documents, so no retriever can reach 1.0 on them.

### Pair by pair (`evalbench compare`, difference per question, 95% bootstrap interval over the 12 questions)

| A | B | A | B | B - A | Reading |
| --- | --- | --- | --- | --- | --- |
| patentflow `keyword_question` | prooflayer `pl_keyword` | 0.858 | 0.818 | -0.040 (-0.130 to +0.045) | inside the noise |
| patentflow `vector_search` | prooflayer `pl_vector` | 0.833 | 0.877 | +0.044 (-0.012 to +0.115) | inside the noise |
| patentflow `keyword_question` | prooflayer `pl_hybrid` | 0.858 | 0.897 | +0.039 (-0.041 to +0.146) | inside the noise |
| prooflayer `pl_hybrid` | prooflayer `pl_hybrid_rerank` | 0.897 | 0.845 | -0.052 (-0.135 to +0.000) | inside the noise |
| prooflayer `pl_keyword` | prooflayer `pl_hybrid` | 0.818 | 0.897 | +0.079 (+0.021 to +0.159) | outside the noise |
| prooflayer `pl_keyword` (SQLite) | prooflayer-postgres `pl_keyword_pg` | 0.818 | 0.778 | -0.040 (-0.149 to +0.044) | inside the noise |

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
  (+0.079). Treat it with care: it is one of six comparisons, the pairs were chosen after
  the means had been printed, there are 12 questions, and the grades are an AI's. With six
  looks at a 95% interval, one false alarm is not rare.
- **SQLite BM25 and PostgreSQL `ts_rank` were not told apart.** Both found 37 of the 56
  grade-2 documents; they differ on five questions (PostgreSQL one more on q02 and two more
  on q09, one fewer on q05, q07 and q10), and the mean leans to SQLite (0.818 against 0.778).
  So the worry written in DECISIONS entry 15 is neither confirmed nor cleared. The two
  lists are different enough that PostgreSQL's top 10 held 27 documents no other retriever
  had proposed (15 of them graded not relevant).
- **Why the engine's keyword search may trail PatentFlow's (not tested):** PatentFlow scores a
  whole document with its title weighted three times and drops the question's filler words;
  the engine scores single chunks and keeps every word. Nobody ran either change alone.

### Limits

- Provisional AI grades from an uncalibrated judge, on AI-written, unreviewed questions. A
  different judge could reorder every row.
- 12 questions. Every interval is wide: the smallest spans 0.18.
- The grades were given in three sittings (see the table above) by the same model and
  prompt. The model was loaded anew for each; no pair was graded twice to check that the
  sittings agree.
- The 97 appended documents were proposed only by the engine's retrievers. All eight top 10
  lists are fully graded, so the rows are comparable in EvalBench's sense, but a pool built
  from eight lists still misses whatever all eight missed.
- One run of each. Retrieval here has no randomness (exact search, fixed tie-breaks), so a
  repeat on this machine should give the same lists. The SQLite-backed run was made twice
  (before and after the second top-up) and found the same 37 / 43 / 44 / 42 documents; that
  is the only repeat. Another processor can change a cosine in the last decimals.
- `pl_hybrid_rerank` reads 100 chunks per question; on two questions those held fewer than
  10 different documents, so its list was shorter than the others'.
- PostgreSQL was measured for keyword search only. Vector search with pgvector's HNSW index
  is approximate and was NOT measured against SQLite's exact search.
- One chunk setting (1200 / 150). Chunk size and overlap were NOT compared. Still owed.
- The engine's parser saw plain text made from the corpus passages, not the original patent
  XML or a PDF, so nothing here measures ingest.
- No speed figure. Building the SQLite store (chunking and embedding 24,693 chunks on the
  processor, on a machine busy with other work) took 862 seconds, once; saving the same
  chunks in PostgreSQL without vectors took about 10 seconds, once. A search was not timed.

### Reproduce

    bash deploy/dev/pg.sh up        # only for the PostgreSQL row
    .venv/bin/evalbench top-up-pools --adapter evalbench.adapters.prooflayer:ProofLayerAdapter           # adds nothing now
    .venv/bin/evalbench top-up-pools --adapter evalbench.adapters.prooflayer:ProofLayerPostgresAdapter   # adds nothing now
    .venv/bin/evalbench run --out var/evalbench/step11/patentflow.json
    .venv/bin/evalbench run --adapter evalbench.adapters.prooflayer:ProofLayerAdapter --out var/evalbench/step11/prooflayer.json
    .venv/bin/evalbench run --adapter evalbench.adapters.prooflayer:ProofLayerPostgresAdapter --out var/evalbench/step11/prooflayer_pg.json
    .venv/bin/python -I benchmarks/prooflayer/retrieval_table.py var/evalbench/step11/*.json
    .venv/bin/evalbench compare RUN_A@keyword_question RUN_B@pl_hybrid --markdown

Runs in the registry on this machine: `rep-20261126T110707Z-2d9928` (patentflow),
`rep-20261126T110750Z-eed9e5` (prooflayer), `rep-20261126T110753Z-fe125a` (prooflayer-postgres).
The first SQLite-backed run builds the store (about 15 minutes); it needs the embedding model
in the Hugging Face cache and, for the fourth retriever, the reranker
(`benchmarks/prooflayer/fetch_reranker.py`). Without them the missing retrievers are reported
as not built and nothing stands in for them. The PostgreSQL adapter makes its own database,
`prooflayer_evalbench`, in the local container; another server: set
`EVALBENCH_PROOFLAYER_PG_URL`.

## 4. Answers: the engine's plain pipeline against PatentFlow's pipeline (build step 12, 2026-11-26)

**Read this first.** The measure is "required facts matched": how many of the 50 facts the 12
questions ask for appear in a system's reported claims. It is `provisional`. The matcher is a
set of rules nobody has audited, and the questions and their required facts were written by
an AI and frozen without expert review. Nothing here is an expert figure and nothing here is
a headline. The engine lost this comparison on recall, and that is written first.

### What was run

- **A, the baseline: PatentFlow's pipeline**, the recorded run of step 05
  (`rec-20261126T075851Z-4cd51c`, `docs/evalbench/RECORDED-RUN-1.md`). It plans search terms,
  reads up to 10 documents and 15 passages of each, extracts facts document by document with
  many model calls, checks them, and writes a summary.
- **B, the engine's plain pipeline** (`prooflayer.pipeline.answer_question`,
  `docs/prooflayer/GENERATE.md`): hybrid retrieval, the 8 best chunks, ONE model call that
  returns at most 6 claims with quotes, the rule checker, drop what fails. Run
  `rec-20261126T112148Z-befa30`, adapter `evalbench.adapters.prooflayer:ProofLayerAdapter`.
- **C, the same with 24 chunks** shown to the model (30,000 characters at most). Run
  `rec-20261126T112702Z-dfb4b1`, adapter `benchmarks/prooflayer/plain_k24_adapter.py`.
- All three: local Qwen 3.5 9B (Q4_K_M) in LM Studio, temperature 0, 3 repeats of 12
  questions, the same checker rules (version 4), no failed question.

### The table

Middle value of the 3 repeats, with the lowest and highest in brackets.

| Measure | Measured against | A: PatentFlow | B: engine, 8 chunks | C: engine, 24 chunks |
| --- | --- | --- | --- | --- |
| Required facts matched, of 50 (AI-written, unreviewed questions; matcher not audited) | provisional | 15 (15 to 15) = 0.300 | 5 (5 to 5) = 0.100 | 5 (4 to 6) = 0.100 |
| Claims reported | measured | 1,110 (1,104 to 1,113) | 63 (63 to 63) | 56 (53 to 58) |
| Time for all 12 questions | measured | 2,008.7 s | 77.0 s | 89.4 s |
| Prompt tokens | measured | 546,024 | 26,754 | 73,547 |
| Completion tokens | measured | 248,537 | 9,235 | 9,483 |
| API charges | measured | $0 (local) | $0 (local) | $0 (local) |

`evalbench compare` reads B against A as "outside the noise" on every row (recall -0.200),
and C against B as "inside the noise" on recall (-0.000) and on completion tokens. With 3
repeats a side, ranges that do not overlap happen by chance 1 time in 10 when nothing
changed.

### What this shows

- **A loss on recall.** PatentFlow's pipeline matched 15 of the 50 required facts, the
  engine's plain pipeline 5. Reading three times as many chunks did not change that.
- **A large difference in cost.** The plain pipeline used about 1/26 of the time and about
  1/20 of the prompt tokens of PatentFlow's pipeline, and reported 63 claims where
  PatentFlow reported 1,110.
- **Where the loss is NOT: the number of chunks.** Counted without any model
  (`benchmarks/prooflayer/evidence_in_context.py`, by construction, on the questions' own
  evidence quotes): the evidence quote of a required fact was inside one of the chunks
  shown for 12 of 50 facts with 8 chunks, 19 with 16, 23 with 24, 27 with 40, 34 with 80.
  With 24 chunks the model had the evidence for 23 facts in front of it and its claims
  matched 4 to 6.
- **Where the loss probably is (a reading, not a measurement):** one model call that may
  return 6 claims, answering a broad question with general sentences. In the live run of
  step 12 the kept claims were mostly the opening sentences of a patent, not its numbers.
  PatentFlow asks the model about each document on its own and collects everything.

### What it does not show

- That PatentFlow's answers are better for a reader. 1,110 claims for 12 questions is not an
  answer anybody reads; no measure here rewards being short or punishes noise. Nobody judged
  whether the unmatched claims of either system are right, wrong or beside the point.
- That either system is good. 15 of 50 and 5 of 50 are both low, on a measure that is itself
  unproven.
- Anything about the checker. Both systems use the same rules.
- A fair like for like. The two systems read different amounts of text by design. This is
  "a small cheap pipeline against a large expensive one", and the table says what each cost.

### Limits

- The matcher needs a claim to cite the same benchmark PASSAGE as the fact's evidence. The
  engine cites chunks, so the adapter finds the benchmark passage that holds the quote
  (`docs/evalbench/DEBUGGING-NOTES.md` note 25, a bug of this step: before the fix every
  question scored 0 by construction). A quote that runs across two passages can match
  nothing; how often that happened in these runs was not written into the result file.
- Runs B and C ran on uncommitted code (the registry says `git_dirty: true`): the code of
  build step 12, committed right after the runs. Run B was made before the adapter got its
  setting for the number of characters shown; that setting's default is the value run B used.
- `evalbench compare` warns "NOT THE SAME DATASET FILES" for A against B and C. The manifest
  changed when step 11 appended documents to the retrieval pools. The questions, their
  required facts and the corpus did not change.
- Run B gave the same counts in all three repeats (temperature 0, fixed seed). Run C did
  not (6, 4, 5), with the same settings and a longer prompt. Why was not looked into.
- The number of chunks was tried on the same 12 questions it is scored on. A setting picked
  that way would be tuned to the test. None was picked: the engine's default stays 8.
- One model, one quantisation, one machine, one day.

### What follows for step 13

The agent workflow has to beat run B on required facts at a cost that is written down, and
the number to reach is A's 15 of 50. More chunks alone is ruled out by run C. Asking the
model about one document or one sub-question at a time is the untested idea this section
points to.

### Reproduce

    ~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384 --gpu max
    PROOFLAYER_LLM_TIMEOUT_S=300 .venv/bin/evalbench run --dataset datasets/patent-chem-v1 --tier recorded --repeats 3 --quantisation Q4_K_M --adapter evalbench.adapters.prooflayer:ProofLayerAdapter --out var/evalbench/recorded/NAME.recorded.json
    ~/.lmstudio/bin/lms unload --all
    .venv/bin/evalbench compare rec-20261126T075851Z-4cd51c RUN_ID --markdown
