# ProofLayer engine API

The engine over HTTP: put documents in, search them, ask questions, and read answers whose
every statement carries the quote it rests on and the place of that quote in the source.
Code: `src/prooflayer/api/`. Tests: `tests/test_prooflayer_api.py`.

This page is written by `benchmarks/prooflayer/api_doc.py` from the output of
`benchmarks/prooflayer/api_tour.sh`. Every example below is a reply the server gave in one run:
2026-11-26, this machine, the three CC BY sample papers of `data/samples/`, local Qwen 3.5 9B (Q4_K_M) in LM Studio for the two `ask` calls, $0 in API charges. Do not edit the examples by hand; run the two scripts again.

## What it is not

- **No sign-in.** There are no users and no access control. It listens on 127.0.0.1 unless told
  otherwise. Users, roles and "whose document is this" belong to the web service
  (`src/prooflayer_cloud/`), which is not built yet.
- **No job queue.** An upload without `wait` is finished by a background task inside the server
  process. The record of an ingest is kept in memory: after a restart the records are gone (the
  documents are in the database and stay), and an ingest that was running is lost and must be
  sent again. The web service gets a real queue (decision D7).
- **No rate limit**, no limit on the number of pages of a PDF, no cancel for a running question.
- **One process.** Several worker processes would each know only their own ingest records.

## Run it

```
.venv/bin/python -m prooflayer.api          # 127.0.0.1:8640
```

Interactive pages: `/docs` (Swagger UI) and `/redoc`; the machine-readable description is
`/openapi.json`. The two pages load their script from a public CDN, so they need a network.

| Variable | Default | What it does |
|---|---|---|
| `PROOFLAYER_API_HOST`, `PROOFLAYER_API_PORT` | `127.0.0.1`, `8640` | Where it listens |
| `PROOFLAYER_API_DATA_DIR` | `var/prooflayer/api` | Holds `store.sqlite3` and `traces/` |
| `PROOFLAYER_API_DATABASE_URL` | not set | A PostgreSQL URL; replaces the SQLite file |
| `PROOFLAYER_API_MAX_UPLOAD_BYTES` | `26214400` (25 MB) | Largest file accepted |
| `PROOFLAYER_API_REGISTER_ROOT` | not set | The folder `register` may read from; unset = switched off |
| `PROOFLAYER_LLM_BASE_URL`, `_MODEL`, `_API_KEY`, `_TIMEOUT_S`, `_MAX_RETRIES` | LM Studio on this machine | The model server used by `ask` (`docs/prooflayer/GENERATE.md`) |

## The endpoints

| Method and path | What it does |
|---|---|
| `GET /health` | Is the server up, what is installed, the limits |
| `POST /v1/documents` | Upload a file (the raw bytes as the request body) |
| `POST /v1/documents/register` | Ingest a file that is already on the server |
| `GET /v1/ingests`, `GET /v1/ingests/{ingest_id}` | Ingest records, newest first; one record |
| `GET /v1/documents` | List documents, a page at a time |
| `GET /v1/documents/{document_id}` | One document: facts and a line per page |
| `GET /v1/documents/{document_id}/pages/{page_number}` | The blocks and tables of a page |
| `POST /v1/search` | Keyword, vector or hybrid search, optional rerank |
| `POST /v1/ask` | Ask a question with the plain pipeline or the agent |
| `GET /v1/answers/{answer_id}` | A saved answer with its claims and evidence |
| `GET /v1/answers/{answer_id}/trace` | The agent's record of a run |

## Input limits

| What | Limit | When it is broken |
|---|---|---|
| File size | `PROOFLAYER_API_MAX_UPLOAD_BYTES` | 413 `file_too_large`. Checked twice: the `Content-Length` header, then the bytes counted as they arrive (a sender can leave the header out) |
| File type | PDF, XML, UTF-8 text | 415 `unsupported_media_type`. Decided from the first bytes of the file. The file name and the `Content-Type` header are not used |
| Query, question | 1 to 1000 characters | 422 `validation_error` |
| `top_k` | search 1 to 50, ask 1 to 24 | 422 |
| Search `offset` | 0 to 149 | 422 |
| Page size `limit` | 1 to 100, default 20 | 422 |
| Collection name | a letter or digit, then up to 63 of letters, digits, `_`, `.`, `-` | 422 |
| A field the API does not know | none allowed in a JSON body | 422 (a misspelt field is an error, not ignored) |

The limits are also in the reply of `GET /health`.

## Errors

Every reply with a status of 400 or above has this body, and nothing else:

```
{"error": {"code": "...", "message": "...", "details": [...], "request_id": "..."}}
```

`code` is a fixed word for a program to test. `message` is a sentence for a person. `details`
has one entry per bad field for a validation error and is empty otherwise. `request_id` is also
in the `X-Request-ID` response header (send your own `X-Request-ID` and it is kept, if it is at
most 64 letters, digits, `_`, `.` or `-`). An error 500 has the id in the body only, and never
shows a traceback, a path or a query; those go to the server's log.

