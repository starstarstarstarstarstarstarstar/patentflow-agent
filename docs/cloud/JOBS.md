# ProofLayer Cloud: uploads and background jobs

Status: step 18 of the build queue. This page says how a file gets in, how work gets done in the
background, what happens when it fails, and what was run to check each of those. Nothing here was
reviewed by a person. The tests were written by the same AI that wrote the code. Limits are in
section 9, and they are real.

## 1. Why there is a queue at all

Parsing a PDF takes seconds. Asking a model takes seconds to minutes. A web request that waits that
long is a broken web request: the browser gives up, and one slow file holds a server thread. So the web
process only RECORDS work, as a row in the table `jobs`, and answers at once. A second process, the
worker, takes rows from that table and does the work. The browser asks "is it done yet?"
(`GET /v1/jobs/{id}`).

The queue is a PostgreSQL table and nothing else (decision D7: no Redis, no Celery). The service
already depends on PostgreSQL, a job and the document it is about change in ONE transaction, and the
load of one worker on one machine does not need more. `docs/DECISIONS.md` entry 26.

## 2. The life of a job

| State | Means | Leaves it when |
|---|---|---|
| `queued` | waiting; not tried before `run_after` | a worker claims it; the owner cancels it |
| `running` | one worker has it (`locked_by`, `lock_token`, `stage`, `heartbeat_at`) | it ends; it fails; the owner cancels it; the sweeper takes it back |
| `done` | the result is written on the document or the answer | never |
| `failed` | given up, `error` says why in words | never (the same file uploaded again queues a NEW job) |
| `cancelled` | the owner cancelled it or deleted its document | never |

A job works on one thing, its subject: a document (`ingest`) or an answer (`ask`). The subject's
`status` and `error` are changed in the same transaction as the job's, so the two cannot tell
different stories. `GET /v1/documents/{id}/status` shows both side by side.

## 3. Two workers never take the same job

The claim is ONE statement (`src/prooflayer_cloud/db.py`, `claim_statement`). In short:

```sql
UPDATE jobs
   SET status = 'running', attempts = attempts + 1, lock_token = :new_token, heartbeat_at = :now, ...
 WHERE job_id = (SELECT job_id FROM jobs
                  WHERE status = 'queued' AND run_after <= :now
                  ORDER BY run_after, created_at, job_id
                  LIMIT 1
                  FOR UPDATE SKIP LOCKED)
RETURNING *;
```

`FOR UPDATE` locks the row the inner SELECT picked. `SKIP LOCKED` adds: a row somebody else has locked
does not exist for me, give me the next one. So a second worker asking in the same instant neither
waits for the first nor gets the same row.

Three smaller choices ride on that statement:

- The try is counted at the claim (`attempts + 1`), not at the end. A worker that dies mid-job never
  reaches the end, and its try has to count, or a file that kills the worker would go round for ever.
- Every claim makes a new random `lock_token`. Every later write by the worker says "where the token
  is mine and the job is still running" (`_held`). A worker that was cancelled, or given up for dead and
  replaced, holds a token that is no longer the job's: its late result is refused, not written twice.
- The claim is its own short transaction. The lock is NOT held while the job runs (that would keep a
  database connection and a row lock open for minutes). The `running` state and the token do that job.

## 4. A failing try: again later, then give up

| What went wrong | What happens |
|---|---|
| Something that may pass (the model cannot be reached, the database blinked, a bug) | tried again: after try 1 it waits 10 s, then 20 s, then 40 s, never more than 600 s (`job_backoff_base_s`, `job_backoff_cap_s`) |
| The tries are used up (`job_max_attempts`, 3) | `failed`, with the last message |
| Something a second try cannot fix (not a document, no text in it, the document was deleted) | `failed` at once, no second try |

The message is stored either way and shown on the job and on its document or answer, so the owner can
see why a job is waiting. A message the service wrote itself is shown as it is. Any other exception is a
bug or an outage: its text may hold paths or data, so the owner sees `Internal error (TypeName).` and the
traceback goes to the worker's log.

