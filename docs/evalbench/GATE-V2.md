# Gate version 2: the rule that decides whether checker version 8 is good enough

Written and committed on 2026-11-28, BEFORE checker version 8 exists in code, BEFORE the new benchmark runs that make
its pool, and BEFORE any label of its sample. Nothing in this file is changed after the first test label is saved; a
change is a new file `GATE-V3.md` and a new sample.

Gate 1 (`GATE-V1.md`, result `GATE-V1-RESULT.md`) failed checker version 7 at a 6.0% wrong-pass rate. Its 150 items
are now development data. Only 15 unseen test documents with 132 facts were left in its pool, too few for a sample,
so this gate draws from runs that do not exist yet.

## 1. What is measured, the limit, who decides

Unchanged from GATE-V1 sections 1 and 2:

- **Correct** = the owner's label is `supported`. **Wrong** = `partial`, `unsupported` or `invalid_citation`.
- **Wrong-pass rate** = wrong facts among the facts the checker releases (verdict `supported`).
- **True-fact release rate** = released facts among the correct facts.
- **Limit: wrong-pass rate 2% or less.**
- Only the owner's labels count, on the blind page (statement, quote, passage; no verdict, no stratum, no AI label).
  An AI label never counts. A label whose item is in `labels/ai_led.json` is left out and counted separately.

## 2. The checker that is scored

**Checker version 8 = checker version 7 + one rule (rule A, "added words").** Rule A: after the quote is found in the
passage, take the statement and the quote, each normalised as the checker normalises text, and each with its final
`.`, `;`, `,` or `:` and surrounding spaces removed. If the statement ends with the whole quote and has more words in
front of it, the best verdict is `partial`. Words in front that are only an article (`the`, `a`, `an`) do not count.

Why: all 6 wrong releases of gate 1 have this shape (the statement adds a subject the quote does not contain), and
none of the 106 correct releases does. That was found on those items, so it is a hypothesis this gate tests, not a
result.

- Version 7 is frozen first, as `benchmarks/evalbench/frozen/rules_v7.py` (a byte copy, checked by sha256).
- Version 8 changes nothing else in `src/prooflayer/verify/rules.py` and sets `VERIFIER_VERSION = 8`.
- The sha256 of version 8's `rules.py` is written into the lock **before the sample is drawn**. The gate scores that
  exact file and refuses any other.
- Version 7 is scored beside it from its frozen copy, as the comparison.

## 3. The pool: new runs on new weeks

- **Questions:** the same 16 of `benchmarks/queries.json`.
- **Index:** a new index file, `var/bulk_index_r3.sqlite3`, holding only the 11 weekly APPXML files published directly
  after the last week of the round 2 index (`ipa250130`): `ipa250206`, `ipa250213`, `ipa250220`, `ipa250227`,
  `ipa250306`, `ipa250313`, `ipa250320`, `ipa250327`, `ipa250403`, `ipa250410`, `ipa250417`. All 11 were listed by the
  Open Data Portal on 2026-11-28. Every application in each file is indexed. A week that fails to download or parse
  is reported and **not** replaced.
- **Runner:** `benchmarks/retrieval_round2/rerun_benchmark.py` settings (qwen/qwen3.5-9b, 16k context, one request at a
  time, engine off, no reply cache, no early stop), with only the index path changed. One run of each question.
  The first complete run of a question is the one used; a question is run again only if it crashed, and that is
  recorded.
- **Pool** = every fact of those 16 runs whose document is not in any earlier set: the gate 1 lock's
  `test_documents` and `tuning_documents`, and every document GATE-V1 section 3 excluded. (New weeks are new
  publications, so this should remove nothing; it is checked, and the count is printed.) A fact whose content id
  appears twice is kept once (the first, in question order).
- **No split.** No tuning is done on the new runs, so every pool document is a test document. Version 8 is fixed
  before the runs exist.

## 4. Strata and the sample

Each pool fact is put in one stratum by the two scored checkers:

| Stratum | Version 7 | Version 8 | What it measures |
| --- | --- | --- | --- |
| R | releases | releases | the wrong-pass rate of version 8 |
| X | releases | holds back (rule A) | whether rule A catches wrong facts or blocks true ones |
| H | holds back | holds back | true facts both block |

(Rule A only lowers verdicts, so no fact is released by version 8 and held back by version 7. The draw checks this
and stops if one is.)

**Draw:** 110 from R, 20 from X, 20 from H, 150 in all. Each stratum is sorted by
sha256("patentflow-gate-v2-draw" + item id) and the first ones are taken. If X or H has fewer facts than its share,
all of it is taken and R is filled to 150. The page shows the 150 in the order of
sha256("patentflow-gate-v2-order" + item id), so the strata are mixed.

**Lock:** `datasets/patent-gate-v2/sampling/gate_lock.json` holds the item ids, the sha256 of the item file, the
per-stratum pool sizes, the pool's documents, the version 8 rules hash and the commit of this file. It is committed
before the first label. The strata go in `sampling/gate_strata.json`, which the labelling page never opens.

## 5. How the numbers are computed

The same formulas as GATE-V1 section 5, over strata R, X and H:

- For each checker and stratum s: M_s = pool facts of s the checker releases; r_s = wrong share among labelled sample
  facts of s it releases; U_s = 95% Wilson upper bound of r_s.
- **Wrong-pass rate** = sum(M_s · r_s) / sum(M_s). **Upper bound** = sum(M_s · U_s) / sum(M_s).
  For version 8 only R counts (it releases nothing in X or H). For version 7, R and X count.
- **True-fact release rate**: per stratum, released share among the facts labelled correct, weighted by
  (pool size of s) × (correct share in the sample of s), with Wilson intervals combined the same way.
- Also printed, unweighted: in X, how many facts are wrong and how many correct (what rule A stopped).
- Unweighted counts are printed beside every weighted figure.

## 6. The verdict on version 8

Unchanged from GATE-V1 section 6:

- **FAIL** when the weighted wrong-pass rate is above 2%.
- **PASS (PROVISIONAL)** when it is 2% or less and the upper bound is 2% or more. With 110 released sample facts and
  none wrong the upper bound is about 3.4%, so this is the best result this sample can give.
- **PASS** only when the upper bound is below 2% too.
- The bound is printed beside the verdict, every time.

## 7. Scored once

As GATE-V1 section 7: every scoring is appended to `datasets/patent-gate-v2/gate_ledger.jsonl`; the first scoring with
all 150 labels is THE result; later ones are attempts 2, 3 and never replace it. Labels are not edited after it; a
correction is a new record naming the old one.

## 8. What this gate does not measure

- Whether rule A is right on facts whose statement adds words in other places (inside or after the quote).
- Summary sentences, retrieval, relevance.
- A second labeller's agreement: one labeller.
- Other fields: the pool is the same 16 materials and chemistry questions over applications published
  February to April 2025.
