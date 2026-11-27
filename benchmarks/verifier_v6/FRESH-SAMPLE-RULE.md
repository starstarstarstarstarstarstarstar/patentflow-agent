# Verifier version 6: the rule for the fresh audit sample

Written and committed BEFORE any rule of the checker was changed (round 2, step 03).
The sample it draws is scored ONCE, after the change, and the changed rules are not
edited after that scoring (method rule M1 of the round).

## The tuning set

The 16 facts of the first blind audit (`benchmarks/audit/grades.json`) that the checker held
back at commit 195a71f, the state the owner's "8 of 16 were correct" refers to. Their ids are
in `benchmarks/verifier_v6/tuning_set.json`. The rule changes of version 6 were designed on
these 16 facts only.

## The pool

A fact is in the pool when all of these hold:

1. It is stored in a saved run whose result file is one of:
   - `benchmarks/results/Q01.json` to `Q16.json` (landscape, the first 16-question benchmark),
   - `benchmarks/prosecution/results/*.json` (3 applications),
   - `benchmarks/prosecution/unseen/results/*.json` (20 applications),
   - `benchmarks/retrieval_round2/results/Q01.json` to `Q10.json` (round 2 live rerun, the files
     committed at 60b542d; files added later are not in the pool, so the pool does not depend on
     when this script runs).
2. The FROZEN version 5 checker (`benchmarks/evalbench/frozen/rules_v5.py`) does not call it
   `supported` today (held back = `partial`, `unsupported` or `invalid_citation`).
3. Its fact id is not one of the 16 tuning facts.
4. Its document (publication or application number) is not the document of any tuning fact.

## The draw

- Pool sorted by (result file path, fact id).
- `random.Random("patentflow-verifier-v6-fresh").sample(pool, 40)`.
- Size 40 (at least 30 asked; 40 gives a little more room). If the pool had fewer than 40, all
  of it would be taken.
- Written to `benchmarks/verifier_v6/fresh_sample_ids.json` (ids and source files only). The
  drawing script prints counts only, never a statement, so the sample is not read before the
  single scoring.

## The single scoring

After the version 6 rules are committed, each of the 40 facts is read once against its source
passage by the AI running the step (label `AI reading`, not expert). For each: is the
statement correct by the source text (`correct`, `partly`, `wrong`), and what verdict do
versions 5 and 6 give. Reported: of the fresh facts read as correct, how many version 6
releases; of those read as wrong or partly, how many version 6 releases (a wrong release).
