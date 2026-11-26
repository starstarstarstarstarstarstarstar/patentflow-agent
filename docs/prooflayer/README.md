# ProofLayer: the document engine

ProofLayer reads documents, cuts them into chunks that remember where they came from, searches
them, and answers questions with statements that each carry a quote. Code then checks every
quote against the chunk it cites. A statement whose quote is not there does not reach the
answer.

It is a Python package, `src/prooflayer/`, that imports neither PatentFlow nor EvalBench (a
test holds that). The plan of record is [SPEC.md](SPEC.md). Back to the
[front page](../../README.md); the diagrams are in [ARCHITECTURE.md](../ARCHITECTURE.md).

## What it shows

- **Each stage is an interface** (11 in `interfaces.py`) with a stand-in for tests, so the whole
  engine is tested with no model, no key and no graphics card.
- **The model proposes, code decides.** The generator returns claims with quotes as a Pydantic
  model sent to the model server as a JSON schema. `RuleVerifier` then checks each quote alone.
- **Every change that could move quality was run through EvalBench** against a named baseline,
  and the table went into [EVAL.md](EVAL.md) whether it was a win or a loss. Two of the seven
  sections are losses.

## The parts

| Part | Code | What it does | Read before saying it works |
|---|---|---|---|
| Ingest | `ingest/` | PDF to blocks in reading order with page and box (PyMuPDF), tables as cells, OCR for a page with no text; plain text; patent XML | [INGEST-LIMITS.md](INGEST-LIMITS.md) |
| Chunk | `chunk/` | By heading and paragraph, size limit 1200 characters, overlap 150, a table is its own chunk | [CHUNKING.md](CHUNKING.md) |
| Store | `store/` | SQLite (FTS5, vectors as bytes) or PostgreSQL (full text, pgvector with HNSW), one interface, Alembic migrations | [STORE.md](STORE.md) |
| Retrieve | `retrieve/` | Embedder (bge-small, ONNX, on the processor), keyword, vector, hybrid by reciprocal rank fusion, an optional reranker that is off | [RETRIEVAL.md](RETRIEVAL.md) |
| Generate | `generate/` | One OpenAI-compatible client with timeout and retry; claims with quotes as structured output | [GENERATE.md](GENERATE.md) |
| Verify | `verify/` | The rule-based checker (rules version 5); an optional model judge that can only downgrade and is off | [VERIFY.md](VERIFY.md) |
| Pipeline | `pipeline.py` | `answer_question(...)`: retrieve, draft, check, keep or drop, or abstain with a reason | [GENERATE.md](GENERATE.md) |
| Agent | `agent/` | A LangGraph graph around the same parts: plan, retrieve, extract, verify, decide, rewrite, at most 2 extra rounds; every step in a trace that replays with no model | [AGENT.md](AGENT.md) |
| API | `api/` | FastAPI, 12 routes, no sign-in, 127.0.0.1:8640 | [API.md](API.md) |
| Tracing | `tracing.py` | Spans through the OpenTelemetry API; a span never holds the question, the prompt or the reply | [../cloud/OBSERVABILITY.md](../cloud/OBSERVABILITY.md) |

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev,prooflayer,cloud]"
.venv/bin/python -I benchmarks/prooflayer/fetch_embedder.py     # once: the embedding model, 133 MB
.venv/bin/python -m prooflayer.api                               # 127.0.0.1:8640, pages at /docs
```

```bash
curl -s -X POST --data-binary @cloud/web/e2e/fixtures/sample.pdf \
     'http://127.0.0.1:8640/v1/documents?filename=sample.pdf&wait=true'
curl -s -X POST -H 'Content-Type: application/json' \
     -d '{"query": "how hot was the oven", "mode": "hybrid", "top_k": 1}' http://127.0.0.1:8640/v1/search