| Status | Codes |
|---|---|
| 400 | `empty_file`, `path_outside_root` |
| 403 | `register_disabled` |
| 404 | `document_not_found`, `page_not_found`, `ingest_not_found`, `answer_not_found`, `trace_not_found`, `file_not_found`, `not_found` (no such path) |
| 405 | `method_not_allowed` |
| 413 | `file_too_large` |
| 415 | `unsupported_media_type` |
| 422 | `validation_error`, `ingest_failed` (the file was accepted but could not be parsed; only with `wait`) |
| 500 | `internal_error` |
| 503 | `embedder_unavailable`, `reranker_unavailable` (a model file is not installed on the server) |

**An answer that abstains is not an error.** When no passage is found, when no statement
survives checking, or when the model server fails, `POST /v1/ask` returns 200 with
`answer.abstained` true, `abstain_reason` (`no_evidence`, `insufficient_support`,
`out_of_scope`, `model_error`) and `abstain_detail`. A client that wants to treat a model
failure as an outage has to look at `abstain_reason`.

## Worked examples

How to read them: a string longer than 160 characters is cut and says how long it was; a list
shows its first items and then `"...(N more)"`; `"{...}"` stands for an object that was left
out. A character outside ASCII is written as its JSON escape (an en dash in a paper's text
shows as `\u2013`), which is the same string to any JSON reader. Nothing else is changed.

### Health

It reads the database and looks for the model files. It loads no model and does not call the
model server: `llm.contacted` is always false, so `status: ok` does NOT say that `ask` will work.

```
$ curl -s http://127.0.0.1:8640/health
HTTP 200
{
  "status": "ok",
  "version": "0.1.0",
  "store": {
    "backend": "sqlite",
    "counts": {
      "documents": 0,
      "pages": 0,
      "chunks": 0,
      "answers": 0,
      "answer_sources": 0,
      "keyword_entries": 0,
      "vectors": 0
    }
  },
  "embedder": {
    "status": "not_loaded",
    "name": "BAAI/bge-small-en-v1.5",
    "detail": "loads on the first vector search or ingest"
  },
  "reranker": "INSTALLED: cross-encoder/ms-marco-MiniLM-L-6-v2 snapshot 233902d25c44",
  "llm": {
    "base_url": "http://127.0.0.1:1234/v1",
    "model": "qwen/qwen3.5-9b",
    "contacted": false
  },
  "ingests_running": 0,
  "register_enabled": true,
  "limits": {
    "max_upload_bytes": 26214400,
    "query_max_chars": 1000,
    "search_max_top_k": 50,
    "ask_max_top_k": 24,
    "page_size_max": 100,
    "accepted_content": [
      "application/pdf",
      "application/xml",
      "...(1 more)"
    ]
  }
}
```

### Upload a document

The file is the body of the request (`curl --data-binary`), not a form. Without `wait` the
reply comes at once with status 202; the `document_id` is already known because it is made from
the collection and the checksum of the bytes.

```
$ curl -s -X POST --data-binary @data/samples/2503.01022/2503.01022v1.pdf 'http://127.0.0.1:8640/v1/documents?filename=2503.01022v1.pdf'
HTTP 202
{
  "ingest_id": "ing_680b60008ae0454b",
  "status": "queued",
  "document_id": "doc_a3df939192b73450",
  "collection": "default",
  "source_name": "2503.01022v1.pdf",
  "media_type": "application/pdf",
  "size_bytes": 371778,
  "sha256": "7a6b796e99f364345e73eb35cd45607a8f10fb6dd38ceda8da19cc71ae443ba6",
  "pages": null,
  "chunks": null,
  "vectors": null,
  "warnings": [],
  "error": null,
  "created_at": "2026-11-26T12:21:33.477290Z",
  "finished_at": null
}
```

### Ingest status

Asked straight after the upload, the ingest was at `parsing`:

```
$ curl -s http://127.0.0.1:8640/v1/ingests/ing_680b60008ae0454b
HTTP 200
{
  "ingest_id": "ing_680b60008ae0454b",
  "status": "parsing",
  "document_id": "doc_a3df939192b73450",
  "collection": "default",
  "source_name": "2503.01022v1.pdf",
  "media_type": "application/pdf",
  "size_bytes": 371778,
  "sha256": "7a6b796e99f364345e73eb35cd45607a8f10fb6dd38ceda8da19cc71ae443ba6",
  "pages": null,
  "chunks": null,
  "vectors": null,
  "warnings": [],
  "error": null,
  "created_at": "2026-11-26T12:21:33.477290Z",
  "finished_at": null
}
```

Polled once a second until `done`. This 6-page paper became 35 chunks, each
with a vector, 3.0 s after the upload (one run, embedding on the processor; not a
benchmark):

