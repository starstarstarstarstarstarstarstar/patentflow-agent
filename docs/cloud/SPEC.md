# ProofLayer Cloud: specification of the service core

Status: steps 17 and 18 of the build queue. This page is the plan of record for `src/prooflayer_cloud/`.
Uploads, the job queue and the worker (step 18) have a page of their own: `JOBS.md`.
A second AI read of step 18's code found eight more faults (`JOBS.md` section 9, notes 15 to 21).
It says what is built, what is not, and who can do what (the threat model, section 5).
Nothing here was reviewed by a person. The tests were written by the same AI that wrote the code.
A second, independent AI read of the code found seven faults after the first commit. They are fixed and
written up in `DEBUGGING-NOTES.md`, notes 5 to 11. That is not a security review by a person, and it does
not show that no eighth fault exists.

## 1. What the owner asked for, and where each part lands

The brief's project 3 ("ProofLayer Cloud, production AI platform") against the decisions in the build
contract. "Built" means: code in the repository, tests run against the local PostgreSQL in this step.

| Asked for (brief, project 3) | Decision | Step | State |
|---|---|---|---|
| Secure authentication and authorization | D8 | 17 | Built: this page |
| PostgreSQL | D2 | 17 | Built: own tables, own Alembic history, same database as the engine |
| Rate limits, input validation, security controls | none | 17 | Built: sections 4 and 5 |
| API error handling | none | 17 | Built: the engine's one error body, on every failure |
| Document upload and analysis | D7 | 18 | Built: `POST /v1/documents`, ingest by the worker. `JOBS.md` |
| Background task processing, retries | D7 | 18 | Built: a queue table, a worker process, retries, a sweeper, cancel. `JOBS.md` |
| React and TypeScript front end, evidence inspection | D1 | 19 | Not built |
| Evaluation dashboard | D10 | 20 | Built: three admin routes and a screen. `DASHBOARD.md` |
| Logging, tracing, cost and latency | D9 | 21 | Built: one trace per request and per job, JSON logs with the trace id, the `usage_spans` table, one admin route and a screen. `OBSERVABILITY.md` |
| Docker, CI/CD, deployment files | D1 | 22 | Not built. CI has no PostgreSQL, so these tests SKIP there |
| pgvector | D2 | 18 | The worker writes vectors at ingest and searches them (hybrid) when the embedding model is installed |

## 2. Layout

| File | What it holds |
|---|---|
| `settings.py` | `CloudSettings`, every value from `PROOFLAYER_CLOUD_*`; the published limits |
| `schema.py` | The seven tables (SQLAlchemy Core) |
| `migrations/` | Alembic history of the service, version table `cloud_alembic_version` |
| `db.py` | `CloudDb`: every SQL statement. The owner is in the `WHERE` of every read |
| `security.py` | argon2id for passwords, random tokens stored as SHA-256 |
| `schemas.py` | Strict Pydantic request models, response models |
| `middleware.py` | Security headers, body size limit (one larger limit, for the upload route only) |
| `storage.py` | Where an uploaded file lives on disk: `<data_dir>/uploads/<owner id>/<sha256>` |
| `model_client.py` | `CircuitBreaker` and `GuardedClient` around the engine's model client |
| `worker.py` | `Worker`: takes jobs from the queue and runs ingest and ask through the engine |
| `errors.py` | The engine's error body plus response headers (401, 429) |
| `app.py` | `create_app(settings, clock=)`: three route groups (public, signed, admin) |
| `dashboard.py` | The evaluation dashboard: reads EvalBench's registry and result files from one folder; works out no number |
| `__main__.py` | `migrate`, `create-admin EMAIL`, `promote-admin EMAIL`, `serve`, `worker [--once]`, `sweep`; logging and server settings |

The service imports `prooflayer` (request id middleware, error body, column types). It never
imports `patentflow`. It imports `evalbench` in ONE file, `dashboard.py`, which shows EvalBench's
result files with EvalBench's own reader (`docs/DECISIONS.md` entry 30; until step 20 the rule was
"neither"). A test checks both halves.

## 3. Data