```

Run as written on 2026-11-26 in a clean clone with an empty home folder: the upload answered
`"pages":2,"chunks":2,"vectors":2` and the search returned the passage with `page_number`,
`char_start`, `char_end` and a `bbox`.

The engine never downloads a model by itself. Without the fetch line an upload still works and
says `no vectors were made`, keyword search works, and vector or hybrid search answers with the
error `embedder_unavailable`. That was seen in the same clean clone.

To ask a question (`POST /v1/ask`) set `PROOFLAYER_LLM_BASE_URL` and `PROOFLAYER_LLM_MODEL` to a
server that speaks the OpenAI chat API. [API.md](API.md) is generated from one real run of
25 calls and shows each reply as it came back.

In Python:

```python
from prooflayer.pipeline import answer_question
answer = answer_question("What band gaps are reported?", retriever=retriever, generator=generator, verifier=verifier)
for claim in answer.claims:          # only claims whose quote was found in the cited chunk
    print(claim.statement, claim.evidence[0].quote)
print(answer.dropped)                # the rest, each with the reason
```

## What was measured

All of it is in [EVAL.md](EVAL.md), with the commands to repeat it. In short:

| Question | Result | Measured against |
|---|---|---|
| Did moving the checker into the engine change a verdict? | No: the same on 200 of 200 items | the old code path |
| Engine retrievers against PatentFlow's three, mean pooled Recall@10, 12 questions | PatentFlow 0.858, 0.775, 0.833; engine keyword 0.818, vector 0.877, hybrid 0.897, hybrid with reranker 0.845, keyword on PostgreSQL 0.778. Only hybrid against engine keyword is outside the noise, one of six looks. The reranker leans to a loss and stays off | provisional AI: an uncalibrated model judge, AI-written unreviewed questions |
| Engine plain pipeline against PatentFlow's pipeline, required facts matched of 50, 3 repeats | PatentFlow 15, engine 5. **A loss on recall.** 77 s against 2,009 s; 63 claims reported against 1,110 | provisional AI: a rule-based matcher nobody audited |
| Would more chunks fix it? | No. 24 chunks instead of 8: still 5 of 50 | same |
| Agent against plain pipeline | 9 against 5 of 50, for 69 model calls against 12 and 263 s against 77 s. Better on 3 of 12 questions, the same on 9 (sign test p = 0.25): not shown to hold beyond these questions | same |
| PatentFlow on the engine against PatentFlow before | 7 of 17 required facts in every arm (4 questions, 1 repeat). Not shown better | same |
| The checker on scientific papers, rules version 4 | clean passed 125 of 125; planted faults rejected 79 of 125. Number 24 of 24, negation 30 of 30, added condition 25 of 30, **unit 0 of 13, name 0 of 28** | by construction |
| The same with rules version 5, on the papers the rule was not shaped on, scored once | clean passed 58 of 58; unit 6 of 6, name 12 of 12, number 12 of 12, negation 14 of 14, added condition 10 of 14 | by construction; one script planted the faults of both halves |

## What it cannot do

The full list with the reasons is in [LIMITATIONS.md](../LIMITATIONS.md). The ones that matter
most for the engine:

- **The checker still lets some one-word swaps through in a long sentence.** It accepts a
  statement when 8 in 10 of its words are in the quote. Rules version 5 (2026-11-26) rejects a
  swapped name written with capitals or digits and a swapped word after a number, shown by
  construction on held-out papers ([CHECKER-V5.md](../evalbench/CHECKER-V5.md)). An ordinary
  word swapped for another ("silicon" for "germanium") still passes, and nothing is known
  about real model output: one script planted every fault the rule was scored on.
- **There is no accuracy figure for the PDF parser.** Three papers were parsed and read by an
  AI. Tables come out with merged rows, formulas in fragments, page headers inside sentences.
- **OCR was run on one made page.** No real scan.
- **The answer pipeline finds few facts.** 5 of 50 on provisional figures.
- **PostgreSQL keyword ranking is `ts_rank`, not BM25.** Approximate vector search (HNSW) was
  never compared with exact search. Chunk size and overlap were never compared.
- **PyMuPDF is under the AGPL or a paid licence** ([DECISIONS.md](../DECISIONS.md), entry 9).
- **The parser runs with the rights of the process that calls it.** No sandbox.

## Debugging notes

Every meaningful bug met while building the engine is written up in
[DEBUGGING-NOTES.md](DEBUGGING-NOTES.md): the cause in plain words, the file and line, how it
was reproduced, the failing test, the fix, and one exercise.