```
$ curl -s http://127.0.0.1:8640/v1/ingests/ing_680b60008ae0454b
HTTP 200
{
  "ingest_id": "ing_680b60008ae0454b",
  "status": "done",
  "document_id": "doc_a3df939192b73450",
  "collection": "default",
  "source_name": "2503.01022v1.pdf",
  "media_type": "application/pdf",
  "size_bytes": 371778,
  "sha256": "7a6b796e99f364345e73eb35cd45607a8f10fb6dd38ceda8da19cc71ae443ba6",
  "pages": 6,
  "chunks": 35,
  "vectors": 35,
  "warnings": [],
  "error": null,
  "created_at": "2026-11-26T12:21:33.477290Z",
  "finished_at": "2026-11-26T12:21:36.446760Z"
}
```

The stages are `queued`, `parsing`, `chunking`, `saving`, `embedding`, then `done` or `failed`
(with `error`). If the embedding model is not installed the ingest still ends `done`, with
`vectors: 0` and a line in `warnings`; the document is then found by keyword search only.

### Register a file that is already on the server

The path is relative to `PROOFLAYER_API_REGISTER_ROOT` and may not leave it. With `wait` the
reply comes when the work is finished, status 201. Here 17.2 MB, 17 pages,
84 chunks, 9.8 s:

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"path": "2409.16657/2409.16657v2.pdf", "collection": "default", "wait": true}' http://127.0.0.1:8640/v1/documents/register
HTTP 201
{
  "ingest_id": "ing_54bba92e49d44135",
  "status": "done",
  "document_id": "doc_1562e71612d30dfc",
  "collection": "default",
  "source_name": "2409.16657v2.pdf",
  "media_type": "application/pdf",
  "size_bytes": 17171241,
  "sha256": "e360e15973640067a8064651ce3ea1149123ca49d2891db8d1eb8c5d595c60e9",
  "pages": 17,
  "chunks": 84,
  "vectors": 84,
  "warnings": [],
  "error": null,
  "created_at": "2026-11-26T12:21:36.626538Z",
  "finished_at": "2026-11-26T12:21:46.416680Z"
}
```

An upload can wait too, and can name a collection and a title:

```
$ curl -s -X POST --data-binary @kiln.txt 'http://127.0.0.1:8640/v1/documents?filename=kiln.txt&collection=lab-notes&title=Kiln%20log&wait=true'
HTTP 201
{
  "ingest_id": "ing_db6e68f94c4f416b",
  "status": "done",
  "document_id": "doc_1cb1f39e567eabbf",
  "collection": "lab-notes",
  "source_name": "kiln.txt",
  "media_type": "text/plain",
  "size_bytes": 136,
  "sha256": "f3938bb661a8abd371d199f2d86084e378b7e744fe1b09a7f2039ac456c39577",
  "pages": 1,
  "chunks": 1,
  "vectors": 1,
  "warnings": [],
  "error": null,
  "created_at": "2026-11-26T12:21:46.434643Z",
  "finished_at": "2026-11-26T12:21:46.459371Z"
}
```

Sending the same bytes to the same collection again gives the same `document_id` and replaces
the document. The same bytes in another collection are another document.

### List ingests

```
$ curl -s 'http://127.0.0.1:8640/v1/ingests?limit=2'
HTTP 200
{
  "items": [
    {
      "ingest_id": "ing_db6e68f94c4f416b",
      "status": "done",
      "document_id": "doc_1cb1f39e567eabbf",
      "collection": "lab-notes",
      "source_name": "kiln.txt",
      "media_type": "text/plain",
      "size_bytes": 136,
      "sha256": "f3938bb661a8abd371d199f2d86084e378b7e744fe1b09a7f2039ac456c39577",
      "pages": 1,
      "chunks": 1,
      "vectors": 1,
      "warnings": [],
      "error": null,
      "created_at": "2026-11-26T12:21:46.434643Z",
      "finished_at": "2026-11-26T12:21:46.459371Z"
    },
    "...(1 more)"
  ],
  "total": 3,
  "limit": 2,
  "offset": 0
}
```

### List documents

`limit` and `offset` page through the list; `total` counts every page together. `collection`
narrows it. (The server reads every summary and then cuts the page out, which is fine for
hundreds of documents and not for a million.)

```
$ curl -s 'http://127.0.0.1:8640/v1/documents?limit=2'
HTTP 200
{
  "items": [
    {
      "document_id": "doc_a3df939192b73450",
      "collection": "default",
      "title": "LLM-Fusion: A Novel Multimodal Fusion Model for",
      "source_name": "2503.01022v1.pdf",
      "media_type": "application/pdf",
      "sha256": "7a6b796e99f364345e73eb35cd45607a8f10fb6dd38ceda8da19cc71ae443ba6",
      "page_count": 6,
      "created_at": "2026-11-26T12:21:35.019081Z"
    },
    {
      "document_id": "doc_1562e71612d30dfc",
      "collection": "default",
      "title": "Post-Transition Metal Sn-Based Chalcogenide Perovskites: A Promising Lead-Free and Transition Metal Alternative for Stable, High-Performance Photovoltaics",
      "source_name": "2409.16657v2.pdf",
      "media_type": "application/pdf",
      "sha256": "e360e15973640067a8064651ce3ea1149123ca49d2891db8d1eb8c5d595c60e9",
      "page_count": 17,
      "created_at": "2026-11-26T12:21:41.966829Z"
    }
  ],
  "total": 3,
  "limit": 2,
  "offset": 0
}
```

```
$ curl -s 'http://127.0.0.1:8640/v1/documents?limit=2&offset=2'
HTTP 200
{
  "items": [
    {
      "document_id": "doc_1cb1f39e567eabbf",
      "collection": "lab-notes",
      "title": "Kiln log",
      "source_name": "kiln.txt",
      "media_type": "text/plain",
      "sha256": "f3938bb661a8abd371d199f2d86084e378b7e744fe1b09a7f2039ac456c39577",
      "page_count": 1,
      "created_at": "2026-11-26T12:21:46.434885Z"
    }
  ],
  "total": 3,
  "limit": 2,
  "offset": 2
}
```

### One document

```
$ curl -s http://127.0.0.1:8640/v1/documents/doc_a3df939192b73450
HTTP 200
{
  "document": {
    "document_id": "doc_a3df939192b73450",
    "collection": "default",
    "title": "LLM-Fusion: A Novel Multimodal Fusion Model for",
    "source_name": "2503.01022v1.pdf",
    "media_type": "application/pdf",
    "sha256": "7a6b796e99f364345e73eb35cd45607a8f10fb6dd38ceda8da19cc71ae443ba6",
    "page_count": 6,
    "created_at": "2026-11-26T12:21:35.019081Z"
  },
  "parser": "pymupdf/1",
  "metadata": {
    "pymupdf_version": "2.2",
    "body_font_size": 10.0,
    "tables": 3,
    "table_candidates_dropped": 0,
    "blocks_cut_side_by_side": 0,
    "table_rows_split": 14,
    "line_end_hyphens_removed": 86,
    "line_end_hyphens_kept": 35,
    "two_column_pages": "1,2,3,4,5",
    "pages_ocr": "",
    "ocr_engine": "",
    "pages_without_text": "",
    "partial": false
  },
  "chunk_count": 35,
  "pages": [
    {
      "page_number": 1,
      "chars": 4544,
      "blocks": 39,
      "tables": 0,
      "width": 612.0,
      "height": 792.0
    },
    {
      "page_number": 2,
      "chars": 6238,
      "blocks": 9,
      "tables": 0,
      "width": 612.0,
      "height": 792.0
    },
    "...(4 more)"
  ]
}
```

### The blocks of a page

Blocks come in reading order. `char_start` and `char_end` are offsets into the page's text;
add `include_text=true` to get that text. `bbox` is in PDF points and is null for a source
without layout. What the parser gets wrong on real papers is listed in
`docs/prooflayer/INGEST-LIMITS.md`.

```
$ curl -s 'http://127.0.0.1:8640/v1/documents/doc_a3df939192b73450/pages/1?limit=3'
HTTP 200
{
  "document_id": "doc_a3df939192b73450",
  "page_number": 1,
  "width": 612.0,
  "height": 792.0,
  "chars": 4544,
  "total": 39,
  "limit": 3,
  "offset": 0,
  "items": [
    {
      "block_id": "blk_074aaf8c3fba6868",
      "page_number": 1,
      "order": 0,
      "kind": "heading",
      "text": "LLM-Fusion: A Novel Multimodal Fusion Model for",
      "char_start": 0,
      "char_end": 47,
      "bbox": {
        "x0": 145.32400512695312,
        "y0": 97.87298583984375,
        "x1": 466.6789855957031,
        "y1": 112.21918487548828
      },
      "source": "native",
      "confidence": null,
      "heading_level": 2,
      "section": null,
      "table_id": null
    },
    "...(2 more)"
  ],
  "tables": [],
  "text": null
}
```

### Search

`mode` is `keyword` (BM25 on SQLite, `ts_rank` on PostgreSQL), `vector` (the embedding model)
or `hybrid` (both lists merged by rank; the default). A score means something only beside
`retriever`: the three are on different scales. `rank` is the place in the whole search, so the
second page starts at rank `offset + 1`.

By words:

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"query": "band gap of lead-free chalcogenide perovskites", "mode": "keyword", "top_k": 2}' http://127.0.0.1:8640/v1/search
HTTP 200
{
  "query": "band gap of lead-free chalcogenide perovskites",
  "mode": "keyword",
  "retriever": "keyword",
  "reranked": false,
  "limit": 2,
  "offset": 0,
  "has_more": true,
  "items": [
    {
      "rank": 1,
      "score": 6.144155489966382,
      "retriever": "keyword",
      "component_scores": {
        "keyword": 6.144155489966382
      },
      "chunk_id": "chk_a5bfe319b42cf83f",
      "document_id": "doc_1562e71612d30dfc",
      "ordinal": 37,
      "kind": "text",
      "heading_path": [
        "and Transition Metal Alternative for Stable, High-Performance Photovoltaics",
        "...(1 more)"
      ],
      "text": "e) and hole (m\u2217\n\u22022E(k)/\u2202k2\ufffd\u22121 (for details, see the Supplemental Material). From Table III, it is observed that m\u2217\nh < 1.5 for all the cases, indicating high ca...(cut; 791 characters)",
      "spans": [
        {
          "document_id": "doc_1562e71612d30dfc",
          "page_number": 7,
          "char_start": 1870,
          "char_end": 1885,
          "bbox": {
            "x0": 486.44683837890625,
            "y0": 641.1363525390625,
            "x1": 557.1375122070312,
            "y1": 654.279541015625
          }
        },
        "...(6 more)"
      ]
    },
    "...(1 more)"
  ]
}
```

