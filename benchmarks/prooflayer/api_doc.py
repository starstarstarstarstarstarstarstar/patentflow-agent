"""Writes docs/prooflayer/API.md from the output of `api_tour.sh`.

Why a script and not a hand-written page: every example in the page is a reply the server
really gave. Typing them in by hand is how a page comes to show a field the server no longer
sends. Usage:

    bash benchmarks/prooflayer/api_tour.sh > tour.log
    python -I benchmarks/prooflayer/api_doc.py tour.log "what the run was made with" > docs/prooflayer/API.md

The replies are shortened a second time here (the tour already cut long strings and lists),
because an answer with its evidence is some hundred lines. Every cut leaves a marker that says
how much is missing; nothing is reworded.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MORE = re.compile(r"\.\.\.\((\d+) more\)")


def length(items: list) -> int:
    """How long a list was before the tour cut it (its last item may be a "...(N more)")."""
    if items and isinstance(items[-1], str) and (found := MORE.fullmatch(items[-1])):
        return len(items) - 1 + int(found.group(1))
    return len(items)


def prune(node, max_list: int, max_depth: int, depth: int = 0):
    """The same data with lists cut to `max_list` items and nothing deeper than `max_depth`."""
    if isinstance(node, dict):
        if depth >= max_depth:
            return "{...}"
        return {key: prune(value, max_list, max_depth, depth + 1) for key, value in node.items()}
    if isinstance(node, list):
        real = [item for item in node if not (isinstance(item, str) and MORE.fullmatch(item))]
        kept = [prune(item, max_list, max_depth, depth + 1) for item in real[:max_list]]
        missing = length(node) - len(kept)
        return [*kept, f"...({missing} more)"] if missing else kept
    return node


def read_tour(text: str) -> dict[str, dict]:
    """The log as {title: {"command", "status", "body"}}."""
    found: dict[str, dict] = {}
    for part in re.split(r"^### ", text, flags=re.MULTILINE)[1:]:
        lines = part.split("\n")
        title, command, status = lines[0].strip(), lines[1][2:], int(lines[2].split()[1])
        raw = "\n".join(lines[3:]).split("\n## ")[0].strip()
        # The tour made its small files in a temporary folder; the folder's name says nothing.
        command = re.sub(r"@/tmp/tmp\.\w+/", "@", command)
        found[title] = {"command": command, "status": status, "body": json.loads(raw)}
    return found


def main() -> None:
    tour = read_tour(Path(sys.argv[1]).read_text(encoding="utf-8"))
    made_with = sys.argv[2]
    by_start = {title.split(" (")[0]: title for title in tour}

    def example(title: str, max_list: int = 2, max_depth: int = 9) -> str:
        entry = tour[by_start.get(title, title)]
        # json.dumps writes a character outside ASCII as an escape (an en dash from a paper
        # becomes \\u2013). It is the same string to any JSON reader, and the docs of this
        # project may not hold long dashes (`tests/test_prooflayer_docs.py` checks that).
        body = json.dumps(prune(entry["body"], max_list, max_depth), indent=2)
        return f"```\n$ {entry['command']}\nHTTP {entry['status']}\n{body}\n```"

    def body(title: str) -> dict:
        return tour[by_start.get(title, title)]["body"]

    first, pdf = body("ingest status (asked at once)"), body("ingest status")
    registered = body("register a file that is on the server, and wait")
    plain, agent = body("ask, plain pipeline"), body("ask, agent")
    trace = body("the agent's trace")

    def seconds(status: dict) -> str:
        from datetime import datetime

        took = datetime.fromisoformat(status["finished_at"]) - datetime.fromisoformat(
            status["created_at"]
        )
        return f"{took.total_seconds():.1f}"

    def cost(reply: dict) -> str:
        answer, usage = reply["answer"], reply["answer"]["usage"]
        kinds = [claim["support"] for claim in answer["claims"] if isinstance(claim, dict)]
        shown = ", ".join(f"{kinds.count(k)} {k}" for k in dict.fromkeys(kinds))
        return (
            f"{reply['elapsed_s']} s, {usage['model_calls']} model call(s), "
            f"{usage['prompt_tokens']:,} prompt tokens; {length(answer['claims'])} statement(s) "
            f"kept (of those shown: {shown}), {length(answer['dropped'])} dropped"
        )

    print(
        PAGE.format(
            made_with=made_with,
            first_status=first["status"],
            pdf_pages=pdf["pages"],
            pdf_chunks=pdf["chunks"],
            pdf_seconds=seconds(pdf),
            registered_pages=registered["pages"],
            registered_chunks=registered["chunks"],
            registered_seconds=seconds(registered),
            registered_mb=f"{registered['size_bytes'] / 1e6:.1f}",
            plain_cost=cost(plain),
            agent_cost=cost(agent),
            trace_steps=length(trace["transitions"]),
            trace_rounds=length(trace["rounds"]),
            health=example("health"),
            upload=example("upload a PDF, do not wait"),
            status_first=example("ingest status (asked at once)"),
            status_done=example("ingest status"),
            register=example("register a file that is on the server, and wait"),
            upload_text=example("upload a text file into another collection, and wait"),
            ingests=example("list ingests", max_list=1),
            documents=example("list documents, first page of 2"),
            documents_2=example("list documents, second page"),
            document=example("one document"),
            page=example("the blocks of page 1", max_list=1),
            search_words=example("search by words", max_list=1),
            search_meaning=example("search by meaning", max_list=1),
            search_both=example("search by both, second page", max_list=1),
            search_rerank=example("search by both, reranked, one collection", max_list=1),
            ask=example("ask, plain pipeline", max_list=1),
            answer=example("read the saved answer", max_list=1, max_depth=3),
            ask_agent=example("ask, agent", max_list=1, max_depth=3),
            trace=example("the agent's trace", max_list=2, max_depth=3),
            abstain=example("ask about something no document covers"),
            e_type=example("an image named like a PDF"),
            e_size=example("a file one byte over the limit"),
            e_field=example("a field that fails validation"),
            e_missing=example("a document that is not there"),
            e_path=example("a path that leaves the register folder"),
        ),
        end="",
    )


PAGE = """# ProofLayer engine API

