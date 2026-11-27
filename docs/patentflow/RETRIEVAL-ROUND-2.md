# Retrieval round 2: the 16-question benchmark on 11 weeks of applications

Status: the model-free half is done (section 3). The live rerun (section 4) was still running when this
page was first written; its section is filled in only from its own result files.

## 1. What changed

| | BEFORE (2026-11-18 to 20) | AFTER (round 2) |
|---|---|---|
| Corpus | 1 weekly file, `ipa241226`, 8,116 applications | 11 weekly files, `ipa241121` to `ipa250130`, 89,880 applications |
| Index | `var/bulk_index.sqlite3`, full layout | `var/bulk_index_r2.sqlite3`, compact layout (same results on the one shared week: `benchmarks/retrieval_round2/layout_check.json`) |
| Model and settings | qwen/qwen3.5-9b, 16k context, temperature 0, 10 documents, 15 passages, 6000 tokens | the same |
| Code path | PatentFlow's own retrieval and model client (the ProofLayer engine did not exist yet) | the engine switched off on purpose (`PATENTFLOW_ENGINE_RETRIEVAL=off`, `PATENTFLOW_ENGINE_LLM=off`) |

Other code has changed between the two runs, so "same settings" does not mean "same program".

## 2. How on-topic is decided, before and after

The BEFORE figure (128 of 160) was **counted by script**, not read by a person or a model: a retrieved
document counts when one of its CPC codes starts with a prefix listed for that question in
`benchmarks/queries.json` (`benchmarks/run_benchmark.py`, `measure`). That rule is repeatable, so the
AFTER figures use the same rule on the same prefixes; nothing had to be re-derived. It is a class proxy:
a relevant document classed elsewhere counts as off-topic, and an irrelevant one in the class counts as
on-topic.

## 3. Model-free control: the BEFORE plans replayed on both indexes

In a live rerun the model writes a new search plan, so a change mixes two causes: a bigger corpus and a
different plan. `benchmarks/retrieval_round2/replay_plans.py` holds the plan fixed (the one stored with each
BEFORE run), passes it through the pipeline's own `stage_retrieve` (engine off), and counts with the rule
above. No model is called. Output: `benchmarks/retrieval_round2/replay.json`.

Check of the replay itself: on the old index it gives back the BEFORE run's ten documents, in the same
order, for 16 of 16 questions, and 128 of 160 on-topic. So the difference in the last column is the corpus
alone.

| ID | Area | on-topic BEFORE (live run) | old plan, old index | old plan, new index |
|---|---|---|---|---|
| Q01 | Semiconductor fab | 9/10 | 9/10 | 9/10 |
| Q02 | Semiconductor fab | 10/10 | 10/10 | 10/10 |
| Q03 | Oxide semiconductors | 9/10 | 9/10 | 10/10 |
| Q04 | Li-ion cathodes | 10/10 | 10/10 | 10/10 |
| Q05 | Solid electrolytes | 10/10 | 10/10 | 10/10 |
| Q06 | Battery anodes | 10/10 | 10/10 | 10/10 |
| Q07 | Lithography | 8/10 | 8/10 | 9/10 |
| Q08 | CMP | 3/10 | 3/10 | 10/10 |
| Q09 | Metallurgy | 7/10 | 7/10 | 9/10 |
| Q10 | Additive manufacturing | 8/10 | 8/10 | 9/10 |
| Q11 | Ceramics | 4/10 | 4/10 | 9/10 |
| Q12 | Polymers | 5/10 | 5/10 | 9/10 |
| Q13 | Photovoltaics | 9/10 | 9/10 | 10/10 |
| Q14 | OLED | 10/10 | 10/10 | 10/10 |
| Q15 | Electrocatalysis | 8/10 | 8/10 | 10/10 |
| Q16 | Nanomaterials | 8/10 | 8/10 | 7/10 |
| **Total** | | **128/160** | **128/160** | **151/160** |

- CMP (Q08): 3 to 10 of 10. Ceramics (Q11): 4 to 9 of 10.
- Worse: Q16 (nanomaterials), 8 to 7. No other question lost a document.
- The new top ten is almost all new: of the 160 documents, 17 were also in the BEFORE top ten.
- Counted by script (CPC prefix). Not a reading of the documents.

## 4. Live rerun (model writes its own plan)

Runner: `benchmarks/retrieval_round2/rerun_benchmark.py` (the BEFORE runner's own `run_query` and `measure`,
output to `benchmarks/retrieval_round2/results/`). Comparison table: `benchmarks/retrieval_round2/compare.py`.

PENDING: filled in from the result files once all 16 questions have run.

## 5. Quote-verification rate: two different measures

"Quote-verification rate" has been used for two things. Both are given, both sides.

- **Quote found** (`run_benchmark.norm`): the quote occurs in the passage it cites, after lower-casing and
  folding whitespace and dashes. This is the published 2,360 of 2,576 (91.6%). It is not the checker.
- **Checker accepts** (`supported`): the support checker's verdict. The BEFORE file stores version 3
  verdicts (2,232 of 2,576, 86.6%). The same stored facts checked again now with version 5 give
  2,280 of 2,576 (88.5%): versions 4 and 5 accept 48 more on these runs, net (Q07 +3, Q09 +31, Q10 +1,
  Q11 +5, Q13 +1, Q14 +7) with no model call. So a fair before-and-after compares version 5 with version 5.

## 6. What is still weak

- On-topic is a CPC proxy, counted by script. More documents in the right class is not the same as more
  documents that answer the question.
- One run per question per side, temperature 0. No repeat runs, so no spread.
- 17 of 160 documents are shared between the BEFORE and the replayed AFTER top ten: the facts extracted
  after are mostly from different documents, so the quote rates compare two different samples.