By meaning:

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"query": "band gap of lead-free chalcogenide perovskites", "mode": "vector", "top_k": 2}' http://127.0.0.1:8640/v1/search
HTTP 200
{
  "query": "band gap of lead-free chalcogenide perovskites",
  "mode": "vector",
  "retriever": "vector",
  "reranked": false,
  "limit": 2,
  "offset": 0,
  "has_more": true,
  "items": [
    {
      "rank": 1,
      "score": 0.8185571432113647,
      "retriever": "vector",
      "component_scores": {
        "vector": 0.8185571432113647
      },
      "chunk_id": "chk_f2aa2c55908967b8",
      "document_id": "doc_1562e71612d30dfc",
      "ordinal": 1,
      "kind": "text",
      "heading_path": [
        "and Transition Metal Alternative for Stable, High-Performance Photovoltaics"
      ],
      "text": "Greater Noida, Gautam Buddha Nagar, Uttar Pradesh 201314, India.\nChalcogenide perovskites (CPs) have emerged as promising materials for optoelectronic applicati...(cut; 1193 characters)",
      "spans": [
        {
          "document_id": "doc_1562e71612d30dfc",
          "page_number": 1,
          "char_start": 299,
          "char_end": 363,
          "bbox": {
            "x0": 195.11102294921875,
            "y0": 103.35958862304688,
            "x1": 421.0464782714844,
            "y1": 133.24798583984375
          }
        },
        "...(1 more)"
      ]
    },
    "...(1 more)"
  ]
}
```

Both, second page (`offset: 2`); `component_scores` shows what each retriever gave:

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"query": "band gap of lead-free chalcogenide perovskites", "mode": "hybrid", "top_k": 2, "offset": 2}' http://127.0.0.1:8640/v1/search
HTTP 200
{
  "query": "band gap of lead-free chalcogenide perovskites",
  "mode": "hybrid",
  "retriever": "hybrid",
  "reranked": false,
  "limit": 2,
  "offset": 2,
  "has_more": true,
  "items": [
    {
      "rank": 3,
      "score": 0.030158730158730156,
      "retriever": "hybrid",
      "component_scores": {
        "keyword": 0.015873015873015872,
        "vector": 0.014285714285714285
      },
      "chunk_id": "chk_ac7877af2582d175",
      "document_id": "doc_1562e71612d30dfc",
      "ordinal": 36,
      "kind": "text",
      "heading_path": [
        "and Transition Metal Alternative for Stable, High-Performance Photovoltaics",
        "...(1 more)"
      ],
      "text": "(from the covalent overlap of orbitals) and \u03c0\u2212bonding (to a lesser extent, from d-orbital interactions), leading to strong covalent interactions.\nAt the same ti...(cut; 900 characters)",
      "spans": [
        {
          "document_id": "doc_1562e71612d30dfc",
          "page_number": 7,
          "char_start": 1081,
          "char_end": 1226,
          "bbox": {
            "x0": 53.99984359741211,
            "y0": 481.4009094238281,
            "x1": 562.3711547851562,
            "y1": 605.9335327148438
          }
        },
        "...(5 more)"
      ]
    },
    "...(1 more)"
  ]
}
```

