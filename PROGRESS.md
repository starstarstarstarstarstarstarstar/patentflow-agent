# PatentFlow Agent: progress

Newest first. The Google handoff doc can't be written from here, so this file is the progress
record. The main chat reads it.

## 2026-11-18 04:05 UTC: first full build done (offline demo end to end)

### Works
- Full pipeline: plan, retrieve, extract, verify, synthesize, human review, approve, export.
  Explicit state machine with retries, step and model-call budgets, SQLite persistence, resume.
- Deterministic verification: citation exists, quote verbatim in passage, numbers (with sign),
  units (incl. °C vs K), chemical formulas, content terms, negation polarity. Model judge can
  only downgrade. Reviewer edits are re-verified.
- Reports: Markdown and HTML (sections 1 to 10, DRAFT banner until approved), facts CSV,
  documents CSV, JSON.
- FastAPI backend (runs, events, review, approve, report, export, providers, models).
- Streamlit UI with five screens; clicked through end to end with Streamlit's test harness
  against a live API (new run, review a fact, approve): no errors.
- CLI: run, resume, review, approve, export, runs, providers, models, serve, ui, eval,
  pgpub-list, pgpub-download, ingest-bulk, inspect-bulk.
- Data providers:
  - `uspto_bulk_xml` (primary): streaming Red Book parser (handles nested APPDT zips, strips the
    DOCTYPE so no DTD/entities load, maps named entities like `&deg;`), ST.96 parser, FTS5 index,
    `--keep` regex filter.
  - PGPub downloader for ODP product APPDT (`ipaYYMMDD.zip`): key from `USPTO_ODP_API_KEY`,
    clear message on 401/403, key only sent to *.uspto.gov, redirects followed without the key.
  - `uspto_odp` metadata search (secondary), enriched from the bulk index.
  - `offline`: 10 real sodium-ion anode documents, short verbatim excerpts, labelled in every run.
  - `patentsview`: retired stub that refuses to run.

### Test results (exact)
- `pytest`: 48 passed, 0 failed (Python 3.13, Linux, cloud build machine).
- `ruff check` and `ruff format --check`: clean.
- `patentflow eval` on 40 items whose labels were written by an AI (20 supported, 4 partial,
  13 unsupported, 3 invalid citation). These figures are provisional, pending expert
  verification; they serve as a change detector, not as validated performance:
  - citation precision (report gate) 0.909, recall 1.000, F1 0.952 (tp 20, fp 2, fn 0)
  - invalid-citation detection precision 1.000, recall 1.000
  - 4-class accuracy 0.925
  - misses, all meaning-level: a background graphite capacity attributed to the invention
    (partial, gold unsupported); "Material: graphite" from a prior-art sentence and
    "Material: H2O2" (an oxidant) both pass string checks. Human review is the control here.
  - caution: this is a development set, and two checks (K unit, negation) were added after
    seeing it, so the numbers are optimistic. A held-out set from real bulk XML is the next step.
- End to end offline run: 8 documents, 22 facts, 22/22 report facts quote their cited passage
  verbatim.
- Example approved report: `examples/outputs/` (3 facts excluded, 2 edited by review).

### Not done / blocked
- **No real USPTO full text yet.** Every patent host is blocked from the cloud build machine.
  Needs Star's ODP API key on the PC, then:
  `patentflow pgpub-download --file ipaYYMMDD.zip --ingest --keep "sodium|Na-ion"`.
  Without a key, a weekly file downloaded by hand works with `patentflow ingest-bulk`.
- Red Book parser is tested on synthetic TEST files only, not a real weekly file. ST.96 likewise.
  First real check: `patentflow inspect-bulk <file> --limit 5`.
- ODP datasets API response shape is coded from the documented paths; the file listing parser
  is tolerant but unverified against a live response.
- Not yet run against LM Studio (qwen/qwen3.5-9b). Only the mock model has run end to end.
- Not yet installed or run on the Fedora PC. Proposed folder: ~/Projects/patentflow-agent.
- Mock model extracts the same facts whatever the question; it is for tests and demos only.
- Handoff doc: ChatGPT's section was still empty at 04:05 UTC, so nothing to review yet.

### Commits (local only, nothing pushed)
- e07b2e4 Scaffold
- 5ac6079 Pipeline, verification, synthesis, review, storage, reports, FastAPI, providers
- 435033e CLI, Streamlit UI, evaluation set and metrics
- 33e1601 Tests, synthetic TEST XML, entity handling, key-safe redirects, lint
- c870171 Docs, CI, examples, this file

## 2026-11-18 02:57 UTC: paused on Star's request, resumed 03:36 UTC
- Data source check: PatentsView retired; ODP needs a USPTO.gov account with MFA and an API key;
  cloud egress blocks patent hosts. Star's PC reaches api.uspto.gov (401 without a key).
- Built the offline demo corpus and the first scaffold.
