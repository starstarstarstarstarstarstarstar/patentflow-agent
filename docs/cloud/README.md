# ProofLayer Cloud: the engine as a web service

A person signs up, uploads a PDF, asks a question, and opens each statement of the answer to see
the quoted words marked inside the page they came from, with the checks the statement passed or
failed. Statements that failed are shown as withheld, never hidden.

Code: `src/prooflayer_cloud/` (the service and its worker), `cloud/web/` (the page), `deploy/`
(containers). The plan of record is [SPEC.md](SPEC.md). Back to the
[front page](../../README.md); the diagrams are in [ARCHITECTURE.md](../ARCHITECTURE.md),
sections 4 and 5.

> **Nothing here is deployed.** It runs on one machine, on 127.0.0.1. No server was rented, no
> certificate was obtained, the GitHub workflows have never run on GitHub. No person reviewed
> the security or looked at the page: the code was read a second time by an AI, and the pictures
> were looked at by an AI. "Tested" below means a named test passed. It never means "secure".

![Answer screen: one claim kept, two withheld and marked as withheld](img/e2e-06-answer.png)

## What it shows

The parts a model needs around it before other people can use it:

| Part | What was built | Where to read |
|---|---|---|
| Sign-in | Email and password (argon2id), a 15-minute access token, a refresh token in an HttpOnly cookie that is replaced at each use; a second use of an old one ends the session. Tokens are random strings looked up in the database, not JWTs | [SPEC.md](SPEC.md) section 5, [SECURITY.md](SECURITY.md) |
| Keeping users apart | The owner's id is in the SQL of every read. A test walks the route list and asks for another user's data on each route | [SECURITY.md](SECURITY.md) section 2 |
| Uploads | Raw body, 25 MiB a file, type decided from the bytes, 500 MiB an account | [JOBS.md](JOBS.md) section 7 |
| Background jobs | A table in PostgreSQL claimed with `FOR UPDATE SKIP LOCKED` in one statement; every write by a worker carries its claim's token; retries after 10, 20, 40 s; a sweeper for dead workers; cancel | [JOBS.md](JOBS.md) |
| Model calls | Timeout, retry, and a circuit breaker (3 failed calls, 60 s, one trial call). The user sees a plain message; the full error goes to the log | [JOBS.md](JOBS.md) section 8 |
| The page | React 19, TypeScript strict, Vite. Its API types are generated from the service's schema, and a test fails when the two drift | [WEB.md](WEB.md) |
| Evaluation dashboard | For an admin: EvalBench's runs and comparisons. It reads result files and does no arithmetic; an expert figure is shown only with its limits beside it | [DASHBOARD.md](DASHBOARD.md) |
| Tracing and cost | OpenTelemetry spans, JSON logs with the trace id, a table of latency, tokens and cost per request and per model call | [OBSERVABILITY.md](OBSERVABILITY.md) |
| Limits | Rate limits counted in PostgreSQL, body limits, strict input models, CORS for one origin, security headers, a content policy on the page | [SECURITY.md](SECURITY.md) |
| Containers and CI | Three images, Docker Compose, Caddy in front; six CI jobs; a deploy job that is started by hand | [DEPLOY.md](DEPLOY.md) |

33 operations on 31 paths (`cloud/web/openapi.json`); the 12 under `/v1/admin` need the admin role.

## Run it

```bash
bash deploy/stack.sh up --e2e     # builds three images, starts database, service, worker, web server
                                  # and a SCRIPTED stand-in for the model
```

Open `http://127.0.0.1:8650` (not `localhost`: the service allows one origin). Sign up, upload a
PDF, ask, open the evidence. The first admin is `admin@example.org`; its password was made at
the first start and is in `var/deploy/local.env`.

```bash
E2E_CHROME=/path/to/chrome bash deploy/e2e/run.sh    # 11 browser tests, then a count of saved vectors
bash deploy/stack.sh destroy                          # stop and delete the database and the uploads
```

On 2026-11-26 this was run from a clean clone: all five containers healthy 74 seconds after the
command (the images were already built on that machine; a first build was not timed), 11 of 11
browser tests passed in 7.3 s, `rows in chunk_vectors: 2`.

With `--e2e` the "model" is `benchmarks/cloud/fake_model.py`, a script that copies a sentence
and plants two faults. It shows that the parts are connected. It shows nothing about answers.
For a real model start without `--e2e` and set `PROOFLAYER_LLM_BASE_URL` and
`PROOFLAYER_LLM_MODEL` ([DEPLOY.md](DEPLOY.md), section 2).

Without Docker, on the machine itself: [SPEC.md](SPEC.md) section 6 and [WEB.md](WEB.md)
section 1.

## What was tested, and how

| Level | Count on 2026-11-26 | What it needs |
|---|---|---|
| pytest, the whole repository | 1179 passed and 7 skipped in a clean clone; the database tests ran against PostgreSQL 16 with pgvector | a PostgreSQL container, or those tests skip |
| vitest, the page's parts | 57 passed | Node 22, pnpm |
| Playwright, a browser against the containers | 11 passed | Docker, a Chromium |

Things that were checked by breaking them on purpose ([JOBS.md](JOBS.md) section 9): without
`SKIP LOCKED`, 8 threads made 218 claims for 60 jobs (60 with it). Without the token check two
tests fail. A worker was killed with `kill -9` in the middle of a job and the sweeper recovered
the job.

A second reading of the code by an AI found 7 faults in the first version of the service and 8
in the first version of the job queue. The worst: `create-admin` gave the admin role to whoever
had registered that email first; a late worker's clean-up could empty the same file uploaded
again. Each is written up in [DEBUGGING-NOTES.md](DEBUGGING-NOTES.md) (notes 5 to 11 and 15 to
21). Two of the fixes in the job queue have no test of their own.

One fault was found by looking inside an image, not by a test: the worker could not read its
embedding model and searched by keyword only, while all 11 browser tests passed (note 29). The
test run now counts the saved vectors.

## Measured once

Single observations on one machine, with a 9-billion-parameter model on one graphics card. Not
a benchmark, and nobody judged the answers.

- A 17 MB PDF (17 pages, 84 chunks) ingested in 11.75 s.
- An ask job: 4.2 s, of which one model call 3.67 s; 2,665 tokens in, 421 out.
- Memory after the browser tests: worker 526 MiB, service 131 MiB, database 74 MiB, web 25 MiB.
- Cost: "$0 in API charges" with the GPU seconds beside it. That is not the total cost: the
  machine and the power are not counted. A model with no listed price shows as "unknown".

## What is not there

The full list is in [LIMITATIONS.md](../LIMITATIONS.md). The ones a reader should know first:

- No deployment, no TLS ever run, no push, no workflow ever run on GitHub.
- No review by a person. No load test, no timing under load, no restore from a backup.
- No password reset, no email confirmation.
- The parser runs inside the worker with the worker's rights; the worker holds the database
  password and can read every user's uploads.
- Images are 1.3 GB and 1.8 GB, package versions are not pinned, no image was scanned.
- Langfuse and an OTLP collector were never sent anything (no account, no collector).
- One browser, one window size, no phone, no screen reader.
- Several worker processes under load were never run.

## The one step left for the owner

Putting it on a server. What it costs, what it exposes and the exact commands are in
[DEPLOY.md](DEPLOY.md) section 6 and in [BUILD-REPORT.md](../history/BUILD-REPORT.md).