Why wait longer each time: a thing that is down is usually down for a while. A hundred jobs trying again
at once, every second, keep it down.

## 5. A worker that dies: the sweeper

A killed process cannot say that it was killed. What it leaves is a job that says `running` for ever.
The worker gives a sign of life before each part of a job (`heartbeat_at`, with the `stage`: parsing,
chunking, saving, embedding, answering, finishing). The sweeper (`CloudDb.sweep_stuck`, run by every
worker every 30 s and by `python -m prooflayer_cloud sweep`) takes back each `running` job whose last
sign of life is older than `job_stuck_after_s` (30 minutes): queued again if it has tries left, `failed`
if not. The message says which try it was.

## 6. Cancel

`POST /v1/jobs/{id}/cancel`. A queued job never starts. A running job is marked `cancelled` at once and
loses its token. The worker is not interrupted, but its next sign of life is refused, it stops, and
what it had already saved for an ingest is removed. Deleting a document cancels its job the same way.

## 7. Upload

`POST /v1/documents`, the raw bytes as the body, `?filename=` and `?title=` as labels.

| Check | How | Refusal |
|---|---|---|
| Signed in | before the application reads a byte of the body | 401 |
| Rate | 30 uploads a minute per user | 429 |
| Size | 25 MiB, by the stated length and by counting the bytes as they arrive | 413 `body_too_large` |
| Kind | from the BYTES: PDF, XML, UTF-8 text. The name is a label and is never looked at | 415, 400 for an empty file |
| Quota | 500 MiB per account, by the sizes recorded | 413 `storage_quota_exceeded` |
| Duplicate | a unique index on (owner, SHA-256): the same bytes again return the document that exists | 200, `duplicate: true` |

The file is written to `<data_dir>/uploads/<owner id>/<sha256>`, mode 0600, through a temporary name and
a rename. Both parts of the path are made by the server. The service has no route that serves files, so
there is no web root to be outside of: the only way to the bytes is through code that checks the owner.
The worker compares the file with its recorded checksum before it parses it.

The same file from two users is two documents, in the service and in the engine, and the second user is
NOT told "duplicate" (that would say that somebody else has the file).

## 8. The model client: timeout, retry, circuit breaker

Every model call of the worker goes through `GuardedClient` (`model_client.py`), which is the engine's
`OpenAICompatibleClient` (timeout per request, retry with a growing wait) behind a `CircuitBreaker`.

After 3 failed calls in a row (`breaker_failures`) the breaker opens. For 60 s (`breaker_reset_s`) a call
is not made at all and fails at once with a message that says why, what the last failure was, and when
the next try is. Then ONE call is let through as a trial: success closes the breaker, failure opens it
for another round. Only failures that mean "the server is in trouble" count (cannot connect, timeout,
HTTP 429 or 5xx). A reply that is not the JSON asked for means the server answered, and does not count.

