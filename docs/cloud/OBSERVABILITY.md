# ProofLayer Cloud: tracing, logs, cost and latency

Build step 21. What the service and the worker write down about their own work, where it goes,
and how an administrator reads what a day of use cost. Why it is built this way:
`docs/DECISIONS.md` entry 31. Section 7 says what was run; section 8 says what was not.

## 1. The words

A **span** is a timed, named record of one piece of work: "the model call took 3.7 s, 2,665
tokens in, 421 out, 0 retries". Spans nest. A **trace** is all the spans of one request or one
job, under one id of 32 hex characters. That id is the thread through everything else: it is in
the response header, in every error body, in every log line written while the request ran, and
in the rows of the cost table.

## 2. What is traced

| Where | Span | What it carries |
|---|---|---|
| Web service | `GET /v1/documents/{document_id}` (the route, never the id) | status, request id, the signed-in user's id, the job the request queued |
| Worker | `job ingest`, `job ask` (one trace per TRY of a job) | job id, kind, which try, how it ended |
| Worker | `ingest.parse`, `ingest.chunk`, `ingest.save`, `ingest.embed` | bytes, pages, chunks |
| Engine | `prooflayer.answer` | the workflow (pipeline or agent) |
| Engine | `prooflayer.retrieve` | the retriever's name, how many were asked for and found. A hybrid search holds one span of each of its parts |
| Engine | `prooflayer.rerank` (inside a retrieve span, when the reranker is on; it is off by default) | candidates read |
| Engine | `prooflayer.llm.call`, one per model call | model, tokens in and out, retries, seconds inside the HTTP requests, how it ended |
| Engine | `prooflayer.verify`, one per batch of claims | claims checked, how many got each verdict |

Every span inside a job also carries the owner's id and the job id (`OwnerOnEverySpan` in
`telemetry.py`), so a model call can be charged to a user without looking at its parent.

A request and the job it queues are TWO traces: the job runs later, in another process. The
bridge is the attribute `prooflayer.job_id`, which is on both.

**What is never on a span:** the question, the prompt, the model's reply, a quote, an email
address, a token. A trace is read by operators and can be sent to another machine.

## 3. Where spans go

Set up once per process by `serve` and `worker` (`telemetry.install`). `create_app` alone does
not set it up: another runner must call `telemetry.install` itself, as it must call
`configure_logging`.

| Exporter | When | Setting |
|---|---|---|
| Console: one JSON line a span on the error stream | Always, unless switched off | `PROOFLAYER_CLOUD_TRACE_CONSOLE=false` |
| OTLP over HTTP, to an OpenTelemetry collector | When an address is set | `PROOFLAYER_CLOUD_OTLP_ENDPOINT=http://host:4318/v1/traces`, or OpenTelemetry's own `OTEL_EXPORTER_OTLP_ENDPOINT` |
| Langfuse (the same OTLP, to `<host>/api/public/otel/v1/traces`, signed in with the two keys) | Only when BOTH keys are set | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, optional `LANGFUSE_HOST` |
| The usage table in PostgreSQL | Always under `serve` and `worker` | none |

The console is written at once. The other three are sent by a background thread every few
seconds, so a slow collector cannot slow a request. `serve` and `worker` send what is still
waiting before they exit.

A `traceparent` or `baggage` header sent by a caller is not followed: each request starts its
own trace from an empty context (`docs/cloud/DEBUGGING-NOTES.md` note 28 is why).

## 4. Logs

Every line `serve` and `worker` print is one JSON object: `ts`, `level`, `logger`, `message`,
`trace_id`, `span_id`, and `exception` when there is one. `trace_id` is always present. It is
filled for a line written inside a request or a job and is empty text for a line written
outside one (start-up, the idle worker loop). uvicorn's own start-up and error lines go through
the same formatter; its access log is off, because `TraceMiddleware` writes one line per
request from inside the trace.

To read the printed lines as a person: `python benchmarks/cloud/trace_text.py traces LOG`
(the spans as trees), `logs TRACE_ID LOG` (one request's lines), `check LOG` (counts; fails on a
line that is not JSON).

## 5. Errors

Every error body now has the trace id beside the request id, and the response has the header
`X-Trace-ID`:

    {"error": {"code": "...", "message": "...", "details": [], "request_id": "...", "trace_id": "..."}}

This holds for the three places an error body is made: the usual handlers, the handler for an
unexpected error (which runs after the span has ended) and the body-size limit (which answers
before any route). The engine's own API (`prooflayer.api`, port 8640) has no tracing and its
error body is unchanged: the key is left out when there is no trace.

## 6. Cost and latency

