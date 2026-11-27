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
output to `benchmarks/retrieval_round2/results/`). Comparison table: `benchmarks/retrieval_round2/compare.py`
(writes `compare.json`). All 16 questions finished (log `RERUN_DONE`); the table was rebuilt 2026-11-27 in step 07.
Version 5 is read from its frozen copy (`benchmarks/evalbench/frozen/rules_v5.py`), because the engine has run
version 6 since step 03; the version 6 columns are the current checker on the same stored facts.

| ID | Area | on-topic before | after (live) | after (old plan, replay) | quote found before | after | checker v3 before | v5 before | v5 after | v6 before | v6 after |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Q01 | Semiconductor fab | 9/10 | 9/10 | 9/10 | 51/54 | 78/86 | 49/54 | 49/54 | 77/86 | 50/54 | 77/86 |
| Q02 | Semiconductor fab | 10/10 | 10/10 | 10/10 | 167/176 | 201/207 | 152/176 | 152/176 | 190/207 | 157/176 | 192/207 |
| Q03 | Oxide semiconductors | 9/10 | 10/10 | 10/10 | 119/128 | 74/80 | 118/128 | 118/128 | 74/80 | 118/128 | 74/80 |
| Q04 | Li-ion cathodes | 10/10 | 10/10 | 10/10 | 152/171 | 179/216 | 149/171 | 149/171 | 177/216 | 149/171 | 177/216 |
| Q05 | Solid electrolytes | 10/10 | 10/10 | 10/10 | 101/111 | 134/152 | 99/111 | 99/111 | 107/152 | 99/111 | 108/152 |
| Q06 | Battery anodes | 10/10 | 10/10 | 10/10 | 108/123 | 147/148 | 108/123 | 108/123 | 142/148 | 108/123 | 142/148 |
| Q07 | Lithography | 8/10 | 9/10 | 9/10 | 124/137 | 154/162 | 116/137 | 119/137 | 145/162 | 121/137 | 145/162 |
| Q08 | CMP | 3/10 | 10/10 | 10/10 | 105/139 | 129/135 | 104/139 | 104/139 | 129/135 | 104/139 | 130/135 |
| Q09 | Metallurgy | 7/10 | 9/10 | 9/10 | 233/252 | 166/167 | 173/252 | 204/252 | 166/167 | 204/252 | 166/167 |
| Q10 | Additive manufacturing | 8/10 | 9/10 | 9/10 | 142/163 | 219/222 | 141/163 | 142/163 | 204/222 | 142/163 | 204/222 |
| Q11 | Ceramics | 4/10 | 9/10 | 9/10 | 123/142 | 157/165 | 108/142 | 113/142 | 154/165 | 113/142 | 154/165 |
| Q12 | Polymers | 5/10 | 9/10 | 9/10 | 162/170 | 197/218 | 161/170 | 161/170 | 193/218 | 163/170 | 193/218 |
| Q13 | Photovoltaics | 9/10 | 10/10 | 10/10 | 266/279 | 263/274 | 259/279 | 260/279 | 260/274 | 261/279 | 260/274 |
| Q14 | OLED | 10/10 | 10/10 | 10/10 | 242/261 | 195/208 | 234/261 | 241/261 | 194/208 | 241/261 | 194/208 |
| Q15 | Electrocatalysis | 8/10 | 10/10 | 10/10 | 114/114 | 131/135 | 113/114 | 113/114 | 127/135 | 114/114 | 127/135 |
| Q16 | Nanomaterials | 8/10 | 7/10 | 7/10 | 151/156 | 185/212 | 148/156 | 148/156 | 176/212 | 148/156 | 176/212 |

All 16 questions, each compared with the same question BEFORE:
- On-topic (counted by script, CPC prefix, same rule both sides): 128/160 before, **151/160** after the live
  rerun. The model-free replay of the old plans also gives 151/160, question by question the same.
- CMP (Q08): 3 to 10 of 10. Ceramics (Q11): 4 to 9 of 10. Polymers (Q12): 5 to 9.
- Worse on-topic: Q16 nanomaterials, 8 to 7. No other question lost an on-topic document.
- Quote found (`run_benchmark.norm`, not the checker): 2,360 of 2,576 (91.6%) before, 2,609 of 2,787 (93.6%) after.
- Checker version 5, both sides: 2,280 of 2,576 (88.5%) before, 2,515 of 2,787 (90.2%) after.
  Checker version 6, both sides: 2,292 of 2,576 (89.0%) before, 2,519 of 2,787 (90.4%) after.
- Worse on the version 5 rate, 6 of 16 questions: Q05 solid electrolytes 89.2% to 70.4% (43 of 152 unsupported),
  Q16 nanomaterials 94.9% to 83.0% (35 unsupported), Q04 cathodes 87.1% to 81.9% (38), Q12 polymers 94.7% to
  88.5% (25), Q15 electrocatalysis 99.1% to 94.1%, Q01 90.7% to 89.5%. Why they fell was not studied.
- Time: 7,894 s for the 16 live runs against 4,485 s before (1.8 times). Studied on 2026-11-27:
  - Stage totals, before and after: extract 3,678.8 s and 6,660.2 s; synthesize 613.1 s and 1,086.5 s; plan 71.4 s
    and 117.4 s; retrieve 114.9 s and 21.4 s. The new 11.93 GB index is not the cause.
  - The model made 5.8% more completion tokens (552,506 against 521,966), and made them more slowly: 71.3 against
    121.6 tokens a second (completion tokens over extract plus synthesize time). The server log for the rerun shows
    313 calls one after another, none overlapping, and 70 to 76 tokens a second on the long ones.
  - A live run of Q01 took 243 s (rerun 236 s, before 115 s). Its first calls ran at 108 to 132 tokens a second and
    its later ones at 58 to 67, while a game shared the graphics card. The same fixed request, repeated, ran at 69 to
    79 with and without the JSON grammar, with the game taking 24% to 47% of shader time. So the grammar is not the
    difference, and sharing the card is enough to cause a slowdown of this size. Which program, if any, shared the
    card during the rerun was not recorded, so the cause of that particular run is not proven.
  - Even on a free card the run is longer than 60 minutes: 552,506 tokens at 130 a second is about 71 minutes.
  - Change: `rerun_benchmark.py` now times a fixed request first, does not start below 100 tokens a second, and
    records each question's speed and the other programs' share of the card (`gpu_guard.py`). This makes a slow
    run visible; it does not make generation faster, and what is sent to the model is unchanged. No full rerun has
    been made with it yet.
- Each question ran once, temperature 0. The model writes a new plan, so the live after differs from the
  replay by plan as well as by corpus.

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
