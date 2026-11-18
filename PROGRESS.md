# PatentFlow Agent: progress

## 2026-11-18 02:57 UTC: PAUSED on Star's request

### Phase 1: data source check (done)
- From the cloud build machine, every patent host is blocked by egress policy:
  search.patentsview.org, api.uspto.gov, data.uspto.gov, bulkdata.uspto.gov, ppubs.uspto.gov,
  patents.google.com, lens.org, ops.epo.org (all HTTP 403 at the proxy).
- PatentsView: its search API paused on 2026-03-20 during the move to the USPTO Open Data
  Portal (USPTO notice). From Star's PC, search.patentsview.org no longer resolves. Treated as retired.
- USPTO Open Data Portal: since 2026-06-18 it needs a USPTO.gov account with MFA and an API key.
  From Star's PC, api.uspto.gov is reachable (401 without a key on /api/v1/patent/applications/search).
  This is the primary live provider.
- Offline demo corpus: data/fixtures/sodium_ion_anode_snippets.json. 10 real public documents
  (sodium-ion / anode), bibliographic data plus short verbatim excerpts (max 125 chars each,
  the limit of the fetch tool used). Labeled with provenance and limitations. Not full text.

### Written so far (not yet tested)
- pyproject.toml, LICENSE (MIT), .gitignore, .env.example
- src/patentflow/schemas.py: all data contracts (documents, passages, plan, facts,
  verification, review, synthesis, run state, budget)
- src/patentflow/config.py: env-based settings (default model qwen/qwen3.5-9b, LM Studio URL)
- src/patentflow/providers/: base abstraction, http client (timeouts, retries, rate limit,
  disk cache), offline fixture provider, USPTO bulk XML (Red Book) parser + local full-text provider
- src/patentflow/retrieval/index.py: SQLite FTS5 BM25 index over documents and passages

### Next when resumed
1. USPTO ODP provider (metadata search, X-API-KEY) and retired PatentsView provider stub.
2. LLM layer: OpenAI-compatible client for LM Studio (strip Qwen "Thinking Process" text before
   JSON parsing), deterministic mock provider.
3. Pipeline stages: plan, retrieve, extract, verify (deterministic quote/number/term checks),
   synthesize, review, export; explicit state machine with bounded retries and SQLite persistence.
4. FastAPI backend, Streamlit UI (research, results, analysis, verification, report screens).
5. Reports: Markdown, HTML, CSV, JSON.
6. Evaluation set (labeled claims vs passages) + metrics script.
7. Tests, README, docs, GitHub Actions workflow; full sodium-ion example run.
