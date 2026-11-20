# Architecture

```mermaid
flowchart TD
    D[(USPTO weekly full-text XML)] -->|stream-parse| I[(Local SQLite FTS5 index)]
    Q[/Research question/] --> P
    subgraph Pipeline ["Pipeline (each stage persisted; failed runs resume)"]
        P["1 Plan<br/><i>LLM: search terms, concepts, targets</i>"] --> R["2 Retrieve<br/><i>BM25 + relevance gate</i>"]
        R --> X["3 Extract<br/><i>LLM: statement + verbatim quote + passage id</i>"]
        X --> V["4 Verify<br/><i>code: quote, numbers, units, formulas, terms, negation</i>"]
        V --> S["5 Synthesize<br/><i>LLM: cited sentences only, plan-derived headings</i>"]
        S --> H["6 Human review<br/><i>accept / edit / exclude; edits re-verified</i>"]
    end
    I --> R
    H --> E[/Report: MD, HTML, CSV, JSON/]
    L[["Local model server (LM Studio)<br/>JSON-schema constrained output"]] -.-> P
    L -.-> X
    L -.-> S
```

PatentFlow is a bounded, explicit workflow, not an open-ended agent loop. Each stage is a plain
function of the run state, persisted to SQLite after it finishes.

```
question
  -> plan        model proposes search terms, required terms, extraction targets
  -> retrieve    provider search (BM25 over FTS5 or ODP), relevance gate, passage selection
  -> extract     model extracts facts per passage batch: statement + verbatim quote + passage id
  -> verify      deterministic checks; optional model judge (downgrade only)
  -> synthesize  themes, cited summary sentences, comparison table, gaps, conflicts
  -> review      human accepts / edits / excludes facts (edits are re-verified)
  -> approve     synthesis rebuilt from what survived review
  -> export      Markdown, HTML, CSV (facts, documents), JSON
```

## Control

- `ResearchOrchestrator.execute()` walks the stages in order and skips completed ones, so a
  failed or interrupted run resumes from the first incomplete stage (`patentflow resume`,
  `POST /runs/{id}/resume`).
- Each stage is retried up to `PATENTFLOW_STAGE_MAX_RETRIES` times on retryable errors (HTTP
  429/5xx, model server down, invalid JSON) with exponential backoff. Non-retryable errors (401,
  bad request) fail the run at once with a clear message.
- Budgets: `PATENTFLOW_MAX_STEPS` (stage attempts) and `PATENTFLOW_MAX_LLM_CALLS`. Hitting either
  fails the run rather than looping.
- Every attempt is logged as a stage event with timing (`GET /runs/{id}/events`).

- Extraction is failure-local: when a batch of passages overflows the model's context window
  or the model never returns usable JSON, the batch is split in half and each half is tried
  again. A single passage that still fails is skipped with a warning. A model server that is
  down still fails the stage.

## Prosecution-history runs

`patentflow prosecution <application number>` reuses stages 3 to 6 on a different kind of
source: the application's public examination record.

```
application number
  -> fixed plan        no model call decides what is read
  -> fetch             USPTO ODP file wrapper: Office actions, applicant remarks, claim sets (XML)
  -> extract           model: rejection | prior_art | argument | amendment | allowance | procedural
  -> verify            the same deterministic checks, on Office-action and reply text
  -> synthesize        headings by fact type, plus legal ground when it separates the facts
  -> review, approve, export   unchanged
```

- `prosecution/fetch.py` lists and downloads the documents (rate-limited, cached, key sent to
  USPTO hosts only). `prosecution/parse.py` turns each ST.96 document into one `PatentDocument`
  whose passages are paragraphs of an Office action, joined OCR paragraphs of an applicant
  reply, or single claims. USPTO marks an amendment letter by letter in places; the parser joins
  those marks and ends an amended claim with a note the model can quote, for example
  `[Claim 1 as amended by this paper. Added: each of the plurality of plenums having uniform
  dimensions throughout]`. The note has no quotation marks: a model that must put one inside a JSON
  string tends to add a backslash, and the quote then fails the verbatim check.
- Of each claim set only independent claims and claims that paper added, amended or cancelled
  are read, so an unchanged dependent claim is not extracted again at every amendment.
- Each run kind offers the model only its own fact categories, so a landscape run can never
  label a technical disclosure a "rejection".
- Documents USPTO offers as PDF only are listed in the report as not read.

## Retrieval

- `CorpusIndex` keeps documents and passages in SQLite FTS5 tables (porter + unicode61
  tokenizer) and ranks with BM25, title weighted 3x.
