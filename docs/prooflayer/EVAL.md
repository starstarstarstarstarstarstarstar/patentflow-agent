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