The engine over HTTP: put documents in, search them, ask questions, and read answers whose
every statement carries the quote it rests on and the place of that quote in the source.
Code: `src/prooflayer/api/`. Tests: `tests/test_prooflayer_api.py`.

This page is written by `benchmarks/prooflayer/api_doc.py` from the output of
`benchmarks/prooflayer/api_tour.sh`. Every example below is a reply the server gave in one run:
{made_with}. Do not edit the examples by hand; run the two scripts again.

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
| `GET /v1/ingests`, `GET /v1/ingests/{{ingest_id}}` | Ingest records, newest first; one record |
| `GET /v1/documents` | List documents, a page at a time |
| `GET /v1/documents/{{document_id}}` | One document: facts and a line per page |
| `GET /v1/documents/{{document_id}}/pages/{{page_number}}` | The blocks and tables of a page |
| `POST /v1/search` | Keyword, vector or hybrid search, optional rerank |
| `POST /v1/ask` | Ask a question with the plain pipeline or the agent |
| `GET /v1/answers/{{answer_id}}` | A saved answer with its claims and evidence |
| `GET /v1/answers/{{answer_id}}/trace` | The agent's record of a run |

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
{{"error": {{"code": "...", "message": "...", "details": [...], "request_id": "..."}}}}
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
shows its first items and then `"...(N more)"`; `"{{...}}"` stands for an object that was left
out. A character outside ASCII is written as its JSON escape (an en dash in a paper's text
shows as `\\u2013`), which is the same string to any JSON reader. Nothing else is changed.

### Health

It reads the database and looks for the model files. It loads no model and does not call the
model server: `llm.contacted` is always false, so `status: ok` does NOT say that `ask` will work.

