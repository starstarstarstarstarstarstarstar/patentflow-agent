# The relevance judge: provisional AI grades for the pooled documents

Written 2026-11-26. Everything on this page is a provisional AI figure. Nothing on it is an
expert figure, and nothing on it can become one.

## The one thing to know first

**This judge is not calibrated, and it cannot be.** To calibrate a judge you compare its
answers with an expert's answers on the same items. For relevance there is no expert answer:
`labels/relevance.jsonl` does not exist, and the owner has closed labelling, so none will be
collected. Nobody has checked a single grade below. The support judge could at least be
measured against 72 expert labels (it failed, see `JUDGE.md`). This one cannot even fail.

So the grades are stored as `labeler_kind: ai`, they feed one block of the result that is
marked provisional, and the expert retrieval cells of the report still say "awaiting expert
labels".

## What was built

- `src/evalbench/relevance_judge.py`: grades one document against one question, 0, 1 or 2,
  by section 2 of `GUIDE.md`.
- `benchmarks/evalbench/run_relevance_judge.py`: runs it over every pooled pair with a local
  model, into a work file that survives a stop, then publishes the finished file.
- `datasets/patent-chem-v1/provisional/relevance_judge_labels.jsonl`: 225 grades,
  one per pooled (question, document) pair, pinned in `dataset.json`.
- `evalbench run` writes the block `retrieval_provisional`; `evalbench report` draws it as a
  dashed box titled PROVISIONAL, after the expert sections.

## What the judge is shown, and what it is not

It is shown section 2 of the guide word for word, the question text, and the document.

It is NOT shown:

- **Which retriever found the document, or at what rank.** The run script reads the pool files
  only to learn which documents wait for which question, and drops the rest on that line. The
  judging function takes pairs of ids; no argument carries a retriever's name. A test reads
  every prompt and fails if a word like "retriever", "rank" or "vector" is in one.
- **The question's required facts.** They were written from a few chosen documents. Showing
  them would turn "does this document answer the question?" into "is this one of the documents
  the question was written from?".
- **Any label**, expert or AI.

## The rules, fixed before any pooled pair was judged

The judge and these rules were committed (dc93166) before the run started. Before that commit
the model had answered four requests for this step, none of them about a frozen question: a
speed test with a throwaway prompt on one document, and one trial of the real prompt on one
document, each with two made-up questions. The prompt was not changed after either.

1. **The whole document is read**, in parts of whole passages, 30,000 characters at most.
   Why not only the best-matching passages: picking passages is itself a kind of retrieval, and
   it would favour the retriever that picks the same way.
2. **The document's grade is the highest part grade.** One part that discloses an answer is
   enough for a 2, as the guide says.
3. **A grade 2 needs a quote, and code checks the quote is in the document.** This is the
   guide's own test: "could a required fact of this question be quoted from this document?"
   A 2 with no quote, or with a quote that is not in the text, is recorded as 1 for that part.
4. **A part with no answer is asked again, then cut in two.** A half that still gets no answer
   leaves the pair unjudged. Nothing is guessed.

One thing was changed during the run, and only that: the second try in rule 4 now gets three
times the room for its answer. One document had failed because the answer was cut off at the
token limit, and the same request was cut off the same way (DEBUGGING-NOTES 18). No rule about
what a grade means was touched, and pairs already judged were not judged again.

## The run

- Model: Qwen 3.5 9B (Q4_K_M) in LM Studio on this machine's graphics card, context 16,384,
  temperature 0, fixed seed. $0 in API charges; the electricity and the machine are not $0.
- 225 of 225 pooled pairs judged (142 different documents,
  12 questions). The first pass took 2383 s with 2 workers and left 3 documents unjudged (two answers cut off at the token limit, one request with no answer from the server); a second start of the run judged those in 54 s. The other project's job shared the graphics card for most of the run.
- Grades given: grade 2: 53, grade 1: 114, grade 0: 58.
- Rule 3 at work: 18 pairs hold at least one part where the model said 2 and
  the quote was not found in the document. 6 of those pairs ended below 2
  because of it.

## What can be said without an expert, and what it is worth

**The documents the questions quote.** Each question was written from a few documents, and
each required fact quotes one. By the way the questions were made, those documents should be
grade 2. The judge graded 24 of the 26 such documents that are in a pool as
2 (95% interval 75.9% to 97.9%); 2 as 1 and 0 as 0. Not graded 2: `pcv1-q01/US20210001281A1`, `pcv1-q11/US20210010143A1`. Without a grade (not in the pool, so never judged): `pcv1-q09/US20210009440A1`.