What the owner is told is one plain sentence by kind of failure ("The model server could not be
reached."). The full error names the server's address and may quote its reply, so it goes to the
worker's log only (`worker.py`, `public_message`).

The engine turns a model failure into an answer that abstains. For a stored answer that would be wrong:
"the model said it cannot tell" is a result, "the model could not be reached" is not. The worker tells
the two apart and retries the second. A server that refuses the request (a wrong key, HTTP 4xx) is
retried and then failed as well, never stored as an answer. A reply that is not the JSON asked for IS
stored as an abstention: the model spoke, and the same input would get the same reply.

## 9. What was run, and what it shows

All of it on this machine, against the local PostgreSQL container, in step 18.

Tests (52 new test functions, 56 cases; `tests/test_cloud_queue.py`, `test_cloud_uploads.py`, `test_cloud_worker.py`,
`test_cloud_model_client.py`, `test_cloud_review18.py`). The database is real, the files are real, the engine really parses and
searches. The embedding model and the language model are stand-ins.

| Claim | Test | How it would fail |
|---|---|---|
| Two workers never take the same job | Two database sessions with open transactions: the second gets the NEXT job without waiting. Eight threads race for 60 jobs: 60 claims, each job once | With `FOR UPDATE SKIP LOCKED` taken out of the claim, the same two tests fail: the eight threads made 218 claims for 60 jobs |
| ...and the test can see a double take | Control: "look, then mark" in two sessions gives one job to both (`attempts` = 2). Control: without `SKIP LOCKED` the second session waits for the same row | These two pass only when the unsafe way IS unsafe |
| A failing job retries, then fails cleanly | Model down three times: queued with 10 s, then 20 s, then `failed`; not run before it is due; the answer says why; nothing left to run | |
| A crash mid-job is recovered | A worker "dies" (an exception no handler catches) while saving. The job stays `running`; the sweeper leaves it alone at 299 s and takes it back at 301 s; another worker finishes it; the dead worker's late write is refused | With the token check taken out of `_held`, this test and the heartbeat test fail |
| ...and not for ever | A job that kills its worker every time is `failed` after its 2 tries | |
| Upload limits hold | Over the limit with and without a length header; the JSON limit still applies elsewhere; five kinds of wrong file; quota; rate; no token. After each refusal: no row, no file | With the type check and the quota check taken out, 6 tests fail |
| One user's documents stay out of another's answers | Bob asks a question whose words fit Ada's paper: every retrieved passage is from Bob's | |

An independent AI read of the code after the first commit (read-only, it ran nothing) reported 8
faults. It could not break the claim, the token fence on job and subject rows, or the ownership checks.
All 8 were real on reading; 7 were reproduced with a failing test first (`tests/test_cloud_review18.py`,
7 failed before the fixes, 7 pass after):

| Fault | State |
|---|---|
| A late worker's clean-up could empty the same file uploaded again (same engine id) | Fixed, test. The check is "look, then delete", two steps |
| A model server refusing the request (wrong key) was stored as a finished "no answer" | Fixed, test |
| The owner was shown the model server's address and reply text | Fixed, test |
| An unexpected error in the breaker's trial call left the trial slot taken for good | Fixed, test |
| A database error while writing a result crashed `worker --once` | Fixed, test. Delete now locks job then document, like the worker; that ordering has NO test (a deadlock needs two timed sessions) |
| Chunks saved by a try that failed later outlived a delete made while the job waited | Fixed, test |
| The claims route returned the engine's answer id | Fixed, test |
| A duplicate upload racing a delete of the same file: a 500, and the new file removed | Changed (retry, and a look before the file is removed). NOT reproduced, no test |

Written up in `DEBUGGING-NOTES.md`, notes 15 to 21. This is a second AI's read, not a review by a
person, and it does not show that no ninth fault exists.

A live tour with real processes (`bash benchmarks/cloud/jobs_tour.sh --model`): the web server, the
worker, a real `kill -9`, a model port where nothing listens, then the local model (Qwen 3.5 9B in LM
Studio). ONE run, made after the fixes above. The timings are single observations, not a benchmark, and the answer at the end was
judged by nobody.

```
== 1. a database of its own, both migrations
database is at layout 0001
the service's tables are at migration c0002

== 2. the web server, as a process
{"status":"ok","version":"0.1.0","migration":"c0002"}

== 3. sign up, sign in (the token is kept in a variable and never printed)
sign-up: HTTP 201
sign-in: got a token of 47 characters

== 4. upload limits, from the outside
random bytes named .pdf  -> HTTP 415
26 MiB file (limit 25) -> HTTP 413
no token               -> HTTP 401

== 5. upload a real paper (2409.16657v2.pdf, 17171241 bytes, CC BY)
duplicate=False  document.status='queued'  document.media_type='application/pdf'  document.size_bytes=17171241  document.sha256='e360e15973640067a8064651ce3ea1149123ca49d2891db8d1eb8c5d595c60e9'
sha256sum of the file on this side: e360e15973640067a8064651ce3ea1149123ca49d2891db8d1eb8c5d595c60e9
stored as: -rw------- 17171241 bytes  <owner id>/e360e15973640067a8064651ce3ea1149123ca49d2891db8d1eb8c5d595c60e9
the same file again     -> duplicate=True  document.document_id='<the same id>'

== 6. the worker ingests it (real parser, real embedding model)
2026-11-26 09:48:08,566 INFO prooflayer_cloud.worker job 19b82815f3f64ceaac5124becc030783 (ingest) try 1 of 3
ran 1 job(s); the queue now holds {'done': 1}
worker --once took 11.75 s
document.status='done'  document.pages=17  document.chunks=84  document.vectors=84  job.status='done'  job.attempts=1

== 7. a worker killed with kill -9 in the middle of a job, and the sweeper
before the kill: status='running'  stage='answering'  attempts=1
worker killed with SIGKILL
after the kill:  status='running'  stage='answering'  attempts=1
sweep, limit 30 min: swept 0 stuck job(s)
sweep, limit 1 s:    swept 1 stuck job(s)
after the sweep: status='queued'  attempts=1  error='The worker stopped while running this job (try 1 of 3). Queued again.'

== 8. a model port where nothing listens: retries, then the circuit breaker
2026-11-26 09:48:24,746 INFO prooflayer_cloud.worker job <id> -> queued: The model server could not be reached.
2026-11-26 09:48:24,798 INFO prooflayer_cloud.worker job <id> -> queued: The model server could not be reached.
2026-11-26 09:48:24,810 INFO prooflayer_cloud.worker job <id> -> queued: The model was not called: the last 2 calls to it failed, so it is taken for down (circuit breaker open). Next try in 60 s.
ran 3 job(s); the queue now holds {'queued': 3, 'done': 1}
worker --once took 1.54 s
the first question now: status='queued'  attempts=2  max_attempts=3
status='queued'  error='The model server could not be reached.'

== 9. the real local model answers a new question (one run, judged by nobody)
ran 4 job(s); the queue now holds {'done': 5}
worker --once took 18.24 s
status='done'  attempts=1  error=None
abstained=False  abstain_reason=None  support='partial'
claims kept: 2, dropped: 2
- [supported] The paper uses SCAPS-1D software to conduct numerical device simulations on solar cells to assess their perfor
    quote (page 4): 'SCAPS-1D software is utilized to conduct numerical device simulations on solar cells to assess their performan'
- [partial] The paper investigates the excitonic properties of the materials, including exciton binding energy and dielect
    quote (page 10): 'In addition, we have validated the EB using the Wannier-Mott method[22, 56] through the Eq. 1. This method hel'
evidence passages: 4, of them under my document id: 4

== 10. what is left in the queue
{('ask', 'done'): 4, ('ingest', 'done'): 1}
```

Read it with care: in part 8 the third job never reached the model (the breaker was open), and the three
jobs together took 1.54 s. In part 9 the worker ran 4 jobs because the three questions left queued by
part 8 had come due again; all four were answered by the real model.

## 10. Limits

- ONE worker was run live. Several workers were only run as threads and as database sessions in the
  tests, never as several processes under load. No throughput figure exists.
- The `kill -9` was done once, during a model call. A kill during a database write was not tried
  (PostgreSQL rolls an open transaction back; that is its guarantee, not something measured here).
- A job that needs more than one model call (agent mode) was run with the stand-in model only.
- The sweeper's limit is one number for every kind of job. A parse or a model call that honestly takes
  longer than 30 minutes is taken for dead.
- Cancel does not interrupt work in progress. See `SPEC.md` section 5 for the rest of what is not
  defended (no sandbox for the parser, upload held in memory, the quota's race, no file download).
- In agent mode a failed planning call that is followed by a working draft call can leave the
  planner's error text in the stored answer's `warnings`. Not checked, not cleaned.
- Jobs are never deleted. There is no dead-letter view beyond `GET /v1/admin/jobs`, and no way for an
  admin to retry or cancel another user's job.
- CI has no PostgreSQL yet (step 22): every test on this page SKIPS there.
