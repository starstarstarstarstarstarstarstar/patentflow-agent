# Recorded run 1: the pipeline with the real model

## What this is

One recorded run of the whole pipeline on the 12 frozen questions of `patent-chem-v1` version 0.1.0, repeated 3 times with `qwen/qwen3.5-9b` (Q4_K_M, temperature 0.0). Result file: `run-1.recorded.json` (kept under `var/`, which git ignores; this document is the committed account of it).

A recorded run cannot be repeated bit for bit: it depends on the model, its quantisation, the machine and the day. The manifest at the end says which run this was.

## Read this before quoting a number

- AI-written, unreviewed questions: 12 of 12 questions were written by an AI and frozen without item-by-item expert review. Required-fact recall on them is not an expert figure.
- Required-fact recall comes from a rule-based matcher that the expert has not audited yet. It is not a lower bound and not an upper bound until that audit is done.
- Required-fact recall here is therefore `provisional`: a rule-based matcher on AI-written questions. It is not an expert figure and not a headline.
- Recall counts a required fact as found when a claim in the final report matches it. It does not say the claim is true or that its citation supports it.
- API charges and computing cost are two different things. A local model has API charges of $0; its computing cost (electricity, hardware wear) was not measured, which is not $0.
- One model, one machine, one day. The repeats show how much the same setup varies; they say nothing about another model or other settings.
- Other build steps ran tests on the same machine during the run, so the latency figures are not those of an idle machine.

## Results, each repeat kept apart

| Measure | Repeat 1 | Repeat 2 | Repeat 3 | Mean | Range |
| --- | --- | --- | --- | --- | --- |
| Required-fact recall (provisional) | 0.300 | 0.300 | 0.300 | 0.300 | 0.300 to 0.300 |
| Claims in the final reports | 1,104 | 1,113 | 1,113 | 1,110 | 1,104 to 1,113 |
| Latency, all questions (s) | 1,974.1 | 2,036.4 | 2,015.6 | 2,008.7 | 1,974.1 to 2,036.4 |
| Latency, stage plan (s) | 58.3 | 59.3 | 59.2 | 58.9 | 58.3 to 59.3 |
| Latency, stage retrieve (s) | 3.6 | 3.7 | 3.5 | 3.6 | 3.5 to 3.7 |
| Latency, stage extract (s) | 1,535.2 | 1,555.8 | 1,553.7 | 1,548.2 | 1,535.2 to 1,555.8 |
| Latency, stage verify (s) | 0.1 | 0.2 | 0.2 | 0.2 | 0.1 to 0.2 |
| Latency, stage synthesize (s) | 376.9 | 417.4 | 398.9 | 397.7 | 376.9 to 417.4 |
| Prompt tokens | 543,884 | 547,163 | 547,026 | 546,024 | 543,884 to 547,163 |
| Completion tokens | 244,413 | 251,808 | 249,391 | 248,537 | 244,413 to 251,808 |

`none` in a repeat means a question failed in it, so that repeat has no total. The stage times need not add up to the latency: time between stages (saving, waiting before a retry) belongs to no stage. Tokens per stage were not measured.

Counts behind the recall: repeat 1: 15 of 50 matchable facts (50 required); repeat 2: 15 of 50 matchable facts (50 required); repeat 3: 15 of 50 matchable facts (50 required).

## Cost

- **$0 in API charges.** Local model: no api is called, so nothing is charged.
- Computing cost (electricity, hardware wear): not measured. That is not $0, and this document does not claim a total cost.

## Each question