This is one AI agreeing with another: the questions were written by an AI and no expert
reviewed them. It would expose a judge that is plainly broken. It says nothing about the
199 pairs that are not evidence documents, and those decide the recall figures.

## Pooled Recall@10, provisional AI

Measured against: **provisional AI grades, on AI-written, unreviewed questions.** Pooled
recall counts a retriever's top 10 against the grade-2 documents known in the pool. It is not
recall over the whole corpus: a relevant document that no retriever proposed was never judged.

| Retriever | Mean pooled Recall@10 | 95% interval (12 questions) | Questions scored | Grade-2 found / known | Judged share of top 10 |
|---|---|---|---|---|---|
| `keyword_question` | 87.1% | 74.8% to 97.2% | 12 of 12 | 40 / 53 (75.5%, 62.4% to 85.1%) | 100.0% |
| `keyword_planned_terms` | 78.8% | 62.3% to 93.9% | 12 of 12 | 36 / 53 (67.9%, 54.5% to 78.9%) | 100.0% |
| `vector_search` | 85.2% | 73.1% to 95.8% | 12 of 12 | 40 / 53 (75.5%, 62.4% to 85.1%) | 100.0% |

Questions with no grade-2 document in their pool, which therefore have no recall and are left out of the mean: none.

**How to read the table.** The three intervals overlap almost entirely. Nothing here shows
that one retriever is better than another. The one visible difference is that
`keyword_planned_terms` found 36 of the 53 grade-2 documents and the other two found 40 each,
and that gap is inside the intervals as well.

Pool completeness: 12 of 12 pools were built from all three retrievers.
Every top-10 document of every retriever is judged (judged share 100%), so the three can be
set side by side. The intervals come from 12 questions and are wide: read the ranges, not the
middle values.

## Limits

1. **Not calibrated, and cannot be.** Said above; it is the limit that outranks the others.
2. **The questions are AI-written and unreviewed.** A retriever is being scored on questions
   and grades that no expert has seen.
3. **The highest part grade pushes grades up.** A long document has many parts, and one wrong
   2 in any part makes the document a 2. Rule 3 catches a 2 with an invented quote; it does
   not catch a real quote that does not answer the question.
4. **Parts are read alone.** A part does not see the part before it, so an answer that sits
   in the document's account of earlier work can be taken for the document's own (the owner
   ruling makes that a 1) when the heading is in another part.
5. **Grades 0 and 1 are not reliable apart.** Seen in the notes, not counted: the judge gave
   a 1 to a part it described as not mentioning the subject of the question (for example
   `pcv1-q01` / `US20210001263A1`). Pooled recall only uses "2 or not", so this does not move
   the recall figures, but do not use the 0-versus-1 split for anything.
6. **Same model family as the system.** The judge is the model that wrote the planned search
   terms used by one of the three retrievers (`keyword_planned_terms`).
7. **One run.** Temperature 0 and a fixed seed, not repeated.
8. **Pooled recall, three retrievers, all PatentFlow's.** Their recall is measured against a
   pool they built themselves.

## How to reproduce

```
~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384 --gpu max
.venv/bin/python benchmarks/evalbench/run_relevance_judge.py judge --workers 2
.venv/bin/python benchmarks/evalbench/run_relevance_judge.py publish   # refuses to overwrite
.venv/bin/python benchmarks/evalbench/build_corpus.py manifest
.venv/bin/evalbench run --dataset datasets/patent-chem-v1 --adapter patentflow --out results.json
```

The published file is append-only and pinned. A second run would have to go into a new file
and a new dataset version.

## Update, build step 11 (2026-11-26): 97 more pairs, in two more sittings

The pools were topped up with the documents the ProofLayer retrievers found that nobody had
graded (`evalbench top-up-pools`): 70 pairs from its four SQLite-backed retrievers, then 27
from its keyword search on PostgreSQL. The same judge (same model, same prompt version 1)
graded them: of the 70, 22 not relevant, 46 on topic only, 2 disclose what was asked; of the
27, 15, 11 and 1. One document failed on the first pass (HTTP 400 from the model server while
two requests were in flight) and was graded on a second start. The label file now holds 322
grades (95 / 171 / 56); the first 225 lines are unchanged and the 97 were appended.

Everything above this heading describes the first sitting and its 225 pairs. The figures for
the three PatentFlow retrievers on all 322 grades are 0.858, 0.775 and 0.833 (they were 0.871,
0.788 and 0.852 on 225: three more grade-2 documents are known now, so the same hits are a
smaller share). All of it is still provisional AI, still uncalibrated. The sittings were not
checked against each other. Table and limits: `docs/prooflayer/EVAL.md` section 3.
