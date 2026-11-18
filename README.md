# PatentFlow Agent

Evidence-backed patent landscape research that runs on your own machine. You ask a technical
question; PatentFlow plans a search, retrieves patent publications, extracts technical facts,
checks every fact against a verbatim quote from the cited passage, lets a human accept, edit or
exclude each fact, and exports a cited report (Markdown, HTML, CSV, JSON).

> PatentFlow produces technical research summaries. It does not give patentability, validity,
> infringement or freedom-to-operate opinions, and it is not legal advice.

## What it guarantees

- **No invented references.** Publication numbers, titles, assignees, inventors and text come
  only from the data provider. The model never writes them.
- **Every reported fact has a verbatim quote** that occurs in the cited passage of the cited
  publication, and every number (with its sign), unit and chemical formula in the statement
  appears in that quote. Facts that fail go to an "uncertainty flags" section, not the findings.
- **Synthesis sentences must cite facts**, and sentences containing numbers that are not in the
  cited quotes are dropped.
- **A model judge can only downgrade** a fact, never upgrade one.
- **Human review gates the final report.** Reviewer edits are re-verified against the original
  quote, so an edit cannot push an unsupported statement into an approved report.
- **Offline data is labelled as such** in every run, warning and report.
- **Retrieved text is treated as untrusted data.** Prompts wrap document text as escaped JSON with
  explicit rules not to follow instructions found inside documents.

## Data sources

| Provider | What it is | Full text | Needs |
|---|---|---|---|
| `uspto_bulk_xml` (primary) | Weekly USPTO pre-grant publication full-text XML (ODP product `APPDT`, files `ipaYYMMDD.zip`), parsed by a streaming Red Book (ST.36-based) and ST.96 parser into a local SQLite FTS5 index | yes | the weekly files: downloaded with an ODP API key, or placed by hand |
| `uspto_odp` | USPTO Open Data Portal application search (metadata); enriched with text from the bulk index when present | only via bulk index | ODP API key |
| `offline` | 10 real public sodium-ion anode documents with short verbatim excerpts, for demos and tests | excerpts only | nothing |
| `patentsview` | Retired in 2026; kept as a stub that refuses to run | n/a | n/a |

See [docs/data-sources.md](docs/data-sources.md) for the details, the API key steps and what is
not used (no scraping of unsupported sites, no confidential USPTO material).

## Quick start (offline demo, no keys, no model)

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
patentflow run "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?" --out var/reports
patentflow runs                      # find the run id
patentflow review RUN_ID -v          # see each fact, its quote and every check
patentflow review RUN_ID F_xxxx excluded --note "background art"
patentflow approve RUN_ID --out var/reports
```

The finished example from exactly this flow is in [examples/outputs/](examples/outputs/).

## With a local model (LM Studio)

```bash
cp .env.example .env
# in .env: PATENTFLOW_LLM_BACKEND=openai_compatible, PATENTFLOW_LLM_MODEL=qwen/qwen3.5-9b
patentflow models                    # checks LM Studio is reachable and lists models
patentflow run "..." --llm openai_compatible --model qwen/qwen3.5-9b
```

See [docs/local-models.md](docs/local-models.md).

## With real USPTO full text

```bash
export USPTO_ODP_API_KEY=...         # from data.uspto.gov (USPTO.gov account with MFA)
patentflow pgpub-list --from 2026-10-01 --to 2026-10-31
patentflow pgpub-download --file ipa261029.zip --ingest --keep "sodium|Na-ion"
patentflow run "..." --provider uspto_bulk_xml
```

Without a key you can download weekly files in a browser and run
`patentflow ingest-bulk path/to/ipaYYMMDD.zip --keep "sodium"`.

## API and UI

```bash
patentflow serve                     # FastAPI on http://127.0.0.1:8000 (docs at /docs)
patentflow ui                        # Streamlit on http://localhost:8501
```

The UI has five screens: Research (new question), Results (documents, plan, stage log),
Analysis (Plotly charts and the comparison table), Verification & review (every fact with its
quote, passage and check results; accept, edit or exclude), and Report & export (approve and
download).

## Evaluation

```bash
patentflow eval                      # or: python -m patentflow.evaluation.metrics
```

Scores the verifier on 40 labelled statement/quote/passage items built from the offline corpus
(including hard cases a string-level checker misses) and runs the pipeline end to end to check
citation exactness. Current numbers are in [PROGRESS.md](PROGRESS.md).

## Tests

```bash
pytest
ruff check src tests ui
```

## Layout

```
src/patentflow/
  schemas.py           data contracts
  config.py            settings from env / .env
  providers/           offline, uspto_bulk (Red Book), st96, pgpub_download, uspto_odp, http
  retrieval/index.py   SQLite FTS5 BM25 index
  llm/                 OpenAI-compatible client, deterministic mock, prompts
  pipeline/            orchestrator (state machine), verification, synthesis, review
  storage/db.py        run persistence (SQLite)
  reports/render.py    Markdown, HTML, CSV, JSON
  api/main.py          FastAPI
  evaluation/metrics.py
  cli.py
ui/streamlit_app.py
eval/verification_set.jsonl
data/fixtures/sodium_ion_anode_snippets.json
docs/                  architecture, data sources, Fedora setup, local models
```

## License

MIT. See [LICENSE](LICENSE).
