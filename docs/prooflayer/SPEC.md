# ProofLayer: specification

Written 2026-11-26 (build step 07). This is the plan of record for the engine. A later step
that needs to depart from it writes a new entry in `docs/DECISIONS.md` and edits this file in
the same commit.

## 1. What it is, in plain words

ProofLayer is a document engine. A file goes in (a PDF, a text file, a patent in XML). A
question goes in. What comes out is an answer in which every statement points at an exact
place in the file: this page, from this character to that character. A machine can open the
page, cut the text at those two positions, and see whether the quoted words are there.

If the engine cannot find text that backs a statement, it does not print the statement as if
it were fine. It marks it, drops it, or declines to answer and says why.

It is an engine, not an application. PatentFlow (patent research) is the first application
built on it. EvalBench measures it from the outside.

### What exists at this commit

| Part | State on 2026-11-26 |
| --- | --- |
| Data model (`src/prooflayer/models.py`) | BUILT. 56 tests in `tests/test_prooflayer_models.py`. |
| Interfaces (`src/prooflayer/interfaces.py`) | BUILT as descriptions only. Exercised with in-memory stand-ins in `tests/prooflayer_fakes.py` (11 tests in `tests/test_prooflayer_interfaces.py`), not with real parts. |
| Stable ids (`src/prooflayer/ids.py`) | BUILT. |
| Import rule and dependency check (`tests/test_prooflayer_imports.py`) | BUILT. Shown to fail on planted violations. |
| Verification (`src/prooflayer/verify/`) | BUILT in step 08. The rule-based checker, version 4 then and version 5 since 2026-11-26 (`docs/evalbench/CHECKER-V5.md`), moved here from PatentFlow: the same verdict, checks and warnings on all 200 benchmark items before and after. `RuleVerifier` is the first real implementation of an interface. `JudgeVerifier` (a model's second opinion, `JudgeAnswer`) is optional, off by default, and has only been run with a scripted stand-in. Read `docs/prooflayer/VERIFY.md`. |
| Ingest (`src/prooflayer/ingest/`) | BUILT in step 09. `PdfParser` (PyMuPDF: blocks in reading order with page and box, headings, tables as cells with boxes, OCR for a page without text through `RapidOcrEngine`), `PlainTextParser`, `PatentXmlParser`. 51 tests on PDFs made inside the tests. Three real papers were parsed and what came out wrong is listed in `docs/prooflayer/INGEST-LIMITS.md`: read it, there is no accuracy figure. |
| Chunking (`src/prooflayer/chunk/`) | BUILT in step 10. `StructureChunker`: by heading and paragraph with a size limit and an overlap, tables as their own chunks with the header rows repeated. 33 tests. On the three real papers: 214 chunks, 0 whose text is not at its spans, 0 characters unaccounted for. Read `docs/prooflayer/CHUNKING.md`: the cuts have not been judged by anyone. |
| Storage (`src/prooflayer/store/`) | BUILT in step 10. `SqliteStore` (FTS5, vectors as float32 bytes) and `PostgresStore` (tsvector + GIN, pgvector + HNSW, Alembic migration 0001), one shared test suite (38 tests; the PostgreSQL half skips with the reason when the container is down). Read `docs/prooflayer/STORE.md`: the two back ends rank keyword hits differently, and PostgreSQL's ranking is not BM25. |
| Retrieval (`src/prooflayer/retrieve/`) | BUILT in step 11. `OnnxEmbedder` (bge-small-en-v1.5; PatentFlow's `QueryEncoder` is now a subclass of it), `KeywordRetriever`, `VectorRetriever`, `HybridRetriever` (reciprocal rank fusion), `OnnxCrossEncoderReranker` and `RerankingRetriever` (optional, off by default; `reranker_status()` says INSTALLED or NOT INSTALLED). Tests on hand-built corpora where the right ranking is known, on both databases. Measured through EvalBench on provisional AI grades only: `docs/prooflayer/EVAL.md` section 3. Read `docs/prooflayer/RETRIEVAL.md`. |
| Generation and the plain pipeline (`src/prooflayer/generate/`, `src/prooflayer/pipeline.py`) | BUILT in step 12. `OpenAICompatibleClient` (the one model client of D5, fits the `ModelClient` shape: retries with backoff, a timeout, a clear error for a reply that does not parse), `QuoteGenerator` (the first real `Generator`; the model returns `DraftAnswer` with `DraftClaim`s: statement, passage number, quote) and `pipeline.answer_question` (retrieve, draft, verify each claim with the engine's verifier, keep or mark or drop, abstain with a reason). 23 tests with a scripted model and a pretend server. One live run with a local model on four questions, read by an AI and judged by nobody; one recorded EvalBench run, provisional (`docs/prooflayer/EVAL.md` section 4). Read `docs/prooflayer/GENERATE.md`. |
| Agent workflow (`src/prooflayer/agent/`) | BUILT in step 13. `run_agent`: a LangGraph graph of 8 nodes (plan, retrieve, extract, verify, decide, rewrite, draft, abstain) around the plain pipeline's generator and checker; at most 2 extra rounds; every step recorded in an `AgentTrace` that `replay` runs again without a model. 24 tests with a scripted model, one per way out of the graph. One live look on one question; recorded EvalBench runs against the plain pipeline, provisional (`docs/prooflayer/EVAL.md` section 5). Read `docs/prooflayer/AGENT.md`. |
| HTTP API (`src/prooflayer/api/`) | BUILT in step 14. A FastAPI app for the engine alone, no sign-in: upload or register a document, ingest status, list and read documents and pages, search (keyword, vector, hybrid, optional rerank), ask (pipeline or agent), read an answer and an agent trace, health. One error body for every failure; limits on file size, file type (by content) and query length. 49 tests with the test client; every endpoint called once with curl against a running server. What it is not (no job queue, no rate limit, ingest records in memory): `docs/prooflayer/API.md`. |
| Everything in the module map below marked with step 15 or later | NOT BUILT. |

Three real PDFs have been parsed (step 09) and judged by reading, not by a score. They were
chunked and stored in both databases (step 10) and read back exactly. No search for a
real question was run on them. Step 11 ran the four retrievers on the 325 patent documents of
the benchmark corpus and its 12 questions (AI-written, unreviewed), graded by an AI judge
only. Nothing in this document is a measured result; the measured ones are in
`docs/prooflayer/EVAL.md`.

## 2. Scope

In scope, from the owner's brief (`var/pq/portfolio-build/BRIEF.md`, project 2):

1. Read documents: PDF text with layout, tables, OCR for pages with no text layer; also plain
   text and patent XML, so documents PatentFlow already has enter the same model.
2. Cut documents into chunks that never lose where their text came from.
3. Search: keyword (BM25), vector (embeddings), both fused, optional reranking.
4. Answer a question from the found chunks, as structured output, with exact quotes.
5. Check every quote and statement against the stored text. Handle doubt: mark, drop, abstain.
6. An agent workflow (plan, retrieve, extract, verify, retry, draft) beside a plain pipeline
   that it is compared with.
7. Store documents, chunks and answers in a database. Serve all of it over HTTP.

Out of scope for the engine: see section 9.

## 3. Module map

One folder per job. A folder is built by the step named beside it.

```
src/prooflayer/
  __init__.py      package docstring and version                      step 07 (this one)
  ids.py           ids that come out the same every time              step 07
  models.py        the data model: section 4                          step 07
  interfaces.py    the eleven interfaces: section 5                   step 07
  verify/          the rule-based support checker, moved from          step 08
                   PatentFlow unchanged; an optional model judge
  ingest/          PDF parser (PyMuPDF), tables, OCR, plain text,      step 09
                   patent XML
  chunk/           chunkers that keep source positions                 step 10
  store/           SQLite and PostgreSQL behind one Store interface,   step 10
                   migrations
  retrieve/        embedder, keyword, vector, hybrid, reranker         step 11
  generate/        model client, answer drafting with quotes           step 12
  pipeline.py      the plain-function pipeline (the baseline)          step 12
  agent/           the same task as a LangGraph graph                  step 13
  api/             FastAPI app for the engine alone                    step 14
```

Built in step 13: `agent/` (`docs/prooflayer/AGENT.md`). Its working state (`AgentState`) and
its record of a run (`Transition`, `AgentTrace`) live in `agent/state.py`, and its `Planner`
protocol in `agent/planner.py`. They are not part of the data model of section 4 or the
eleven interfaces of section 5: only the agent uses them. Only `agent/` imports LangGraph.

Who may import whom (CONTRACT rule 4, enforced by `tests/test_prooflayer_imports.py`):

```
patentflow  ----->  prooflayer  <-----  prooflayer_cloud
evalbench   ----->  (any system, but only from inside src/evalbench/adapters/)
prooflayer  ----->  none of the above
```

Inside the engine the rule of thumb is: `models.py` imports nothing from the engine except
`ids.py`; `interfaces.py` imports only `models.py`; every folder imports `models` and
`interfaces` and, where it must, a folder built before it. `pipeline.py`, `agent/` and `api/`
are the only places that put parts together.

## 4. The data model

All of it is in `src/prooflayer/models.py`. Every model is a Pydantic model.

### The one idea: the text of a page is the only ruler

Every position anywhere in the engine is a page number plus two character offsets into
`Page.text`. `char_end` is one past the last character, like a Python slice.

```
Document
  pages: [Page]
            text  = "Sintering\n\nThe pellet was sintered at 1070 C for 2 hours."
                     0        9  11                                              57
            blocks: [Block 0: chars 0..9,   kind heading, box (72,100,540,130)]
                    [Block 1: chars 11..57, kind text,    box (72,140,540,170)]
            tables: [Table: cells with row, column, text, box]

Chunk     text  = the text at its spans, joined by "\n"
          spans = [SourceSpan(page 1, chars 11..57)]

Evidence  quote = "sintered at 1070 C"
          spans = [SourceSpan(page 1, chars 26..44)]     <- found by Chunk.locate()

Claim     statement + [Evidence] + support status + the checks that led to it
Answer    [Claim] + overall support + abstain flag and reason + what was dropped
```

Why this and not "page and paragraph number": a paragraph number says roughly where. Two
offsets say exactly where, and "is the quote really there" becomes one string comparison.
The price: the page text must never change after ingest. A document that is parsed again by
a newer parser is a new set of offsets, so its chunks and its stored answers are rebuilt.
See `docs/DECISIONS.md` entry 4.

### The models

| Model | What it is | Rules it refuses to break (each has a test) |
| --- | --- | --- |
| `BoundingBox` | A rectangle in PDF points, origin top-left, y downward | `x0 <= x1`, `y0 <= y1` |
| `Block` | One piece of a page in reading order, with page number, offsets, box, kind (`text`, `heading`, `table`, `figure`, `other`), source (`native` or `ocr`) | `char_end - char_start == len(text)` |
| `BlockDraft` | A block before its offsets are known | |
| `TableCell`, `Table` | A table as cells that keep row, column and box; `header_rows`; `block_id` of the block that holds the table as text | cells inside the table, no cell twice, header rows not more than rows |
| `Page` | Page number, text, blocks, tables, width and height | each block's text equals the page text at its offsets; blocks in order and not overlapping; a table's block is on the page |
| `Document` | Id, collection, title, source name, media type, sha256 of the original bytes, parser name, pages, metadata | pages numbered 1, 2, 3 in order; at least one page; block and table ids unique; sha256 is 64 hex characters |
| `DocumentSummary` | A document without its pages, for lists | |
| `SourceSpan` | Document id, page number, `char_start`, `char_end`, optional box | at least one character |
| `Chunk` | Id, document id, ordinal, kind (`text`, `table`), text, spans, heading path, chunker name | spans in the same document; span lengths plus joins equal the text length |
| `SearchFilter`, `RetrievalQuery`, `IndexHit`, `RetrievedChunk` | The small types search passes around; `RetrievedChunk` carries chunk, score, rank and the retriever's name | `top_k` from 1 to 200, rank from 1 |
| `OcrLine` | One line read from an image, box in pixels, confidence | confidence from 0 to 1 |
| `CheckResult` | One named check a verifier ran, passed or not, detail | |
| `Evidence` | A quote, the chunk it is pinned on, and its spans (empty when the quote was not found) | spans in the named document |
| `Claim` | Statement, evidence, `support`, checks, warnings, verifier name, application fields | a verdict names its verifier; `supported` and `partial` need at least one quote that was found |
| `Usage` | Model name, calls, tokens, seconds. No money field | |
| `Answer` | Question, text, claims, dropped claims, `support`, `abstained`, reason, retrieved chunks, usage | see below |

Two helpers do arithmetic that must not be written twice:

- `page_from_blocks(document_id, page_number, drafts)` builds a page and works out every
  offset. Parsers call it.
- `Chunk.locate(start, end)` turns a slice of a chunk's text into spans on the page. A quote
  that crosses the join between two spans comes back as two spans.

And one check needs the document beside the chunk: `chunk_problems(chunk, document)` returns
what is wrong with a chunk (empty list means its text is exactly the text at its spans).
Step 10 must show an empty list for every chunk of every document it stores.

### Support status

`SupportStatus` has five values. Four are the ones PatentFlow's checker and the EvalBench
labels already use, spelt the same: `supported`, `partial`, `unsupported`,
`invalid_citation`. The fifth is new: `unverified`, the status of a claim no checker has
looked at. It exists so that "nobody checked" can never be read as "checked and fine".

From worst to best: `invalid_citation`, `unsupported`, `unverified`, `partial`, `supported`.

### What an Answer guarantees

- It either abstains or it has at least one claim. Text with no claim behind it cannot be
  built.
- If it abstains: no text, no claims, a reason (`no_evidence`, `insufficient_support`,
  `out_of_scope`, `model_error`), and support `unsupported`.
- If it does not abstain: its `support` is the WORST status among its claims.
- `dropped` holds claims that were produced and withheld. Each keeps its status and checks.
  That is the record of what was dropped and why.

What it does not guarantee: that a `supported` claim is true. `supported` means the checker
that is named in `Claim.verifier` passed it. How often that checker is right is a measured
question (`docs/evalbench/LABEL-LOG.md`), not a property of the data model.

### Ids

`stable_id(prefix, *parts)` gives ids such as `chk_3f2a9c0d1b7e4a55`: a prefix and the first
16 hex characters of a SHA-256 of the parts. Convention for the steps that follow:

| Thing | Id made from |
| --- | --- |
| Document | `doc` + collection + sha256 of the file's bytes (`ids.document_id_for`). Step 10 decided: the same file in two collections is two documents (`docs/DECISIONS.md` entry 13) |
| Block | `blk` + document id, page number, order |
| Table | `tbl` + document id, page number, position on the page |
| Chunk | `chk` + document id, chunker name with version and settings (`structure/1:1200:150`), ordinal |
| Claim | `clm` + answer id, position |

Same bytes in, same ids out. That is what makes ingest repeatable and lets two evaluation
runs be compared item by item.

### Rules of the base class

- Unknown field names are an error (`extra="forbid"`).
- Models cannot be edited in place (`frozen=True`).
- `model_copy(update=...)` runs the rules again. Plain Pydantic does not
  (`docs/prooflayer/DEBUGGING-NOTES.md`, entry 1).

## 5. The interfaces

All in `src/prooflayer/interfaces.py`, as `typing.Protocol` classes: a class fits an interface
by having the methods, without inheriting anything. The signatures below are the contract.

| Interface | Method | What it must do | Real implementation |
| --- | --- | --- | --- |
| `Parser` | `parse(data: bytes, *, source_name, collection="default") -> Document` | Bytes to pages, blocks, tables. `ValueError` for bytes it cannot read. | BUILT, step 09: `PdfParser`, `PlainTextParser`, `PatentXmlParser` in `prooflayer/ingest/` |
| `OcrEngine` | `read(image_png: bytes) -> list[OcrLine]` | Lines in reading order, boxes in pixels | BUILT, step 09: `RapidOcrEngine` (`rapidocr-onnxruntime`, D3) |
| `Chunker` | `chunk(document) -> list[Chunk]` | Every chunk passes `chunk_problems` | BUILT, step 10: `StructureChunker` in `prooflayer/chunk/` |
| `Embedder` | `embed(texts, *, role: "query" or "passage") -> ndarray`; `dimension` | Shape (n, dimension), float32, rows of length 1 | step 11: the ONNX model PatentFlow uses (D4) |
| `KeywordIndex` | `add(chunks, *, collection)`, `search(query, *, top_k, where) -> list[IndexHit]`, `remove_document(id)` | BM25, best first | BUILT, step 10: `store.keyword_index` (SQLite FTS5 with BM25; PostgreSQL full text with `ts_rank`, which is NOT BM25: `docs/DECISIONS.md` entry 15) |
| `VectorIndex` | `add(chunks, vectors, *, collection)`, `search(vector, *, top_k, where)`, `remove_document(id)`; `dimension` | Cosine similarity, best first | BUILT, step 10: `store.vector_index` (float32 bytes in SQLite, exact; pgvector with HNSW in PostgreSQL) |
| `Retriever` | `retrieve(query: RetrievalQuery) -> list[RetrievedChunk]` | Best first, ranks 1, 2, 3, the retriever's name on every hit | step 11: keyword, vector, hybrid by reciprocal rank fusion |
| `Reranker` | `rerank(query, hits, *, top_k=None) -> list[RetrievedChunk]` | May reorder; renumbers ranks | step 11: small ONNX cross-encoder, optional, off by default |
| `Generator` | `generate(question, context) -> Answer` | A DRAFT: claims `unverified`, quotes not yet located. Abstains when the chunks do not answer. | step 12 |
| `Verifier` | `verify(claim, chunks: Mapping[str, Chunk]) -> Claim` | New claim with `support`, `checks`, located evidence. An unknown chunk id is `invalid_citation`. | BUILT, step 08: `RuleVerifier` (the rule-based checker, version 4 then, version 5 since 2026-11-26) and the optional `JudgeVerifier` |
| `Store` | `save_document(document, chunks)`, `get_document`, `list_documents`, `delete_document`, `get_chunks`, `chunks_of`, `save_answer`, `get_answer`, `close` | Saving the same id again replaces; delete takes chunks along | BUILT, step 10: `SqliteStore`, `PostgresStore` (D2). Both also refuse a chunk whose text is not at its spans |

Notes that matter when implementing:

- **One object may be several interfaces, but not these three.** Step 07 expected the SQLite
  store to be the `Store`, the `KeywordIndex` and the `VectorIndex` in one class. Step 10
  found that it cannot: both index interfaces have an `add` and a `search` with different
  arguments. The store hands out `store.keyword_index` and `store.vector_index` instead;
  they share its connection, and `save_document` writes rows and keyword entries in one
  transaction (`docs/DECISIONS.md` entry 14).
- **The generator is never trusted about positions.** It returns quotes. The verifier finds
  each quote in the stored chunk text and fills in the spans with `Chunk.locate`. A quote
  that is not found keeps empty spans and can never make a claim `supported` (the `Claim`
  model refuses it).
- **A score is meaningless without its retriever.** BM25 scores, cosine similarities and
  fused rank scores are on different scales. `RetrievedChunk.retriever` is required.
- **`isinstance(x, Retriever)` only checks that the methods exist.** It does not check
  arguments or return types. The proof that a part fits is a test that runs it.
- **Do not send `Claim` or `Answer` to the model as its output schema.** They carry
  `minLength` and a date `format`, and the CONTRACT records that length and pattern keywords
  in a schema silently switch the local model's structured output off. Step 12 defines small
  output models of its own (statement, quote, which chunk) and builds `Claim` objects from
  them.
- **Chunk text is exactly the source text, so context goes beside it, not into it.** A
  chunker that wants the section heading in front of a chunk for embedding puts it in
  `Chunk.heading_path`; the code that builds the text to embed joins the two. Writing the
  heading into `Chunk.text` would break the rule that the text equals the text at the spans.

### How sure are we that these interfaces are right

Not very, and it is stated here so nobody reads the table above as settled. They were tested
in this step with stand-ins of 13 to 44 lines each (`tests/prooflayer_fakes.py`), wired end
to end in `tests/test_prooflayer_interfaces.py`: bytes to parsed document to chunks to store
and indexes to retrieval to a drafted answer with one true quote and one invented quote to
verification to a stored answer whose citation reads back from the stored page. That shows
the pieces connect. It does not show they are convenient for a real PDF parser or a real
database. The first real implementation of each interface may change it. The procedure:
change `tests/test_prooflayer_interfaces.py` and the stand-in first, see what else breaks,
then write a `docs/DECISIONS.md` entry and correct the table above.

## 6. What is reused from PatentFlow, file by file

Inspected on 2026-11-26 at commit 8071d3d: 48 Python files under `src/patentflow/`, 41 of
them not empty, 8,172 lines in all. Every non-empty file is in the table.

Three words are used:

- **MOVES**: the code goes into `src/prooflayer/`. The PatentFlow file keeps its public names
  by importing them from the engine, so nothing that imports PatentFlow has to change.
- **WRAPPED**: the code stays where it is; a small piece in PatentFlow (step 15) converts
  between its types and the engine's and calls the engine.
- **STAYS**: patent-specific or application-specific. The engine has no use for it.

| File (lines) | What it does | Fate | Detail |
| --- | --- | --- | --- |
| `pipeline/verification.py` (584) | The rule-based support checker, version 4 | **MOVED**, step 08 (`docs/prooflayer/VERIFY.md`) | `check_fact` and its helpers (`normalize`, `numbers`, `units`, `formulas`, `quote_context`, `content_terms`, the word lists) go to `prooflayer/verify/`. `VERIFIER_VERSION`, `check_fact`, `apply_judge` stay importable from the old path. `find_conflicts` stays behind: it compares fact categories, which are a PatentFlow notion. Verdicts must not change on any of the 200 benchmark items. |
| `artsearch/vectors.py` (150) | Query encoder (ONNX, CPU) and a faiss index | **MOVES** in part, step 11 | `QueryEncoder`, `model_dir`, `QUERY_PREFIX`, `DIM` (about 35 lines) become the engine's `Embedder`. The engine cannot import PatentFlow, so "wrapped once in the engine" (D4) means the code lives in the engine and PatentFlow imports it back. `build_index` and the faiss `VectorIndex` class STAY: they serve the art-search index of whole weekly patent files, which is not an engine store. |
| `llm/base.py` (159) | Model client base class, JSON repair, `LLMError` | **MOVED IN PART**, step 12 | `LLMError`, `LLMResponse`, `strip_thinking` and `extract_json_object` now live in `prooflayer/generate/client.py` and are imported back under their old names. The `LLMClient` base class with its `complete_json` retry loop STAYS: PatentFlow's pipeline and its mock model are built on it (`docs/DECISIONS.md` entry 18). |
| `llm/openai_compat.py` (129) | OpenAI-compatible HTTP client, schema made safe for the local model's grammar | **MOVED IN PART**, step 12 | `grammar_safe_schema` moved to the engine (it is the fix for a trap written in the CONTRACT: `maxLength` in a schema switches structured output off) and is imported back. The engine has its own `OpenAICompatibleClient`, the one client of D5 for engine code. PatentFlow's class of the same name stays until step 15 moves PatentFlow onto the engine (entry 18). |
| `artsearch/search.py` (269) | Search over the art index: BM25, vectors, both fused | **MOVES** in part, step 11 | Only the reciprocal rank fusion (the `RRF_K = 60` constant and the loop at line 208) as a plain function. `coverage_rerank`, `snippet`, `format_results`, the CPC filters STAY. |
| `artsearch/store.py` (377) | SQLite store of the art-search index | **MOVES** in part, step 10 or 11 | `query_terms`, `STOPWORDS`, `fts_or`, `fts_and` (query text to an FTS5 expression; no patent content in them). `ArtStore` and its schema STAY. |
| `retrieval/index.py` (184) | FTS5 index over patent documents | **WRAPPED**, step 15 | `CorpusIndex` stays as the old path and the baseline. `fts_phrase` and `build_match` are the pattern for the engine's keyword index; if step 10 needs them it moves them. |
| `schemas.py` (343) | PatentFlow's data contracts | **WRAPPED**, step 15 | Stays. A new `patentflow/engine_bridge.py` converts: `PatentDocument` to `Document` (one page; one `Block` per `Passage`, `Block.section` = the passage's section), `Passage` to `Chunk`, `ExtractedFact` to `Claim` + `Evidence` (category, value and unit go into `Claim.attributes`), `Verification` from a checked `Claim`. `SupportStatus` and `CheckResult` have the same values on both sides. |
| `pipeline/orchestrator.py` (450) | The seven-stage research run | **WRAPPED**, step 15 | Stays as the plain baseline. It calls the engine at three points, listed in section 7. |
| `pipeline/review.py` (100) | Human review of facts | **STAYS** | Calls `check_fact` through the old import path, which after step 08 is the engine's code. |
| `pipeline/synthesis.py` (222) | Themes and cited summaries for the patent report | **STAYS** | The idea in `validate_sentences` (a sentence with no citation is dropped) is what `Answer` now enforces for the engine. |
| `storage/db.py` (111) | Run snapshots and event log in SQLite | **STAYS** | A PatentFlow run is not an engine object. Documents and chunks go to the engine's `Store` in step 15. |
| `llm/__init__.py` (35) | Picks a model backend from settings | **STAYS** | Unchanged in step 12. It still builds PatentFlow's own client class (entry 18). |
| `llm/mock.py` (335) | Rule-based fake model for patents | **STAYS** | Full of chemistry and patent wording. Engine tests use a scripted fake (D5). |
| `llm/prompts.py` (209) | Patent prompts and their output schemas | **STAYS** | The pattern (a Pydantic model sent as `json_schema`) is reused in step 12. |
| `providers/st96.py` (163) | Parser for patent XML (WIPO ST.96) | **WRAPPED**, step 09 or 15 | Stays. The engine's "patent XML path" must not import it. Step 09 built the engine's own reader of the same two XML shapes (`prooflayer/ingest/patent_xml.py`); step 15 decides whether PatentFlow sends XML to it or converts its own `PatentDocument`. |
| `providers/uspto_bulk.py` (270) | Parser and local provider for USPTO bulk XML | **STAYS** | |
| `providers/base.py` (31), `http.py` (157), `__init__.py` (48), `offline.py` (53), `pgpub_download.py` (192), `uspto_odp.py` (190) | Patent data sources | **STAY** | Where patents come from is the application's business. |
| `prosecution/fetch.py` (233), `parse.py` (268), `run.py` (153), `__init__.py` (1) | File-wrapper documents of one application | **STAY** | |
| `artsearch/cites.py` (126), `embed_bulk.py` (135), `extract.py` (264), `harvest.py` (212), `openalex.py` (135), `scope.py` (72) | The art-search tool: harvest, embed in bulk on the GPU, citation trails | **STAY** | `embed_bulk.py` uses the same embedding model through torch; the engine uses only the ONNX path. |
| `reports/render.py` (586) | Report export | **STAYS** | |
| `evaluation/metrics.py` (222) | The old checker score (CI change detector) | **STAYS** | EvalBench is the measurement now. |
| `api/main.py` (183), `service.py` (102), `cli.py` (625), `config.py` (75), `logging_setup.py` (16), `__init__.py` (3) | PatentFlow's own API, wiring, commands, settings | **STAY** | The engine gets its own API (step 14). The settings pattern (`pydantic-settings`, one prefix) is copied with prefix `PROOFLAYER_`. |

Not reused, and said plainly: `src/evalbench/llm.py` is a second OpenAI-compatible client.
It stays separate. EvalBench may import a system only inside its adapters folder, and a
harness that shared its model client with the system it measures would be measuring itself
with the system's own tool.

## 7. Where PatentFlow calls the engine (written as the contract for step 15; step 15 is built)

**Status after step 15 (2026-11-26).** All five rows below are built. The switch of the last
two rows exists under the name given here, and a second setting, `PATENTFLOW_ENGINE_LLM`,
switches the model client (row 3). The bridge is `src/patentflow/engine_bridge.py`. On the
engine path a fact is also checked through `RuleVerifier` (the same rules, plus the place of
the quote). Both settings default to `on` since step 15. The measurements and what they do not show:
`docs/prooflayer/PATENTFLOW.md` and `docs/prooflayer/EVAL.md` section 6. The line numbers in
the table are those of the day it was written.

| PatentFlow call today | Engine call after | Switch |
| --- | --- | --- |
| `check_fact(...)` in `pipeline/orchestrator.py:420`, `pipeline/review.py:38` and `:44`, `evaluation/metrics.py:75` | The same function, now living in `prooflayer/verify/` and imported back | None. It is the same code, moved (step 08). Proof required: identical verdicts on the 200 items. |
| `QueryEncoder()` in `artsearch/search.py:196` | The engine's `Embedder` | None. Same model, same code (step 11). Proof required: identical vectors for a fixed list of texts. |
| `OpenAICompatibleClient` built in `llm/__init__.py:20` | The engine's client | NOT DONE in step 12: only the helpers moved (entry 18), and `tests/test_llm.py` passes unchanged. Swapping the class is step 15's, with a recorded run before and after. |
| `CorpusIndex().rank_passages(...)` in `pipeline/orchestrator.py:311` to `:313` (which passages of a document go to the model) | An engine `Retriever` over the document's chunks | Setting `PATENTFLOW_ENGINE_RETRIEVAL`, values `off` (default until measured) and `on`. |
| Passages kept only inside the run snapshot (`storage/db.py`) | Documents and chunks saved in the engine `Store` (SQLite), so citations are spans | The same setting. `RunStore` keeps the run itself. |

The default flips to `on` only if step 15's EvalBench comparison shows the engine path is
not worse. The old path stays selectable either way.

## 8. How it is evaluated (D10)

- Every change that could move quality is run through EvalBench against a named baseline.
  The table goes into `docs/prooflayer/EVAL.md`, losses beside wins.
- The engine is measured through a new adapter, `src/evalbench/adapters/prooflayer.py`
  (step 11). EvalBench never imports the engine anywhere else.
- Every figure says what it was measured against: `expert` (72 labels, limits in
  `docs/evalbench/LABEL-LOG.md`), `by construction` (planted faults), or `provisional AI`.
- How to read a difference between two runs: `docs/evalbench/EXPERIMENTS.md`.

## 9. Non-goals

Things this engine will not do, so nobody has to wonder:

1. **No confidence number from the model.** A model's own "I am 90% sure" is not calibrated
   and is not stored. Doubt is expressed by the support status, the checks and abstaining.
2. **No claim that `supported` means true.** It means the named checker passed it.
3. **No approximate vector index** (HNSW, IVF) until a measured need. Collections here are
   thousands of chunks; exact search over them takes milliseconds.
4. **No user accounts, sign-in or per-user permissions in the engine.** Documents have a
   `collection`. Who may see which collection is ProofLayer Cloud's job (D8).
5. **No background job queue in the engine** (D7 puts it in the Cloud service).
6. **No hosted model, no paid service.** One OpenAI-compatible client, LM Studio on this
   machine by default (D5). Local inference is reported as "$0 in API charges".
7. **No document types beyond PDF, plain text and patent XML** in this build. No Word, no
   HTML, no spreadsheets, no slides.
8. **No handwriting, no formula recognition, no figure understanding.** A figure is a block
   of kind `figure` with a box. OCR is for printed text on pages with no text layer.
9. **No editing of a stored document.** A changed file is a new document.
10. **No multi-language handling.** English text is what was tested.
11. **No fine-tuning of any model.**

## 10. The decisions this spec is built to

CONTRACT decisions D1 to D10, each with where it lands:

| | Decision | Where in the engine |
| --- | --- | --- |
| D1 | `src/prooflayer/` engine, `src/prooflayer_cloud/` service, `cloud/web/` front end, `deploy/` | section 3 |
| D2 | SQLAlchemy 2; SQLite (FTS5, vector blobs) and PostgreSQL 16 with pgvector behind one interface; Alembic | `store/`, the `Store`, `KeywordIndex` and `VectorIndex` interfaces |
| D3 | PyMuPDF for blocks and tables; OCR behind an interface, `rapidocr-onnxruntime` | `ingest/`, `Parser`, `OcrEngine`, `Block.source`, `Table` |
| D4 | The ONNX embedding model PatentFlow uses; BM25; reciprocal rank fusion; optional ONNX reranker | `retrieve/`, `Embedder`, `Retriever`, `Reranker` |
| D5 | One OpenAI-compatible client; Pydantic models as `json_schema`; scripted fake in tests | `generate/`, `Generator` |
| D6 | LangGraph for the workflow; the plain pipeline stays as baseline | `agent/`, `pipeline.py` |
| D7 | Job queue in PostgreSQL | not in the engine (Cloud) |
| D8 | Email and password sign-in, roles | not in the engine (Cloud); the engine offers `collection` |
| D9 | OpenTelemetry traces, JSON logs, latency and cost table | `Usage` on every `Answer`; tracing itself in step 21 |
| D10 | Every quality change through EvalBench against a named baseline | section 8 |

Decisions taken in this step are entries 3 to 6 of `docs/DECISIONS.md`.