| Table | One row is | Notes |
|---|---|---|
| `users` | an account | email lower-case and unique; `password_hash` is argon2id; `role` is `user` or `admin` |
| `sessions` | one sign-in | `revoked_at` set by sign-out, sign-out-all, a reused refresh token, or an admin switching the account off |
| `session_tokens` | one access or refresh token | only the SHA-256 is stored; `used_at` marks a refresh token as spent |
| `user_documents` | a document a user owns | `owner_id`; the file's `sha256`, size and type; unique on (owner, sha256); `engine_document_id`, `pages`, `chunks`, `vectors` filled by ingest; `error` when it failed |
| `user_answers` | a question and, later, its answer | `owner_id`; `body` is the engine's answer as JSON (claims, evidence, what was retrieved); `error` when the job failed |
| `jobs` | background work, and the queue | `owner_id`; `run_after`, `attempts`, `max_attempts`, `lock_token`, `heartbeat_at`, `stage` (migration `c0002`) |
| `rate_counters` | requests of one key in one window | the key of an email holds its hash, not the address |
| `usage_spans` | one finished span: a request, one try of a job, or a model call | the span's `trace_id` and `span_id`; `owner_id` (set to empty when the account is removed); `seconds`; for a model call the tokens, retries, `model_seconds`, `api_cost_usd` (empty = no price known) (migration `c0003`) |

Deleting a user deletes what they own (`ON DELETE CASCADE`). Ids are 32 random hexadecimal characters.

## 4. Routes

Public (no token):

| Route | Does |
|---|---|
| `GET /health` | 200 with the migration the database is at; 503 when the database cannot be reached |
| `POST /v1/auth/sign-up` | Makes a `user`. 409 when the email is taken |
| `POST /v1/auth/sign-in` | Access token in the body, refresh token in a cookie |
| `POST /v1/auth/refresh` | Trades the refresh cookie for a new pair. The old pair stops working |
| `POST /v1/auth/sign-out` | Ends the session of the cookie or of the access token. Always 204 |

Signed in (`Authorization: Bearer <access token>`), own things only:

| Route | Does |
|---|---|
| `POST /v1/auth/sign-out-all` | Ends every session of the caller |
| `GET /v1/me` | The caller's account |
| `GET /v1/documents` | The caller's documents, paged |
| `GET /v1/documents/{document_id}` | One document; 404 when it is not the caller's |
| `POST /v1/documents` | Upload: the raw bytes are the body. 201 with the document and its ingest job; 200 when the caller already has this exact file |
| `GET /v1/documents/{document_id}/passages` | The text of a finished document, passage by passage with page numbers, paged; 409 until ingest is done; 404 when it is not the caller's |
| `GET /v1/documents/{document_id}/status` | The document and its newest ingest job (state, stage, tries, error) |
| `DELETE /v1/documents/{document_id}` | Removes the record, the file and the chunks, and cancels a running ingest; 404 when it is not the caller's |
| `POST /v1/ask` | Records a question and a queued job (202) that the worker answers. Named documents must be the caller's |
| `GET /v1/answers` | The caller's questions, paged |
| `GET /v1/answers/{answer_id}` | One of them, with the stored answer once the job is done |
| `GET /v1/answers/{answer_id}/claims` | The claims of a finished answer, kept and dropped, each with quotes and verdict; 409 until it is done |
| `GET /v1/answers/{answer_id}/evidence` | The source passages those claims quote, under the caller's document ids; 409 until it is done |
| `GET /v1/jobs` | The caller's jobs, paged |
| `GET /v1/jobs/{job_id}` | One of them |
| `POST /v1/jobs/{job_id}/cancel` | Cancels a queued or running job; 409 when it already ended |

Admin only (role `admin`), any owner, every read (list or single row) written to the audit log:

| Route | Does |
|---|---|
| `GET /v1/admin/users` | All accounts |
| `PATCH /v1/admin/users/{user_id}` | Change `role` or `is_active`. Not on the admin's own account (409) |
| `GET /v1/admin/documents` | All documents, with `owner_id` |
| `GET /v1/admin/documents/{document_id}` | One document of any owner |
| `GET /v1/admin/answers` | All questions |
| `GET /v1/admin/answers/{answer_id}` | One of any owner |
| `GET /v1/admin/jobs` | All jobs |
| `GET /v1/admin/jobs/{job_id}` | One of any owner |
| `GET /v1/admin/eval/runs` | The evaluation dashboard: the runs EvalBench registered, by dataset. Reads files, not the database (`DASHBOARD.md`) |
| `GET /v1/admin/eval/runs/{run_id}` | One run: the expert score with its limits, the controls, the provisional sections, retrieval, time and cost |
| `GET /v1/admin/eval/compare` | Two runs side by side (`?a=&b=`), as `evalbench compare` reads them |
| `GET /v1/admin/usage` | Cost and latency per user and UTC day, and the latest requests, jobs and model calls (`?days=&recent=`; `OBSERVABILITY.md`) |