Both, reranked, inside one collection. `rerank` is off unless asked for. On the 12 benchmark
questions the reranker leaned to a loss (`docs/prooflayer/EVAL.md` section 3, provisional AI
grades), so there is no measured reason to switch it on:

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"query": "band gap of lead-free chalcogenide perovskites", "mode": "hybrid", "rerank": true, "top_k": 2, "collection": "default"}' http://127.0.0.1:8640/v1/search
HTTP 200
{
  "query": "band gap of lead-free chalcogenide perovskites",
  "mode": "hybrid",
  "retriever": "hybrid+rerank",
  "reranked": true,
  "limit": 2,
  "offset": 0,
  "has_more": true,
  "items": [
    {
      "rank": 1,
      "score": 3.490929126739502,
      "retriever": "hybrid+rerank",
      "component_scores": {
        "keyword": 0.014084507042253521,
        "vector": 0.01639344262295082,
        "first:hybrid": 0.03047794966520434,
        "rerank:cross-encoder/ms-marco-MiniLM-L-6-v2@233902d25c44:onnx": 3.490929126739502
      },
      "chunk_id": "chk_f2aa2c55908967b8",
      "document_id": "doc_1562e71612d30dfc",
      "ordinal": 1,
      "kind": "text",
      "heading_path": [
        "and Transition Metal Alternative for Stable, High-Performance Photovoltaics"
      ],
      "text": "Greater Noida, Gautam Buddha Nagar, Uttar Pradesh 201314, India.\nChalcogenide perovskites (CPs) have emerged as promising materials for optoelectronic applicati...(cut; 1193 characters)",
      "spans": [
        {
          "document_id": "doc_1562e71612d30dfc",
          "page_number": 1,
          "char_start": 299,
          "char_end": 363,
          "bbox": {
            "x0": 195.11102294921875,
            "y0": 103.35958862304688,
            "x1": 421.0464782714844,
            "y1": 133.24798583984375
          }
        },
        "...(1 more)"
      ]
    },
    "...(1 more)"
  ]
}
```

### Ask, plain pipeline

One retrieval, one model call, then each statement's quote is checked against the source by
the rule checker. `claims` passed (`supported`, or `partial` and marked), `dropped` did not and
are kept so it can be seen what was withheld and why. In this run: 3.679 s, 1 model call(s), 2,033 prompt tokens; 3 statement(s) kept (of those shown: 3 supported), 2 dropped.

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"question": "Which data modalities does LLM-Fusion combine?", "document_ids": ["doc_a3df939192b73450"]}' http://127.0.0.1:8640/v1/ask
HTTP 200
{
  "answer": {
    "schema_version": 1,
    "answer_id": "ans_527bba2c4a43e03e",
    "question": "Which data modalities does LLM-Fusion combine?",
    "text": "LLM-Fusion can work with M modalities where the encoders for each of the M modalities can be of any architecture. [1] LLM-Fusion leverages the LLM's ability to ...(cut; 338 characters)",
    "claims": [
      {
        "claim_id": "clm_e875ab402052648e",
        "statement": "LLM-Fusion can work with M modalities where the encoders for each of the M modalities can be of any architecture.",
        "evidence": [
          {
            "chunk_id": "chk_9d0c6ae43c4d6508",
            "document_id": "doc_a3df939192b73450",
            "quote": "LLM-Fusion Our LLM-Fusion model can work with M modalities. The encoders for the each of the M modalities can be of any architecture.",
            "spans": [
              {
                "document_id": "doc_a3df939192b73450",
                "page_number": 2,
                "char_start": 4692,
                "char_end": 4825,
                "bbox": {
                  "x0": 319.4999694824219,
                  "y0": 395.6954040527344,
                  "x1": 558.0047607421875,
                  "y1": 583.8582763671875
                }
              }
            ]
          }
        ],
        "support": "supported",
        "checks": [
          {
            "name": "citation_exists",
            "passed": true,
            "detail": "chk_9d0c6ae43c4d6508"
          },
          "...(6 more)"
        ],
        "warnings": [],
        "verifier": "rules/4",
        "attributes": {
          "passage": 4
        }
      },
      "...(2 more)"
    ],
    "dropped": [
      {
        "claim_id": "clm_1a6f580591a4d644",
        "statement": "LLM-Fusion combines multiple modalities into a fixed-length, unified representation.",
        "evidence": [
          {
            "chunk_id": "chk_4956f5d301248523",
            "document_id": "doc_a3df939192b73450",
            "quote": "Our approach employs an LLM-based fusion model that efficiently scales with additional modalities, providing fixed-size, information-dense representations of mu...(cut; 176 characters)",
            "spans": []
          }
        ],
        "support": "unsupported",
        "checks": [
          {
            "name": "citation_exists",
            "passed": true,
            "detail": "chk_4956f5d301248523"
          },
          "...(6 more)"
        ],
        "warnings": [],
        "verifier": "rules/4",
        "attributes": {
          "passage": 3
        }
      },
      "...(1 more)"
    ],
    "support": "supported",
    "abstained": false,
    "abstain_reason": null,
    "abstain_detail": "",
    "retrieved": [],
    "warnings": [],
    "usage": {
      "model": "qwen/qwen3.5-9b",
      "model_calls": 1,
      "prompt_tokens": 2033,
      "completion_tokens": 420,
      "latency_s": 3.6435290810186416
    },
    "created_at": "2026-11-26T12:21:51.768192Z"
  },
  "trace_available": false,
  "workflow": "pipeline",
  "elapsed_s": 3.679
}
```