**The table.** `usage_spans` (migration `c0003`): one row per finished span of three kinds: a
request, one try of a job, a model call. The rows are written by `UsageExporter`, which is one
more exporter of the same spans, so the numbers on the screen are the numbers in the trace.
The health check is traced but not stored. A span delivered twice is one row.

**The view.** `GET /v1/admin/usage?days=7&recent=50` (admins only) and the screen
`/usage` in the front end. Per user and UTC day: requests with p50 and p95, tries of jobs with
p50 and p95, model calls, tokens in and out, retries, GPU seconds, and the charges in words.
Below it: the latest rows one by one, each with its trace id.

**Prices** come from the tracked file `src/prooflayer_cloud/prices.json` and from nowhere else.

| The model is | What is shown |
|---|---|
| listed as local, and called on this machine | "$0 in API charges", with the measured seconds beside it |
| listed as an API model | the tokens times the listed prices, as "$0.0060 in API charges" |
| not listed, or listed as local but called on another host | "unknown: N of M model call(s) went to a model with no price in the price file". Never $0 |

"$0 in API charges" is not the total cost: the machine and its electricity are not priced, and
the page says so. **GPU seconds** are seconds inside the HTTP requests to the local model
server, measured with a wall clock by the client. They are how long the calls held the server,
with any wait in the server's own queue. They are not read from the graphics card, and whether
the server computes on a GPU is what the price file says (`"device": "gpu"`), not something the
service checks.

The charge is worked out when the row is written and stored with the version of the price file,
so changing a price later does not change old rows. No API model is in the file today: this
project has called none.

![The cost and latency screen](img/usage.png)

## 7. What was run, and what came out

**Tests** (`tests/test_prooflayer_tracing.py`, 6; `tests/test_cloud_telemetry.py`, 17). They
read the finished spans from an in-memory exporter and the rows from a real PostgreSQL. The
model server is a function that answers what the test scripted, reached through the engine's
real model client, so tokens, retries and seconds come from the code that runs in production.
Two were checked by breaking the code on purpose: without `OwnerOnEverySpan` 4 more tests fail;
with a model without a price charged as 0, the test "a model with no price is unknown and never
zero" fails.