An admin who calls `GET /v1/documents/{id}` with another user's id gets 404 like anybody else. Reading
across users happens only under `/v1/admin`, where it is logged.

Every failure has one body: `{"error": {"code", "message", "details", "request_id"}}`. The request id is
also the `X-Request-ID` header. Request models refuse unknown fields and wrong types (422).

## 5. Threat model (who can do what, and what is checked where)

What is protected: a user's documents, questions and answers; passwords; sessions; the service's
ability to answer (model time is the scarce resource).

| Who | What they can do | What stops them from doing more, and where it is checked |
|---|---|---|
| Anybody on the network | Sign up, sign in, read `/health` and `/openapi.json` | Every other route is in a router that requires a token (`app.py`, `signed` and `admin`). A test walks the route list and fails when a route outside the public list answers without one |
| Somebody guessing passwords | 5 tries a minute per account and 20 per address (settings) | Counters in PostgreSQL (`db.py`, `hit`), counted before the password is looked at and also for emails with no account. A wrong password, an unknown email and a switched-off account get the same 401. An unknown email costs the same argon2 work (`security.py`, the decoy hash). The address is the real peer of the connection: `serve` switches off uvicorn's default of believing `X-Forwarded-For` from callers on this machine (`__main__.py`, `server_config`) |
| A signed-in user | Read and delete their own rows; ask questions, 20 a minute | `owner_id = caller` is in the SQL of every read and delete (`db.py`, `_owned`, `delete_document`, `documents_not_owned`). Somebody else's id and a missing id give the same 404. A test tries every item route as another user |
| A signed-in user who wants to be admin | Nothing | Sign-up has no role field and refuses unknown fields. The role is read from the database on every request, never from the token. `/v1/admin` requires it at the router |
| An admin | Read everything, change roles, switch accounts off | Cannot change their own account. Every admin read is logged: a list with the admin's id, a single row with both ids. The lines are written because `serve` sets logging up (`configure_logging`); the app run another way must do that itself |
| Somebody who registers the operator's email before the operator does | Hold an ordinary account under that address | `create-admin` never changes an existing account. `promote-admin` is a separate command and says that the account keeps its own password |
| Another website open in the user's browser | Start requests to this API | CORS names one origin, never `*`. The refresh cookie is `SameSite=strict`. The two routes that act on the cookie alone refuse a foreign `Origin` header (`app.py`, `same_origin_or_no_browser`). The access token is not in a cookie, so a page of another site cannot send it |
| A script injected into our own front end | Use the access token while the page is open (at most 15 minutes after the tab closes) | The refresh cookie is `HttpOnly`: the script cannot read it or take it elsewhere. The API itself returns JSON with `nosniff` and a content policy of `default-src 'none'` |
| Somebody holding a stolen refresh token | Use the session until the owner's browser next refreshes, and for as long as the owner stays away, up to 30 days | A refresh token works once. When the thief and the owner have both used the same token, the second use ends the whole session for both (`db.py`, `rotate`). There is no grace period. A session ends 30 days after sign-in however often it is refreshed (`session_max_age_s`) |
| Somebody who reads the database or a backup | See emails, questions, document titles | Passwords are argon2id hashes. Tokens are stored as SHA-256 only, so nothing found there signs in |
| Somebody uploading files | Store up to 25 MiB a file, 500 MiB an account, 30 uploads a minute | The size is checked by the stated length AND by counting the bytes as they arrive (`middleware.py`, the upload route's own limit). The kind of file is read from the bytes, never from the name (`prooflayer.api.service.detect_media_type`): PDF, XML or UTF-8 text, anything else is a 415. The path on disk is made from the account id and the SHA-256 the server computed, so the name the sender typed can never be a path (`storage.py`). Files are mode 0600 in a folder no route serves. A refused upload leaves no row and no file (a test looks) |
| A user asking about another user's documents | Nothing | The worker looks the documents up again with the owner in the SQL, and every search names the owner's collection AND the engine ids of the owner's own documents (`worker.py`, `_ask`). A test has one user ask a question whose words fit another user's paper and checks what the search returned |
| A worker that was given up for dead and wakes up | Nothing | Every write by a worker carries the lock token of its claim; a job that was swept or cancelled has another token or none (`db.py`, `_held`) |
| Somebody sending huge or odd input | Get a 413 or 422 | Body limit 64 KiB on every route but the upload, by stated size and by counted size (`middleware.py`). Strict models; ids must be 32 hex characters; lists and page sizes have upper limits. An email is printable ASCII; a zero byte or half a character in a password or a question is a 422, not a 500. The values that were sent are not echoed back (the NAME of an unknown field is). A database error in the log names the statement, not the values. SQL goes through bound parameters only |
| A bug in a route | A 500 with the request id | The error text and the traceback go to the log, never to the caller |

Not defended, on purpose or not yet. Each is a real limit:

- Sign-up answers 409 for a taken email, so it tells whether an email has an account. Hiding that needs
  a confirmation email, and this service sends no mail. Slowed by the sign-up limit only.
- No email confirmation, no password reset, no route to change a password, no second factor, no check
  of a password against lists of leaked passwords.
- The per-account sign-in limit lets anybody delay one person's sign-in by guessing on their email.
- The limits are fixed windows: up to twice the allowance can pass across the edge of two windows.
- `serve` believes `X-Forwarded-For` from nobody, unless `PROOFLAYER_CLOUD_TRUSTED_PROXY` names ONE address
  (step 22): then it is believed when the connection comes from that address. `deploy/compose.yaml` names the
  web container. Without the setting, behind a proxy, every caller has the proxy's address and shares one
  per-address allowance. The app run another way than `serve` must set this up itself.
- Two tabs of one browser that refresh in the same instant end their own session: the price of having
  no grace period. The front end (step 19) has to refresh in one tab at a time.
- The process speaks plain HTTP. TLS belongs to what stands in front of it (step 22).
- Old rows in `sessions` are never deleted. An email address with letters outside ASCII is refused.
- `promote-admin` trusts the operator: whoever knows that account's password becomes an admin.
- The engine's own tables have no owner column. One user's passages are kept out of another user's
  search by the worker alone (one engine collection per user, and the owner's engine ids in every
  search). Tested for the keyword and hybrid search the worker uses; nothing else reads those tables
  for a user. The engine's own `answers` table also gets a copy of each answer, with no owner; no
  route of this service reads it.
- An uploaded file is parsed by PyMuPDF inside the worker process: no sandbox, no page limit, no time
  limit for one parse. A file built to crash or stall the parser takes the worker down or holds it; the
  sweeper then gives the job up after its tries. No virus scan.
- An upload is held in memory while it is checked (up to 25 MiB a request). The storage quota is "look,
  then insert": uploads arriving together can pass it by the size of the files in flight.
- There is no route that gives a file back, and files are not encrypted on disk.
- Cancelling a running job does not interrupt it. The worker notices at its next sign of life, between
  the parts of a job, and its result is discarded. A model call in progress runs to its end.
- A single parse or model call longer than `job_stuck_after_s` (30 minutes) is taken for a dead worker.
- The circuit breaker's memory is one worker process. A second worker learns of an outage by itself.
  While the circuit is open, a question still uses up one of its tries each time it comes due.
- A worker killed after it saved chunks and whose job is then given up leaves those chunks in the
  engine's tables. No search reads them (no record points at them); nothing removes them yet.
- No load test, no speed figure, no review by a person, no penetration test.

## 6. Running it

```
bash deploy/dev/pg.sh up
export PROOFLAYER_CLOUD_DATABASE_URL="$(bash deploy/dev/pg.sh url)"
.venv/bin/python -m prooflayer_cloud migrate
.venv/bin/python -m prooflayer_cloud create-admin you@example.org   # asks for the password
PROOFLAYER_CLOUD_COOKIE_SECURE=false .venv/bin/python -m prooflayer_cloud serve   # 127.0.0.1:8641
```

The worker is a second process. It needs the engine's tables in the same database
(`.venv/bin/python -m prooflayer.store upgrade "$PROOFLAYER_CLOUD_DATABASE_URL"`) and reads the
model server from `PROOFLAYER_LLM_BASE_URL` (LM Studio on this machine by default):

```
.venv/bin/python -m prooflayer_cloud worker          # until Ctrl-C or SIGTERM
.venv/bin/python -m prooflayer_cloud worker --once   # every job that is due now, then stop
.venv/bin/python -m prooflayer_cloud sweep           # queue stuck jobs again, once
bash benchmarks/cloud/jobs_tour.sh [--model]         # a live tour on a database of its own
```

`PROOFLAYER_CLOUD_COOKIE_SECURE=false` is for plain http on this machine only. The tests:
`.venv/bin/pytest tests/test_cloud_*.py -rs`.
They need the container; without it they skip and say so.