### Read a saved answer

Every answer is saved. The same question over the same passages gives the same `answer_id`
and replaces the saved one. `include_retrieved=true` adds every passage the model was shown.

```
$ curl -s http://127.0.0.1:8640/v1/answers/ans_527bba2c4a43e03e
HTTP 200
{
  "answer": {
    "schema_version": 1,
    "answer_id": "ans_527bba2c4a43e03e",
    "question": "Which data modalities does LLM-Fusion combine?",
    "text": "LLM-Fusion can work with M modalities where the encoders for each of the M modalities can be of any architecture. [1] LLM-Fusion leverages the LLM's ability to ...(cut; 338 characters)",
    "claims": [
      "{...}",
      "...(2 more)"
    ],
    "dropped": [
      "{...}",
      "...(1 more)"
    ],
    "support": "supported",
    "abstained": false,
    "abstain_reason": null,
    "abstain_detail": "",
    "retrieved": [],
    "warnings": [],
    "usage": {
      "model": "qwen/qwen3.5-9b",
      "model_calls": 1,
      "prompt_tokens": 2033,
      "completion_tokens": 420,
      "latency_s": 3.6435290810186416
    },
    "created_at": "2026-11-26T12:21:51.768192Z"
  },
  "trace_available": false
}
```

### Ask, agent

