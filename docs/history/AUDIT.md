# PatentFlow: audit of the code as it is

Date: 2026-11-25. Branch `evalbench-mvp`.

Every statement below was checked against the code or by running a command on that day; the
file it rests on is named. Where something could not be checked, it says so. Counts of lines
are `wc -l` of the file, comments included.

This audit covers PatentFlow (`src/patentflow/`, `ui/streamlit_app.py`, `benchmarks/`).
EvalBench, the evaluation package beside it, has its own description in
[evalbench/README.md](../evalbench/README.md).

## 1. Architecture

PatentFlow is one Python package, 8,083 lines in `src/patentflow/`, with a command line, a web
API and a browser page on top of the same service object.

```
question -> plan -> retrieve -> extract -> verify -> synthesize -> human review -> report
```

| Layer | Files | What it does |
|---|---|---|
| Contracts | `schemas.py` (343 lines) | Pydantic models for requests, documents, facts, verdicts, runs. Run status moves through created, planning, retrieving, extracting, verifying, synthesizing, awaiting_review, approved, failed. |
| Settings | `config.py` (75) | One settings class read from `PATENTFLOW_*` environment variables. |
| Data providers | `providers/` | `uspto_bulk.py` and `st96.py` parse weekly full-text XML; `pgpub_download.py` fetches the weekly files; `uspto_odp.py` searches metadata; `offline.py` serves a 10-document fixture; `http.py` is the shared client with retries and rate limiting. |
| Retrieval | `retrieval/index.py` (184) | A SQLite FTS5 index: one table for documents, one for passages. |
| Model layer | `llm/` | `base.py` (JSON extraction, retry with the error fed back), `openai_compat.py` (any OpenAI-compatible server, used with LM Studio), `mock.py` (a deterministic stand-in, 335 lines), `prompts.py`. |
| Pipeline | `pipeline/orchestrator.py` (450), `verification.py` (495), `synthesis.py` (222), `review.py` (100) | A staged run with budgets; the rule-based verifier; summary writing; human review. |
| Prosecution mode | `prosecution/fetch.py`, `parse.py`, `run.py` | Reads one application's public file wrapper and feeds it to the same extract and verify stages. |
| Art search | `artsearch/` (9 modules, 1,740 lines) | A separate local full-text index with optional vector search, citation trails and an OpenAlex helper. Not used by the pipeline: nothing in `pipeline/`, `retrieval/` or `service.py` imports it. |
| Storage | `storage/db.py` (111) | SQLite. Two tables: `runs` and `stage_events`. |
| Output | `reports/render.py` (586) | Markdown, HTML, CSV, JSON. |
| Entry points | `cli.py` (625), `api/main.py` (183), `ui/streamlit_app.py` (374), `service.py` (102) | 21 CLI subcommands; 12 HTTP routes; one Streamlit page that talks to the API. |

Design rule that holds throughout: the model proposes, code decides. The model never writes a
publication number or a title; a fact reaches a report only through `check_fact`
(`pipeline/verification.py`).

## 2. Languages and frameworks

- **Python only**, 3.11 or later (`pyproject.toml`). No JavaScript, no compiled extension.
- **Declared dependencies:** fastapi, uvicorn, pydantic 2, pydantic-settings, httpx, pandas,
  plotly, streamlit. pandas and plotly are imported in one file only, `ui/streamlit_app.py`.
- **Optional group `artsearch`:** faiss-cpu, onnxruntime, tokenizers, numpy.
- **Used but not declared:** `artsearch/embed_bulk.py` imports `torch` and `transformers`
  (lines 50-51). Neither is in `pyproject.toml`, so `art-vectors` fails on a fresh install.
- **Storage and search:** SQLite from the standard library, FTS5 with the tokenizer
  `porter unicode61 remove_diacritics 2` (`retrieval/index.py` lines 51 and 55).
- **Tooling:** pytest, ruff (lint and format), respx for HTTP stubs. GitHub Actions on Python
  3.11, 3.12 and 3.13 (`.github/workflows/tests.yml`).
- **Absent:** no type checker, no coverage measurement, no pre-commit configuration (searched
  `pyproject.toml` and `.github/` for mypy, pyright, coverage; no `.pre-commit-config.yaml`).

## 3. AI and retrieval capabilities

**Model use.** Three stages call a model: plan, extract, synthesize. A fourth use is optional:
a model judge that may move a fact from `supported` to `partial` and nothing else
(`apply_judge` in `pipeline/verification.py`; setting `use_model_judge`).