{health}

### Upload a document

The file is the body of the request (`curl --data-binary`), not a form. Without `wait` the
reply comes at once with status 202; the `document_id` is already known because it is made from
the collection and the checksum of the bytes.

{upload}

### Ingest status

Asked straight after the upload, the ingest was at `{first_status}`:

{status_first}

Polled once a second until `done`. This {pdf_pages}-page paper became {pdf_chunks} chunks, each
with a vector, {pdf_seconds} s after the upload (one run, embedding on the processor; not a
benchmark):

{status_done}

The stages are `queued`, `parsing`, `chunking`, `saving`, `embedding`, then `done` or `failed`
(with `error`). If the embedding model is not installed the ingest still ends `done`, with
`vectors: 0` and a line in `warnings`; the document is then found by keyword search only.

### Register a file that is already on the server

The path is relative to `PROOFLAYER_API_REGISTER_ROOT` and may not leave it. With `wait` the
reply comes when the work is finished, status 201. Here {registered_mb} MB, {registered_pages} pages,
{registered_chunks} chunks, {registered_seconds} s:

{register}

An upload can wait too, and can name a collection and a title:

{upload_text}

Sending the same bytes to the same collection again gives the same `document_id` and replaces
the document. The same bytes in another collection are another document.

### List ingests

{ingests}

### List documents

`limit` and `offset` page through the list; `total` counts every page together. `collection`
narrows it. (The server reads every summary and then cuts the page out, which is fine for
hundreds of documents and not for a million.)

{documents}

{documents_2}

### One document

{document}

### The blocks of a page

Blocks come in reading order. `char_start` and `char_end` are offsets into the page's text;
add `include_text=true` to get that text. `bbox` is in PDF points and is null for a source
without layout. What the parser gets wrong on real papers is listed in
`docs/prooflayer/INGEST-LIMITS.md`.

{page}

### Search

`mode` is `keyword` (BM25 on SQLite, `ts_rank` on PostgreSQL), `vector` (the embedding model)
or `hybrid` (both lists merged by rank; the default). A score means something only beside
`retriever`: the three are on different scales. `rank` is the place in the whole search, so the
second page starts at rank `offset + 1`.

By words:

{search_words}

By meaning:

{search_meaning}

Both, second page (`offset: 2`); `component_scores` shows what each retriever gave:

{search_both}

Both, reranked, inside one collection. `rerank` is off unless asked for. On the 12 benchmark
questions the reranker leaned to a loss (`docs/prooflayer/EVAL.md` section 3, provisional AI
grades), so there is no measured reason to switch it on:

{search_rerank}

### Ask, plain pipeline

One retrieval, one model call, then each statement's quote is checked against the source by
the rule checker. `claims` passed (`supported`, or `partial` and marked), `dropped` did not and
are kept so it can be seen what was withheld and why. In this run: {plain_cost}.

{ask}

### Read a saved answer

Every answer is saved. The same question over the same passages gives the same `answer_id`
and replaces the saved one. `include_retrieved=true` adds every passage the model was shown.

{answer}

### Ask, agent

The agent plans extra queries and, when a statement fails checking, rewrites the query and
reads further passages (`docs/prooflayer/AGENT.md`). The request waits for all of it. In this
run: {agent_cost}.

{ask_agent}

### The agent's trace

Only an answer made with `workflow: agent` has one. This run took {trace_steps} steps in
{trace_rounds} round(s). The trace is a file under `traces/` in the data folder, and
`prooflayer.agent.replay` can run it again without a model.

{trace}

### A question no document covers

Status 200, an abstention, and the model was not asked:

{abstain}

### Errors

An image that calls itself a PDF, in its name and in the header:

{e_type}

A file one byte over the size limit:

{e_size}

Two bad fields at once, one of them unknown:

{e_field}

{e_missing}

{e_path}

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
"""

if __name__ == "__main__":
    main()