The agent plans extra queries and, when a statement fails checking, rewrites the query and
reads further passages (`docs/prooflayer/AGENT.md`). The request waits for all of it. In this
run: 16.99 s, 7 model call(s), 10,854 prompt tokens; 8 statement(s) kept (of those shown: 2 partial), 5 dropped.

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"question": "What band gaps are reported for the Sn-based chalcogenide perovskites?", "workflow": "agent", "collection": "default"}' http://127.0.0.1:8640/v1/ask
HTTP 200
{
  "answer": {
    "schema_version": 1,
    "answer_id": "ans_0b5f71e4141ff12b",
    "question": "What band gaps are reported for the Sn-based chalcogenide perovskites?",
    "text": "The study reports lower direct G0W0 bandgaps for distorted Sn-based chalcogenide perovskites in the range of 0.79\u20131.50 eV. [1] (only partly supported by the quo...(cut; 1241 characters)",
    "claims": [
      "{...}",
      "...(7 more)"
    ],
    "dropped": [
      "{...}",
      "...(4 more)"
    ],
    "support": "partial",
    "abstained": false,
    "abstain_reason": null,
    "abstain_detail": "",
    "retrieved": [],
    "warnings": [],
    "usage": {
      "model": "qwen/qwen3.5-9b",
      "model_calls": 7,
      "prompt_tokens": 10854,
      "completion_tokens": 1859,
      "latency_s": 16.877275818726048
    },
    "created_at": "2026-11-26T12:22:08.773020Z"
  },
  "trace_available": true,
  "workflow": "agent",
  "elapsed_s": 16.99
}
```

### The agent's trace

Only an answer made with `workflow: agent` has one. This run took 16 steps in
3 round(s). The trace is a file under `traces/` in the data folder, and
`prooflayer.agent.replay` can run it again without a model.

```
$ curl -s http://127.0.0.1:8640/v1/answers/ans_0b5f71e4141ff12b/trace
HTTP 200
{
  "trace_version": 1,
  "question": "What band gaps are reported for the Sn-based chalcogenide perovskites?",
  "settings": {
    "top_k": 8,
    "max_extra_rounds": 2,
    "keep_partial": true,
    "collection": "default",
    "retriever": "hybrid",
    "generator": "quote-generator/answer/1:qwen/qwen3.5-9b",
    "verifier": "rules/4",
    "planner": "query-planner/plan/1:qwen/qwen3.5-9b"
  },
  "plan_reply": [
    "Sn-based chalcogenide perovskite band gap"
  ],
  "rewrite_replies": [
    "Sn-based chalcogenide perovskite band gap value eV",
    "BaSnS3 BaSnSe3 band gap HSE06 G0W0@PBE"
  ],
  "rounds": [
    {
      "round": 0,
      "batches": [
        "{...}",
        "{...}"
      ]
    },
    {
      "round": 1,
      "batches": [
        "{...}"
      ]
    },
    "...(1 more)"
  ],
  "transitions": [
    {
      "step": 0,
      "node": "plan",
      "round": 0,
      "next": "retrieve",
      "summary": "the planner wrote 1 search queries",
      "elapsed_s": 0.43268571607768536,
      "data": "{...}"
    },
    {
      "step": 1,
      "node": "retrieve",
      "round": 0,
      "next": "extract",
      "summary": "2 queries brought 16 chunks not read before",
      "elapsed_s": 0.036957933101803064,
      "data": "{...}"
    },
    "...(14 more)"
  ],
  "answer_id": "ans_0b5f71e4141ff12b"
}
```

### A question no document covers

Status 200, an abstention, and the model was not asked:

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"question": "What is the boiling point of tungsten?", "collection": "nothing-here"}' http://127.0.0.1:8640/v1/ask
HTTP 200
{
  "answer": {
    "schema_version": 1,
    "answer_id": "ans_d4049fdf55cfb213",
    "question": "What is the boiling point of tungsten?",
    "text": "",
    "claims": [],
    "dropped": [],
    "support": "unsupported",
    "abstained": true,
    "abstain_reason": "no_evidence",
    "abstain_detail": "retrieval found no passage, so the model was not asked",
    "retrieved": [],
    "warnings": [],
    "usage": null,
    "created_at": "2026-11-26T12:22:08.829357Z"
  },
  "trace_available": false,
  "workflow": "pipeline",
  "elapsed_s": 0.021
}
```