- Default backend is the mock (`config.py` line 42). The real backend is any OpenAI-compatible
  server; the default model name is a 9-billion-parameter Qwen served by LM Studio on the
  local machine. Nothing in the code calls a cloud model.
- Structured output: the request carries a JSON schema (`openai_compat.py` line 89) after
  `grammar_safe_schema` strips the keywords that make the server drop the grammar.
- Guard rails in the settings: temperature 0.0, 2 JSON retries, at most 200 model calls and 40
  steps per run, 2 retries per stage (`config.py` lines 46-63).
- A batch the model cannot answer is split and retried (`_extract_batch`,
  `pipeline/orchestrator.py` line 334).

**Retrieval.** Keyword search only. `CorpusIndex.search` ranks documents with BM25 over an
FTS5 table with column weights 0, 3, 1 (`retrieval/index.py` line 102); `rank_passages` then
picks passages inside each document. The landscape pipeline has no vector search and no
re-ranker. Vector search exists only in the separate art-search tool (`artsearch/vectors.py`,
`artsearch/search.py`) and, since this branch, in EvalBench's pool builder.

**Verification** (`check_fact`, verifier version 4 since 2026-11-25; this audit first described
version 3, and what changed and what it cost is in
[evalbench/CHECKER-V4.md](../evalbench/CHECKER-V4.md); version 5 since 2026-11-26 also rejects a
name or a unit put in the place of the quote's,
[evalbench/CHECKER-V5.md](../evalbench/CHECKER-V5.md)). Rules, no model:
the quote must occur in the cited passage; every number, unit and chemical formula of the
statement must be in the quote; the statement's other words must be in the quote or the
sentence around it; negation must agree. In version 4 a formula that is the subject of the
statement may also come from the sentence around the quote. Verdicts: supported, partial, unsupported,
invalid_citation.

**What the verifier cannot do**, by its own documentation (`docs/patentflow/PIPELINE.md`): catch an
error of meaning where the words all match, for example a value from a background section
attributed to the invention.

## 4. Tests and evaluation

- **Tests:** 368 pass in about 20 seconds (`.venv/bin/pytest`, run on 2026-11-25). Eight test
  files with 77 test functions cover PatentFlow; sixteen files cover EvalBench. All run
  offline: HTTP is stubbed, the model is the mock.
- **Not covered by any test:** the scripts under `benchmarks/` that produced the published
  numbers (`run_benchmark.py`, `prosecution_test.py`, `rescore.py`, `audit_tools.py`): no test
  file imports them. The Streamlit page `ui/streamlit_app.py` is not tested either.
- **Evaluation, and how far each number can be trusted:**

  | What | Where | Who judged | Standing |
  |---|---|---|---|
  | 40-item verification set: precision 0.909, recall 1.000 | `eval/verification_set.jsonl`, `patentflow eval` | an AI wrote the labels; two verifier checks were added after seeing the set (`docs/history/PROGRESS.md`) | provisional, pending expert verification; a change detector |
  | Landscape benchmark, 16 questions | `benchmarks/RESULTS.md` | counts are mechanical (quote found, verifier verdict); the audit sample was graded by a second AI model | the counts are measurements of the pipeline's own behaviour; correctness rests on AI grading |
  | Prosecution test, 20 unseen applications | `benchmarks/prosecution/unseen/` | same pattern; selection rule and pass mark written first | as above; the 3-application figure was tuned on and overstates |
  | EvalBench | `datasets/patent-chem-v1/` | nobody yet | no number exists |

  **No number in this repository has been verified by a human expert.** That is the gap
  EvalBench was built to close.

## 5. Code quality and maintainability

Good, and verified:

- No `TODO`, `FIXME` or `HACK` in `src/` or `ui/`. Two `noqa` and four broad `except Exception`
  in all of `src/patentflow/`, each with a stated reason or a logged traceback.
- Ruff lint and format are clean and enforced in CI.
- The verifier is a set of pure functions with a version number; a change of verifier is
  re-scored on stored runs without model calls (`benchmarks/rescore.py`).

Issues:

1. **Long functions.** `reports/render.py`: `to_markdown` about 154 lines, `to_html` about 132,
   with the same report structure written twice. `cli.py`: `build_parser` about 164 lines for
   21 subcommands in one file. `pipeline/verification.py`: `check_fact` 147, `units` 106.
2. **A default that is known not to work with the real model.** `passages_per_document`
   defaults to 40 (`config.py` line 64) while the README and `docs/history/LIVE-RUN-CHECK.md` tell the user
   to set 15 with 6,000 output tokens. The safe values live in documentation, not in code.
