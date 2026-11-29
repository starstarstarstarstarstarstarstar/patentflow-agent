# PatentFlow: first real end-to-end run (real USPTO text + local Qwen)

Run: 2026-11-18. All numbers come from commands run in this session.

## Setup
- Data: archived USPTO weekly file `ipa241226.zip` (2024-12-26, 8,116 applications), see docs/history/BULK-CHECK.md.
  We indexed 2,123 materials/semiconductor docs into `var/bulk_index.sqlite3` (git-ignored).
- Model: `qwen/qwen3.5-9b` in LM Studio, loaded at 16k context. **Unloaded afterwards** (`lms ps`: none loaded).
- Settings (per-command env vars, no .env): `PATENTFLOW_PROVIDER=uspto_bulk_xml PATENTFLOW_LLM_BACKEND=openai_compatible
  PATENTFLOW_MAX_DOCUMENTS=10 PATENTFLOW_PASSAGES_PER_DOCUMENT=15 PATENTFLOW_LLM_MAX_TOKENS=6000`
- Question: "What deposition methods, precursors and process temperatures are disclosed for forming
  dielectric or metal thin films on semiconductor substrates?"

## Result: run `run_57d8a50e5ccc`, exit 0, 4m28s, status awaiting_review (draft)
- 10 documents (Lam, TSMC x2, Intel, YMTC, SEL x4, Samsung/Ajou), all on-topic.
- **122 facts: 105 supported, 10 partial, 7 unsupported, 0 invalid citations**. 105 are in the report.
- 18 model calls. One extract attempt still came back with no JSON and was retried successfully.
  One over-long fact (>600 chars) was dropped with a warning.
- Example output: ALD of SnO2 from tetrakis(dimethylamino)tin + H2O2 at 50–300 °C (Lam, US20240429091A1).
- Files: `var/reports/patentflow_run_57d8a50e5ccc.{md,html,json,csv}` + `_documents.csv`.

## Four failed runs and the three fixes (uncommitted; 50 tests pass, ruff clean)
1. Runs 1–2: "model output contained no JSON object". Qwen 3.5 writes "Thinking Process:" text until it hits
   max_tokens, and turning thinking off has no effect.
   **Fix:** `complete_json` now sends `response_format: json_schema` (`llm_structured_output`, default on).
2. Run 3: extraction worked but ran out of tokens at 4096 on 25-passage batches (finish "length").
   **Fix:** set 15 passages per document and a 6000 max_tokens budget (both env settings).
   Then a 601+ character statement crashed the run in `ExtractedFact`. **Fix:** a bad item is now dropped with a
   warning instead of failing the run.
3. Run 4: still "no JSON". Root cause, checked directly: **if the schema contains `maxLength` (or similar
   keywords), LM Studio silently drops the whole JSON constraint** (finish "length", 800 tokens of thinking).
   Without `maxLength`: finish "stop", 87 tokens, 1.1 s. **Fix:** `grammar_safe_schema()` strips
   maxLength/minLength/pattern/format before sending, and pydantic still enforces them afterwards.

## Fixed 2026-11-18 (later): report headings now come from the question
- The hard-coded battery THEMES table in `pipeline/synthesis.py` was replaced by `assign_themes()`:
  - one heading per plan concept (plan `concepts` + `synonyms` keys), matched on whole words. A concept is kept only if it
    matches 2+ facts and at most 80% of them, with up to 5 such headings;
  - plus one fact-type heading for every fact (Materials and compositions, Processes and methods, Process conditions,
    Properties and performance, Structures and devices, Other disclosures).
- New test `test_themes_come_from_the_plan_not_a_battery_list`. 51 tests pass, ruff clean.
- Re-ran only the summary step on the saved run with the real model (50 s; 0 summary sentences dropped):
  - Headings: Processes and methods 61 · Semiconductor substrate 26 · Dielectric thin film 25 · Process conditions 21 ·
    Materials and compositions 19 · Precursor 11 · Metal thin film 7 · Deposition method 7 · Properties and performance 3 ·
    Structures and devices 1.
  - The output is in `var/reports/rethemed/`. It was rendered with headless Chromium and checked by eye.
  - The stored run record in var/patentflow.sqlite3 still holds the old summary.
- Remaining limit: "Deposition method" has only 7 facts because the planner's synonyms for it did not include ALD/CVD.
  Heading quality now depends on plan quality.
- Still open: the "text does not mention thin film, semiconductor substrate" retrieval warning is too literal.