### Errors

An image that calls itself a PDF, in its name and in the header:

```
$ curl -s -X POST -H 'Content-Type: application/pdf' --data-binary @image.bin 'http://127.0.0.1:8640/v1/documents?filename=paper.pdf&wait=true'
HTTP 415
{
  "error": {
    "code": "unsupported_media_type",
    "message": "The file looks like a PNG image. Accepted: PDF, XML, UTF-8 text.",
    "details": [],
    "request_id": "9a7a5003e22c474e815a1c5fc60b6a2f"
  }
}
```

A file one byte over the size limit:

```
$ curl -s -X POST --data-binary @big.bin http://127.0.0.1:8640/v1/documents
HTTP 413
{
  "error": {
    "code": "file_too_large",
    "message": "The file is larger than the limit of 26214400 bytes.",
    "details": [],
    "request_id": "9adf8ca2b6e240bba6a9d8ba4d2a3d0d"
  }
}
```

Two bad fields at once, one of them unknown:

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"query": "kiln", "top_k": 500, "mood": "hopeful"}' http://127.0.0.1:8640/v1/search
HTTP 422
{
  "error": {
    "code": "validation_error",
    "message": "The request is not valid.",
    "details": [
      {
        "field": "body.top_k",
        "problem": "Input should be less than or equal to 50"
      },
      {
        "field": "body.mood",
        "problem": "Extra inputs are not permitted"
      }
    ],
    "request_id": "15ae172b78c540cd9d35a337bf9c54dd"
  }
}
```

```
$ curl -s http://127.0.0.1:8640/v1/documents/doc_0000000000000000
HTTP 404
{
  "error": {
    "code": "document_not_found",
    "message": "There is no document with the id 'doc_0000000000000000'.",
    "details": [],
    "request_id": "8beaeef9409f41c786bf31890fde4450"
  }
}
```

```
$ curl -s -X POST -H 'Content-Type: application/json' -d '{"path": "../../pyproject.toml"}' http://127.0.0.1:8640/v1/documents/register
HTTP 400
{
  "error": {
    "code": "path_outside_root",
    "message": "The path leaves the register folder.",
    "details": [],
    "request_id": "fbee686a995646b8b19af4ae59d992a9"
  }
}
```

## What this run shows and what it does not

- It shows that each endpoint answered with the documented shape and status on one machine,
  once. The times are single observations, not measurements of speed.
- The two answers were judged by NOBODY. `supported` is the rule checker's verdict that the
  quote is in the source and backs the statement by its rules; that checker agrees with the
  expert labels on 47 of 72 items (`docs/prooflayer/VERIFY.md`, with its limits). Whether an
  answer is complete or even useful is not checked by anything here.
- How well search and answering do on a benchmark is in `docs/prooflayer/EVAL.md`
  (provisional figures only). The API adds nothing to those figures and takes nothing away:
  it calls the same functions.

## Not run, not built

- `PROOFLAYER_API_DATABASE_URL` was not used in the live run. The tests do run the API on a
  PostgreSQL store handed in directly (`test_the_api_on_both_back_ends`).
- XML upload was not part of the live run (the patent XML parser has its own tests).
- No load test, no two uploads at the same moment, no client that hangs up mid-upload.
- No delete endpoint, no list of answers, no streaming of an answer while it is written.
- The 503 replies for a missing model are tested by pretending the model is missing; on this
  machine both models are installed.

## How it is tested

`tests/test_prooflayer_api.py` calls the application through FastAPI's test client with a
SQLite file in a temporary folder, a stand-in embedder and a scripted model. No test needs a
model, a key or a network. It covers each endpoint, each limit above, each error code except
`internal_error`'s log line, both ways of ingesting, both workflows, and that every route's
errors are documented with the one error body.