3. **A run is stored as one JSON text.** `RunStore.save` rewrites the whole run
   (`storage/db.py` line 45) on every save. There is no migration code: tables are created
   with `CREATE TABLE IF NOT EXISTS`, so a change to the run schema has no upgrade path for
   stored runs.
4. **Unfinished documentation.** `docs/ART-SEARCH.md` still holds three unfilled placeholders
   (`@@TABLE@@`, `@@DISK@@`, `@@RESULTS@@`). `docs/history/PROGRESS.md` reports 48 tests; there are 368.
5. **Undeclared dependencies** for one command (section 2).
6. **Benchmark scripts are untested** (section 4), yet every published number comes from them.
7. **Untracked work in the tree:** `benchmarks/finetune/` is not committed.

## 6. Missing functionality

- **The word check is literal.** It has no stemming, so "adding" and "Added" differ; the README
  attributes 101 of 135 held-back facts in the unseen prosecution set to it.
- **Summary sentences are checked less than facts.** They must cite verified facts, but their
  wording is the model's (README, "What these numbers do not show").
- **No vector search or re-ranking in the landscape pipeline** (section 3).
- **No authentication on the API.** `api/main.py` has no key, token or user check. The server
  binds to 127.0.0.1 by default (`cli.py` line 523), which is the only protection.
- **No job queue.** A run started over the API executes in a daemon thread
  (`api/main.py` line 104); it is lost if the process stops, and nothing limits how many run.
- **No PDF or OCR input.** Text comes from USPTO XML only.
- **Art search has no accepted result.** Its acceptance tests
  (`benchmarks/artsearch/known_item.py`) have not been run to completion; its document has
  the unfilled result slot named above.
- **No expert-verified evaluation** (section 4).

## 7. Reusable components

Each of these has a narrow interface and could be lifted into another project.

| Component | File | Why it travels |
|---|---|---|
| Quote-and-number verifier | `pipeline/verification.py` (`check_fact`, `normalize`, `numbers`, `units`, `formulas`); since build step 08 the rule code is in `src/prooflayer/verify/rules.py` and imported back | pure functions over three strings; no patent knowledge except the unit and formula tables |
| OpenAI-compatible client with grammar-safe schema and JSON retry | `llm/openai_compat.py`, `llm/base.py` | solves the "local model ignores the schema" problem once |
| Deterministic mock model | `llm/mock.py` | lets every pipeline test run offline |
| FTS5 document and passage index | `retrieval/index.py` | 184 lines, standard library only |
| Rate-limited HTTP client | `providers/http.py` | timeouts, bounded retries, a rate limiter, a disk cache |
| USPTO XML parsers | `providers/uspto_bulk.py`, `providers/st96.py`, `prosecution/parse.py` | the only patent-specific parts worth keeping as they are |
| EvalBench as a whole | `src/evalbench/` | imports PatentFlow in one file only, enforced by a test |
| Deny-list scanner | `src/evalbench/denylist.py` | keeps private terms out of a repository and its history |

## 8. Technical risks

1. **Every quality claim rests on AI judgment** until Stage B of EvalBench is done. The
   provisional figures could move in either direction once an expert labels the items.
2. **One model, one machine.** All results come from one local model on one graphics card. The
   behaviour the code works around (thinking text in the answer, a schema keyword that silently
   disables the grammar) is specific to that model and server.
3. **An outside data source that has changed before.** Two earlier sources were retired (the
   `patentsview` provider is kept as a stub that refuses to run). The current source needs a
   key and throttles back-to-back calls.
4. **Retrieval on a small corpus is the weak stage.** The README reports two questions with 3
   and 4 on-class documents out of 10 from a one-week corpus. Whether more weeks fix it has
   not been measured.
5. **The verifier trades recall for precision by rule.** It holds back true facts (README: 7 of
   16 held-back facts in one audit sample were graded correct) and a reviewer must rescue them.
6. **Stored runs have no upgrade path** (section 5, issue 3).
7. **The privacy boundary is a scanner plus discipline.** The deny-list's private terms live
   outside the repository; a machine without that file checks only the generic rules.
8. **One maintainer.** No second person has run the pipeline end to end; the only
   clean-machine evidence is the transfer check in `docs/history/TRANSFER-CHECK.md` and the clean-clone run
   recorded in `docs/evalbench/README.md`.

## Not checked in this audit

- The art-search index on disk and its contents (only its size and the code were looked at).
- Any run with the real model: none was started for this audit.
- The fine-tuning experiment under `benchmarks/finetune/` (untracked, not part of this branch).
- Security beyond what is stated above: no dependency scan was run.