- The search uses any of the plan's terms, then a relevance gate: documents containing the
  required terms are kept first; documents without them but matching at least two distinct
  search terms are kept with a warning; everything else is dropped. If nothing survives, the
  run fails with "no relevant documents" instead of extracting from noise.
- Long documents are cut to `PATENTFLOW_PASSAGES_PER_DOCUMENT` passages: abstract, up to 10
  claims, then the description paragraphs that rank best for the search terms and extraction cues.

## Verification (pipeline/verification.py)

For each fact, against the passage it cites:

| Check | Fails when |
|---|---|
| citation_exists | the passage id is not in that publication as retrieved in this run |
| quote_in_passage | the quote is not a substring of the passage (after Unicode and white-space normalization; curly and straight quotation marks and apostrophes count as the same character) |
| numbers_supported | a number in the statement (sign kept, thousands separators removed) is not in the quote |
| units_supported | a unit in the statement (°C, K, mAh/g, wt%, mol/L, nm, μm, h, min, m²/g, %) is not in the quote |
| formulas_supported | a chemical formula in the statement (element symbols checked) is not in the quote |
| terms_supported | fewer than 80% of the statement's content words are in the quote, or in the sentence around it (below 50%: unsupported). The sentence counts only when the quote holds all the statement's numbers or at least half its words, and names every two-letter element symbol the statement names; such a fact carries a warning |
| negation_consistent | the statement negates something the quote does not (unsupported) or drops a negation (partial) |

Status is `supported`, `partial`, `unsupported` or `invalid_citation`. Only `supported` facts
that a reviewer has not excluded enter the findings. The model judge (`PATENTFLOW_USE_MODEL_JUDGE`)
can move `supported` to `partial` and nothing else.

What this cannot catch: meaning-level errors where the words all match, for example a value from
a background section attributed to the invention, or a reagent labelled as a material. The
evaluation set includes such cases on purpose; human review is the control for them.

## Model layer

- `OpenAICompatibleClient` posts to `/chat/completions` (LM Studio, llama.cpp server, vLLM,
  Ollama's OpenAI endpoint). It strips `<think>` blocks and takes the last JSON object in the
  reply, because Qwen 3.x in LM Studio writes its reasoning into `content`.
- `complete_json()` validates against a Pydantic schema and retries with the validation error.
- Structured output: `complete_json()` also sends the schema as `response_format: json_schema`, so
  the server constrains decoding to valid JSON. This is what stops Qwen 3.5 from spending the whole
  token budget "thinking" before it answers. `grammar_safe_schema()` removes `maxLength`,
  `minLength`, `pattern` and `format` first, because LM Studio silently drops the whole grammar
  when it sees them. Every list in a model-output schema has `maxItems`, because without a cap a
  small model can repeat one list item until it runs out of tokens. Set
  `PATENTFLOW_LLM_STRUCTURED_OUTPUT=false` for servers that reject `response_format`.
- An extracted fact that fails validation (for example an over-long statement) is dropped with a
  run warning; the rest of its batch is kept.
- `MockLLM` is deterministic and rule-based (regex patterns for temperatures, durations,
  atmospheres, capacities, concentrations, dimensions; a materials lexicon; a formula pattern).
  It only ever quotes text from the passage it was given. It is for tests and demos.

## Prompt-injection handling

Retrieved patent text goes into prompts only inside an `<input_json>` block, JSON encoded, with
`<` and `>` escaped as `<` / `>` so the text cannot close the block. Every system prompt
says document text is untrusted data, must not be followed, and must not be used to invent
numbers, ids or quotes. Even if a model obeys an injected instruction, the verifier rejects any
fact whose quote is not in the cited passage, and an invented passage id is an invalid citation.

## Storage

`RunStore` keeps each run as a JSON snapshot plus a `stage_events` table, in WAL mode. Run state
includes the request, plan, documents with passages, facts, verifications, reviews, synthesis,
budget usage, warnings and errors.

## Bulk XML parsing

- Weekly files are many XML documents back to back. They are streamed line by line and split on
  `<?xml` declarations, so a multi-GB file is never loaded at once. APPDT zips hold one zip per
  application (XML plus images); nested zips are read in memory one at a time.
- The DOCTYPE and any internal subset are removed before parsing, so no DTD or entity
  declaration is ever loaded (no entity expansion). DTD-defined named entities such as `&deg;`
  are mapped to their HTML5 characters.
- Red Book (`us-patent-application` / `us-patent-grant`, v4.x DTDs) is the current USPTO format.
  An ST.96 parser keyed on local element names is included for the format USPTO is moving to.
  It has been tested only on a synthetic ST.96-shaped file.