**One live run**, `bash benchmarks/cloud/trace_tour.sh OUT_FOLDER --model`, 2026-11-26: the
service and the worker as real processes, one upload of a 17 MB paper (CC BY), one question
answered by the local model (Qwen 3.5 9B in LM Studio on this machine's GPU). ONE run. The
seconds are single observations, not a benchmark, and the answer was judged by nobody.

The two jobs, as the worker printed them and `trace_text.py` drew them:

```
trace 1a21aa69fae6eef463cfb84fe85caa77
  job ingest  11814.6 ms  prooflayer.job.attempt=1  prooflayer.job.kind=ingest  prooflayer.job.status=done  prooflayer.job_id=ad20fd1a6b244276b4ffcc522559c729  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  prooflayer.usage_kind=job
    ingest.parse  5518.7 ms  prooflayer.bytes=17171241  prooflayer.job_id=ad20fd1a6b244276b4ffcc522559c729  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  prooflayer.pages=17
    ingest.chunk  2.2 ms  prooflayer.chunks=84  prooflayer.job_id=ad20fd1a6b244276b4ffcc522559c729  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c
    ingest.save  33.0 ms  prooflayer.chunks=84  prooflayer.job_id=ad20fd1a6b244276b4ffcc522559c729  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c
    ingest.embed  6038.6 ms  prooflayer.chunks=84  prooflayer.job_id=ad20fd1a6b244276b4ffcc522559c729  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c
trace 863c86d2d762925bc7895eff1a8040b3
  job ask  4160.8 ms  prooflayer.job.attempt=1  prooflayer.job.kind=ask  prooflayer.job.status=done  prooflayer.job_id=85169f0dbb984634901dd9c7a99e8be2  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  prooflayer.usage_kind=job
    prooflayer.answer  4141.7 ms  prooflayer.job_id=85169f0dbb984634901dd9c7a99e8be2  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  prooflayer.workflow=pipeline
      prooflayer.retrieve  30.7 ms  prooflayer.job_id=85169f0dbb984634901dd9c7a99e8be2  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  prooflayer.results=8  prooflayer.retriever=hybrid  prooflayer.top_k=8
        prooflayer.retrieve  4.2 ms  prooflayer.job_id=85169f0dbb984634901dd9c7a99e8be2  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  prooflayer.results=1  prooflayer.retriever=keyword  prooflayer.top_k=50
        prooflayer.retrieve  26.1 ms  prooflayer.job_id=85169f0dbb984634901dd9c7a99e8be2  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  prooflayer.results=50  prooflayer.retriever=vector  prooflayer.top_k=50
      prooflayer.llm.call  3672.5 ms  gen_ai.operation.name=chat  gen_ai.request.model=qwen/qwen3.5-9b  gen_ai.usage.input_tokens=2665  gen_ai.usage.output_tokens=421  prooflayer.job_id=85169f0dbb984634901dd9c7a99e8be2  prooflayer.llm.outcome=ok  prooflayer.llm.request_seconds=3.671605  prooflayer.llm.retries=0  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  server.address=127.0.0.1
      prooflayer.verify  3.2 ms  prooflayer.claims=4  prooflayer.job_id=85169f0dbb984634901dd9c7a99e8be2  prooflayer.owner_id=2f042dfa420d472b996970564e3f2a1c  prooflayer.verdict.partial=1  prooflayer.verdict.supported=1  prooflayer.verdict.unsupported=2
```

A request that fails, and its one log line found by the trace id:

```
== 6. a request that fails: the trace id in the header, in the error body and in the log
{"error":{"code":"document_not_found","message":"There is no document with that id.","details":[],"request_id":"01c1a851ccde4c00abe95d07b3ebb273","trace_id":"1429dfa65ed27c673d5a1fd337f0217b"}}
response header: x-trace-id: 1429dfa65ed27c673d5a1fd337f0217b

== 10. the log lines of the failed request of part 6, found by its trace id (JSON, as printed)
{"ts": "2026-11-26T16:03:18.943+00:00", "level": "INFO", "logger": "prooflayer_cloud.access", "message": "GET /v1/documents/{document_id} -> 404 in 2.0 ms", "trace_id": "1429dfa65ed27c673d5a1fd337f0217b", "span_id": "c03c47342ce07d3b"}
(lines without a trace id: written outside any request, for example at start-up)
{"ts": "2026-11-26T16:03:00.114+00:00", "level": "INFO", "logger": "prooflayer_cloud.telemetry", "message": "tracing: spans go to console and the usage table", "trace_id": "", "span_id": ""}
{"ts": "2026-11-26T16:03:00.122+00:00", "level": "INFO", "logger": "uvicorn.error", "message": "Started server process [4000536]", "trace_id": "", "span_id": ""}
```

The table an administrator gets:

```
== 7. the admin, and the cost and latency table (the service writes its rows every 5 s)
created the admin account b61615f0aa6d46f9a89c064b69634ebe
prices_version 2026-11-26; rows by user and day:
  2026-11-26  tour@example.org: requests 6 (p50 0.005182, p95 0.05582 s); jobs 2 (p50 7.987698, p95 11.431936 s); model calls 1, tokens in 2665, out 421, retries 0; GPU seconds 3.672; charges: $0 in API charges
  2026-11-26  (not signed in): requests 2 (p50 0.058958, p95 0.060257 s); jobs 0 (p50 None, p95 None s); model calls 0, tokens in 0, out 0, retries 0; GPU seconds 0.0; charges: no model call
model calls, one by one:
  qwen/qwen3.5-9b  status ok  tokens 2665/421  retries 0  model seconds 3.671605  $0 in API charges  trace 863c86d2d762925bc7895eff1a8040b3
```

What the two processes printed:

```
== 9. stop the server (it sends the spans still waiting), then read what was printed
lines: 65; JSON: 65 (37 log lines, 28 spans); not JSON: 0
log lines with a trace id: 26 of 37; every log line has the key: True
traces: 18
```

The page was opened in a headless browser by the same script. Its two tables were read back as
text and hold the same values as the route sent (`usage.json` beside the picture); the picture
above was looked at by an AI, once, at one width.

## 8. Limits and what is not built

- **Langfuse was not run.** No account was made. The address and the sign-in are from its
  documentation; a test checks only that the exporter is built with them.
- **OTLP was not sent anywhere.** No collector was started. A test checks that the exporter gets
  the address from the setting or from the standard variable.
- **No metrics** (counters, histograms) and no log export over OTLP: traces only. The cost table
  is the only aggregate.
- **GPU seconds are wall-clock seconds of the calls**, see section 6. Nothing is read from the
  graphics card. Embedding at ingest also uses the machine and is not counted as GPU seconds:
  the ONNX embedder runs on the processor here.
- **Percentiles of a small day mean little.** With 6 requests, p95 is nearly the slowest one.
  The page says so.
- **The usage rows lag a few seconds** (they are written in batches), and rows not yet written
  are lost if the process is killed with `kill -9`.
- **The usage table only grows.** No clean-up job, no partitioning.
- **Only requests, jobs and model calls are in the table.** The time of search and checking is
  in the traces, not in the table.
- **The engine's own API (port 8640) starts no request trace.** Its engine spans exist when the
  process sets tracing up, which it does not do by itself.
- **The page** was looked at by an AI only, one browser, one width. A long route name and the
  model name wrap inside their cells in the second table.
- **Cost of tracing itself was not measured.**
