# ProofLayer Cloud: specification of the service core

Status: step 17 of the build queue. This page is the plan of record for `src/prooflayer_cloud/`.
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
| Document upload and analysis | D7 | 18 | Not built. No route creates a document yet |
| Background task processing, retries | D7 | 18 | Not built. `POST /v1/ask` records a queued job and nothing runs it |
| React and TypeScript front end, evidence inspection | D1 | 19 | Not built |
| Evaluation dashboard | D10 | 20 | Not built |
| Logging, tracing, cost and latency | D9 | 21 | Not built. Audit lines go to the Python log as plain text |
| Docker, CI/CD, deployment files | D1 | 22 | Not built. CI has no PostgreSQL, so these tests SKIP there |
| pgvector | D2 | 18 | The engine has it (step 10). The service does not search yet |

## 2. Layout

| File | What it holds |
|---|---|
| `settings.py` | `CloudSettings`, every value from `PROOFLAYER_CLOUD_*`; the published limits |
| `schema.py` | The seven tables (SQLAlchemy Core) |
| `migrations/` | Alembic history of the service, version table `cloud_alembic_version` |
| `db.py` | `CloudDb`: every SQL statement. The owner is in the `WHERE` of every read |
| `security.py` | argon2id for passwords, random tokens stored as SHA-256 |
| `schemas.py` | Strict Pydantic request models, response models |
| `middleware.py` | Security headers, body size limit |
| `errors.py` | The engine's error body plus response headers (401, 429) |
| `app.py` | `create_app(settings, clock=)`: three route groups (public, signed, admin) |
| `__main__.py` | `migrate`, `create-admin EMAIL`, `promote-admin EMAIL`, `serve`; logging and server settings |

The service imports `prooflayer` (request id middleware, error body, column types). It imports
neither `patentflow` nor `evalbench`; a test checks it.

## 3. Data

| Table | One row is | Notes |
|---|---|---|
| `users` | an account | email lower-case and unique; `password_hash` is argon2id; `role` is `user` or `admin` |
| `sessions` | one sign-in | `revoked_at` set by sign-out, sign-out-all, a reused refresh token, or an admin switching the account off |
| `session_tokens` | one access or refresh token | only the SHA-256 is stored; `used_at` marks a refresh token as spent |
| `user_documents` | a document a user owns | `owner_id`; `engine_document_id` is empty until step 18 ingests it |
| `user_answers` | a question and, later, its answer | `owner_id` |
| `jobs` | background work | `owner_id`; the queue columns (lock, retry time) are step 18's migration |
| `rate_counters` | requests of one key in one window | the key of an email holds its hash, not the address |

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
| `DELETE /v1/documents/{document_id}` | Removes the record; 404 when it is not the caller's |
| `POST /v1/ask` | Records a question and a queued job (202). Named documents must be the caller's |
| `GET /v1/answers` | The caller's questions, paged |
| `GET /v1/answers/{answer_id}` | One of them |
| `GET /v1/jobs` | The caller's jobs, paged |
| `GET /v1/jobs/{job_id}` | One of them |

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
| Somebody sending huge or odd input | Get a 413 or 422 | Body limit 64 KiB, by stated size and by counted size (`middleware.py`). Strict models; ids must be 32 hex characters; lists and page sizes have upper limits. An email is printable ASCII; a zero byte or half a character in a password or a question is a 422, not a 500. The values that were sent are not echoed back (the NAME of an unknown field is). A database error in the log names the statement, not the values. SQL goes through bound parameters only |
| A bug in a route | A 500 with the request id | The error text and the traceback go to the log, never to the caller |

Not defended, on purpose or not yet. Each is a real limit:

- Sign-up answers 409 for a taken email, so it tells whether an email has an account. Hiding that needs
  a confirmation email, and this service sends no mail. Slowed by the sign-up limit only.
- No email confirmation, no password reset, no route to change a password, no second factor, no check
  of a password against lists of leaked passwords.
- The per-account sign-in limit lets anybody delay one person's sign-in by guessing on their email.
- The limits are fixed windows: up to twice the allowance can pass across the edge of two windows.
- `serve` does not believe `X-Forwarded-For`. Behind a proxy every caller therefore has the proxy's
  address and shares one per-address allowance, until step 22 sets the proxy up. The app run another way
  (plain `uvicorn`) gets uvicorn's default back, which believes that header from callers on this machine.
- Two tabs of one browser that refresh in the same instant end their own session: the price of having
  no grace period. The front end (step 19) has to refresh in one tab at a time.
- The process speaks plain HTTP. TLS belongs to what stands in front of it (step 22).
- Old rows in `sessions` are never deleted. An email address with letters outside ASCII is refused.
- `promote-admin` trusts the operator: whoever knows that account's password becomes an admin.
- The engine's own tables have no owner. Keeping one user's passages out of another user's search is
  step 18's job (one engine collection per user). Not built, not tested.
- No load test, no speed figure, no review by a person, no penetration test.

## 6. Running it

```
bash deploy/dev/pg.sh up
export PROOFLAYER_CLOUD_DATABASE_URL="$(bash deploy/dev/pg.sh url)"
.venv/bin/python -m prooflayer_cloud migrate
.venv/bin/python -m prooflayer_cloud create-admin you@example.org   # asks for the password
PROOFLAYER_CLOUD_COOKIE_SECURE=false .venv/bin/python -m prooflayer_cloud serve   # 127.0.0.1:8641
```

`PROOFLAYER_CLOUD_COOKIE_SECURE=false` is for plain http on this machine only. The tests:
`.venv/bin/pytest tests/test_cloud_auth.py tests/test_cloud_access.py tests/test_cloud_hardening.py -rs`.
They need the container; without it they skip and say so.
