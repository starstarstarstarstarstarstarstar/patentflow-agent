# Gate version 1: the rule that decides whether the fact checker is good enough

Written and committed BEFORE any change to the checker for version 7, BEFORE the test sample was drawn and BEFORE any
label of it exists. Decided with the owner on 2026-11-28. Nothing in this file is changed after the first test label
is saved; a change is a new file `GATE-V2.md` and a new sample.

## 1. What is measured

One question: when the checker releases a fact (verdict `supported`), how often is that fact wrong?

- **Correct** = the owner's label is `supported`.
- **Wrong** = the owner's label is `partial`, `unsupported` or `invalid_citation`. A partly right fact counts as wrong.
- **Wrong-pass rate** = wrong facts among the facts the checker releases.
- **True-fact release rate** = released facts among the correct facts (how much the checker stops over-blocking).

The limit, fixed with the owner: **at most 1 wrong fact in 50 released, a wrong-pass rate of 2% or less.** Inside that
limit, more true facts released is better.

## 2. Who decides what is correct

- Only the owner's labels count (`labeler_kind = expert`, the owner, labelled on the blind page).
- An AI label never counts, even one the owner agreed with. A label whose note says the owner asked an AI is left
  out and counted separately.
- The page shows the statement, the quote and the passage only: no checker verdict, no stratum, no AI label.

## 3. The pool, the split and the sample

The pool is every fact of the 16 runs of benchmark rerun 2 (`benchmarks/retrieval_round2/results_rerun2/Q01.json` to
`Q16.json`, committed at d15d936) whose document is NOT one of these (documents already looked at in earlier work):

- a document of the version 6 tuning set (`benchmarks/verifier_v6/tuning_set.json`);
- a document of the version 6 fresh sample (`benchmarks/verifier_v6/fresh_sample_ids.json`);
- a document of any item of `datasets/patent-chem-v1/support_items.jsonl`;
- a document of any item of `datasets/real-faults-v0/*.jsonl`.

Counted on 2026-11-28 before the draw: 2,414 facts in 143 documents; the version 6 checker releases 2,218 of them and
holds back 196.

**Split by document.** Each pool document goes to `test` when the first hex digit of
sha256("patentflow-gate-v1-split" + document number) is 0 to 7, else to `tuning`. A document is never on both sides.

**Strata.** Inside the test documents, a fact is in stratum A when the version 6 checker (frozen copy) releases it
and in stratum B when it holds it back.

**Draw.** 100 facts from A and 50 from B: each stratum's facts are sorted by
sha256("patentflow-gate-v1-draw" + fact id) and the first 100 (A) or 50 (B) are taken. If B has fewer than 50, all of
B is taken and A is filled to 150. The page shows the 150 in the order of sha256("patentflow-gate-v1-order" + fact id),
so the strata are mixed.

**Lock.** The sample's item ids, the sha256 of its item file and the per-stratum pool sizes go into
`datasets/patent-gate-v1/sampling/gate_lock.json`, committed before the first label. The strata are written to
`sampling/gate_strata.json`, which the labelling page never opens.

## 4. The checker that is scored

Version 7 is tuned on the tuning documents only, with AI labels (never quoted as accuracy). Before the owner's first
label, the sha256 of `src/prooflayer/verify/rules.py` at version 7 is written into the lock file. The gate scores
that exact file (and versions 5 and 6 from their frozen copies beside it). A rules file with any other hash is
refused.

## 5. How the numbers are computed

The sample over-draws held-back facts, so each stratum is weighted by its size in the test pool.

- For stratum s: M_s = test-pool facts of s that the scored checker releases (counted by running it on the whole
  test pool); r_s = wrong share among the labelled sample facts of s that it releases; U_s = the 95% Wilson upper
  bound of r_s.
- **Wrong-pass rate** = sum(M_s · r_s) / sum(M_s). **Upper bound** = sum(M_s · U_s) / sum(M_s). Combining the per-stratum
  upper bounds this way overstates the bound; that is on purpose (cautious).
- **True-fact release rate**: per stratum, released share among the facts labelled correct, with its Wilson interval,
  and the same weighted combination (weights = test-pool size of the stratum times its correct share in the sample).
- Unweighted counts are printed beside every weighted figure.

## 6. The verdict

- **FAIL** when the weighted wrong-pass rate is above 2%.
- **PASS (PROVISIONAL)** when it is 2% or less but the upper bound is 2% or more. With about 150 labels this is the
  expected best result: even zero wrong among 100 released leaves an upper bound near 3.7%.
- **PASS** only when the upper bound is below 2% too (needs more labels than this sample holds).
- The bound is printed beside the verdict, every time.

## 7. Scored once

`evalbench gate` writes every scoring to an append-only ledger (`datasets/patent-gate-v1/gate_ledger.jsonl`). The
first scoring with all 150 labels is THE result. A later scoring is printed as attempt 2, 3, and never replaces it.
Labels are never edited after the first scoring; a corrected label is a new line that names the old one, and the
report counts how many there were.

## 8. What this gate does not measure

- Summary sentences (the new sentence check in ProofLayer): no human labels; measured by constructed controls only.
- Whether the facts answer the question (retrieval, relevance).
- Whether a second expert would agree with the owner: one labeller, so no agreement figure exists.
- Other technical fields: the pool is materials and chemistry patent applications of 2024.