| Question | Repeat 1: facts matched · time | Repeat 2: facts matched · time | Repeat 3: facts matched · time |
| --- | --- | --- | --- |
| pcv1-q01 | 4/4 · 190.4 s | 4/4 · 213.1 s | 4/4 · 213.8 s |
| pcv1-q02 | 3/4 · 213.2 s | 3/4 · 229.2 s | 3/4 · 222.5 s |
| pcv1-q03 | 1/4 · 114.2 s | 1/4 · 118.4 s | 1/4 · 115.8 s |
| pcv1-q04 | 0/4 · 84.5 s | 0/4 · 85.7 s | 0/4 · 83.8 s |
| pcv1-q05 | 1/4 · 222.0 s | 1/4 · 226.0 s | 1/4 · 216.7 s |
| pcv1-q06 | 0/5 · 164.4 s | 0/5 · 164.3 s | 0/5 · 163.2 s |
| pcv1-q07 | 1/5 · 42.3 s | 1/5 · 43.2 s | 1/5 · 41.8 s |
| pcv1-q08 | 0/3 · 104.5 s | 0/3 · 109.1 s | 0/3 · 108.4 s |
| pcv1-q09 | 0/4 · 215.5 s | 0/4 · 216.5 s | 0/4 · 211.1 s |
| pcv1-q10 | 2/4 · 188.3 s | 2/4 · 186.5 s | 2/4 · 193.4 s |
| pcv1-q11 | 0/4 · 122.6 s | 0/4 · 122.1 s | 0/4 · 124.2 s |
| pcv1-q12 | 3/5 · 312.3 s | 3/5 · 322.2 s | 3/5 · 321.1 s |

Failures and errors:

- none

## The STALE rule

These numbers describe one dataset version. When the dataset name, its version, the corpus or the frozen questions change, `evalbench validate` and the HTML report print STALE beside this run, and its numbers must not be compared with a newer run.

Checked when this document was written: current, not stale.

## Manifest (repeat 1; the others differ only in their times)

| Field | Value |
| --- | --- |
| `repeat` | `1` |
| `of` | `3` |
| `git_commit` | `af27b4d42cf6398b3b546d3a1e84ae71d31ffb31` |
| `git_dirty` | `False` |
| `evalbench_version` | `0.1.0` |
| `dataset.name` | `patent-chem-v1` |
| `dataset.version` | `0.1.0` |
| `dataset.guide_version` | `1.0` |
| `dataset.manifest_sha256` | `bb404b77c895c64998c669e5f328553adf674b1c53568872b0b53304757aea7b` |
| `dataset.corpus_sha256` | `1c96faf6de655a9d8e8eb64fdb7f980f898e1f14156af8afdd23a8f34a08fa16` |
| `dataset.questions_sha256` | `76ee7d4d1dd4adbc74b9f1cad713611f0927ad444ec0a48cfa6051515f5d2391` |
| `adapter.name` | `patentflow` |
| `adapter.support_judge` | `patentflow.pipeline.verification.check_fact (rules, no model)` |
| `adapter.verifier_version` | `4` |
| `adapter.keyword_index` | `SQLite FTS5, BM25, porter stemming, built in memory at run time` |
| `settings.max_documents` | `10` |
| `settings.passages_per_document` | `15` |
| `settings.llm_max_tokens` | `6000` |
| `settings.llm_context_length` | `16384` |
| `settings.llm_timeout_s` | `600.0` |
| `settings.llm_structured_output` | `True` |
| `settings.llm_json_retries` | `2` |
| `settings.stage_max_retries` | `2` |
| `settings.max_llm_calls` | `200` |
| `settings.max_steps` | `40` |
| `model.name` | `qwen/qwen3.5-9b` |
| `model.quantisation` | `Q4_K_M` |
| `model.temperature` | `0.0` |
| `model.backend` | `openai_compatible` |
| `model.runs_locally` | `True` |
| `verifier_version` | `4` |
| `prompt_hash` | `1b0148f6a997c441111464dc076720fb8e70e78f8105714ae0adb78f9b686bf5` |
| `hardware.system` | `Linux 6.19.14-108.fc42.x86_64` |
| `hardware.machine` | `x86_64` |
| `hardware.cpu` | `AMD Ryzen 9 7950X 16-Core Processor` |
| `hardware.ram_gb` | `187.8` |
| `hardware.gpu` | `NVIDIA GeForce RTX 4090, 24564 MiB` |
| `hardware.python` | `3.13.13` |
| `started_at` | `2026-11-26T07:58:51+00:00` |
| `finished_at` | `2026-11-26T08:31:47+00:00` |
| `is_result` | `True` |

Times (UTC): repeat 1: 2026-11-26T07:58:51+00:00 to 2026-11-26T08:31:47+00:00; repeat 2: 2026-11-26T08:31:47+00:00 to 2026-11-26T09:05:44+00:00; repeat 3: 2026-11-26T09:05:44+00:00 to 2026-11-26T09:39:21+00:00.
