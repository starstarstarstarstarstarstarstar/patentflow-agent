# ProofLayer Cloud: debugging notes

Each note: what went wrong in plain words, where, how it showed, the fix, one exercise.

## 1. A walk over the routes that found no routes (2026-11-26, caught by a count)

**In plain words.** Three tests check every route of the service in a loop ("no route answers
without a token"). The first version looped over `app.routes`. On this FastAPI version (0.163)
a router added with `include_router` sits in that list as ONE private object, not as its
routes. The loop found nothing, did nothing, and a loop that does nothing fails nothing.

**Where.** `tests/test_cloud_access.py`, function `api_routes`.

**How it showed.** Each walk also asserts how many routes it found. Two failed at once:
`assert 0 >= 8` in `test_every_admin_route_refuses_an_ordinary_user`. Without that line the
tests would have been green while checking nothing.

**The fix.** `api_routes` reads the list from `app.openapi()["paths"]`, the public description
of the API. Its blind spot is a route marked `include_in_schema=False`, so
`test_no_route_is_hidden_from_the_description_the_walks_read` forbids that. Then the walk was
proved able to fail: with the role check taken off the admin router by hand, it reported
`GET /v1/admin/answers answered 200`.

**Exercise.** `all(check(x) for x in [])` is `True` in Python. Why is that a danger in a test?

## 2. A 401 for the wrong reason (2026-11-26, caught by the test after it)

**In plain words.** The test for a stolen refresh token put the token into the test client's
cookie jar by hand. The jar filed it under a host name the request did not match and sent no
cookie at all. The service answered 401 "no cookie", and the test, which only looked for a
401, was content.

**Where.** `tests/test_cloud_auth.py`, first version of
`test_a_refresh_token_used_twice_ends_the_whole_session`.

**How it showed.** The next line of the same test failed, `assert 200 == 401`: the session
had not been ended, because no reuse had happened. The captured log said
`refresh refused: missing`.

**The fix.** The helper `refresh_with` sends the cookie as a header. One test also calls it
with a good token and expects 200, so a 401 from the helper means the token and not the helper.

**Exercise.** A test expects an error and gets one. What else should it check before that counts?

## 3. Two tabs would have signed their own user out (2026-11-26, found by reading, then reproduced)

**In plain words.** A refresh token works once, and a second use ends the session (that is how
a stolen token is noticed). But two tabs of one browser share one cookie, and both can refresh
in the same second. The slower tab's request is a "second use", so the first version ended the
session of an honest user.

**Where.** `src/prooflayer_cloud/db.py`, method `CloudDb.rotate`.

**How it showed.** It did not show in a failing test. The race test sent six requests at
once and checked only the answers (one 200, five 401), which were right. Reading `rotate`
beside that test gave the fault away: each of the five losers went on to end the session.
It was then reproduced on purpose:
`test_without_the_grace_the_slower_callers_end_the_session_of_the_fastest` switches the
grace off and finds `revoked_reason = "refresh_reused"` on the winner's session.

**The first fix, and why it was taken out again.** A second use within 10 seconds of the
first was refused without ending the session. An independent read of the code then showed
what that costs, by running it: a thief who uses the stolen token FIRST kills the owner's
access token; the owner's page refreshes at once, inside the 10 seconds; that refresh is
"a moment ago", so nothing ends, the owner's cookie is cleared, and the thief keeps the
session. The exception helped exactly the case the rule exists for.

**The fix now.** No grace. A second use ends the session, always
(`test_a_thief_who_refreshes_first_is_caught_when_the_owner_refreshes_seconds_later`), and a
session ends 30 days after sign-in. Two tabs refreshing in the same instant sign their user
out; that is written in the SPEC as a limit, and the front end has to refresh in one tab at
a time.

**Exercise.** The grace made one real annoyance go away. What question should have been
asked before adding it?

## 4. The new tests broke an old one through a shared database (2026-11-26, caught by the full run)

**In plain words.** The engine's tests have a database of their own and one of them asserts
that it holds the engine's tables and nothing else. The first version of the service's test
fixture put the service's tables into that same database. Run alone, each test file was
green. Run together, the service's tests ran first and left seven tables behind.

**Where.** `tests/cloud_fixtures.py`, fixture `cloud_url`. The test that failed:
`tests/test_prooflayer_store.py::test_postgres_the_migration_and_the_python_tables_agree`,
with `Extra items in the left set: 'users', 'user_answers', 'sessions', ...`.

**How it showed.** Only in the full run (`1 failed, 1055 passed`). The three new files alone
had passed several times.

**The fix.** The service's tests make their own database, `prooflayer_cloud_test`, and run
both migrations into it. The engine's test was not changed.

**Exercise.** Why can a test pass alone and fail in the full run? Name two kinds of thing
tests can share without saying so.

Notes 5 to 11 were found by a second, independent AI read of the code after the first commit.
Each has a test in `tests/test_cloud_review.py` that failed before the fix.

## 5. `create-admin` handed the admin role to whoever registered the email first (2026-11-26)

**In plain words.** Sign-up is open and no email is confirmed. `create-admin EMAIL` found an
existing account, said "promoted", kept THAT account's password and threw the operator's
away. Whoever had signed up with the operator's address became the admin.
**Where.** `src/prooflayer_cloud/__main__.py`, `create_admin`.
**How it showed.** The reviewer ran it: the operator's password got 401, the attacker's got
200 with role `admin`. **The fix.** `create_admin` never changes an existing account;
`promote_admin` is a separate command and says the account keeps its password.
**Exercise.** Why was "be helpful and promote the account" the wrong default here?

## 6. A header reset every per-address rate limit (2026-11-26)

**In plain words.** The code never reads `X-Forwarded-For`, and a comment said so. But uvicorn,
the server under it, by default believes that header from any caller on the same machine and
puts its value where the application reads the caller's address.
**Where.** `src/prooflayer_cloud/__main__.py`, the old `uvicorn.run(...)` call.
**How it showed.** In the reviewer's run, with a new header value each time, 12 of 12 sign-ups passed a limit of 5.
With the fix undone by hand the test reports `[201, 201, 201] == [201, 201, 429]`.
**The fix.** `server_config` passes `proxy_headers=False`.
**Exercise.** The application code was right and the service was still wrong. Where else can
a default of a library decide what your program does?

## 7. The audit log was never written (2026-11-26)

**In plain words.** The code called `audit.info(...)` and the test saw the lines. In a real
run nothing set logging up, and Python drops lines below WARNING then. The test passed only
because the test tool raises the level itself. The admin LIST routes wrote no line at all.
**Where.** `src/prooflayer_cloud/__main__.py` (nothing configured), `app.py` (list routes).
**The fix.** `configure_logging()` in `serve`; an `admin list` line in the four list routes.
**Exercise.** What did the passing test actually prove, and what did it not?

## 8. Sign-out could leave the caller signed in (2026-11-26)

**In plain words.** Sign-out ended the session of the cookie and looked at the access token
only when there was no cookie. With two accounts in two tabs (one cookie, two tokens) the
tab that clicked "sign out" kept a working token.
**Where.** `src/prooflayer_cloud/app.py`, `sign_out`. **The fix.** Both sessions are ended.
**Exercise.** Which is the safer mistake for sign-out: ending one session too many or one too few?

## 9. A sign-in racing a switch-off left a sleeping session (2026-11-26, shown by ordering calls by hand)

**In plain words.** Sign-in read the account, then opened a session. If an admin switched
the account off between the two, the new session was not among those ended, and it woke up
when the account was switched on again. NOT reproduced with real simultaneous requests.
**Where.** `src/prooflayer_cloud/db.py`, `open_session`. **The fix.** It locks the user row
(`FOR SHARE`), checks `is_active` in the same transaction and opens nothing for an
inactive account.
**Exercise.** "Check, then act" is two steps. What can happen between them?

## 10. Text the database cannot store became a 500 (2026-11-26)

**In plain words.** A zero byte in an email or a question, half a character in a password,
or an email that grows when lower-cased, all passed validation and failed deeper down. The
answer was a 500, and the log line carried the statement's values (an email, a password hash).
**Where.** `src/prooflayer_cloud/schemas.py` (`Email`, `AskIn.question`, the passwords).
**How it showed.** Five requests in `test_text_the_database_cannot_store_...` answered
`internal_error`. **The fix.** Emails are printable ASCII; `storable()` refuses control
characters and half characters; the database engine is made with `hide_parameters=True`.
**Exercise.** Why is a 500 for bad input worse than a 422, even when nothing leaks?

## 11. Rate counters of made-up emails were never deleted (2026-11-26)

**In plain words.** A counter row was deleted only when the SAME key came back in a later
window. A made-up email never comes back, so its row stayed for good.
**Where.** `src/prooflayer_cloud/db.py`, `hit`. **The fix.** The first request of a window
deletes every row of an earlier window, whatever its key.
**Exercise.** Which cleanup rules depend on the thing being cleaned coming back?

## 12. A test that passed or failed by the order of three jobs (2026-11-26, step 18)

**In plain words.** A test queued three questions while the model was "down", then let the
model come back and expected the third question to be answered. It gave the pretend model ONE
reply. All three jobs had become due at the same moment, so which one the worker took first
was decided by their ids, and ids are random. When the third job came first the test passed.
When another came first, that job used the one reply, and the third met a pretend model with
nothing left to say.
**Where.** `tests/test_cloud_worker.py`, `test_with_the_model_down_the_breaker_opens_and_later_jobs_fail_fast`
(the product code was right: `db.py`, `claim_statement`, orders by `run_after`, `created_at`, `job_id`).
**How it showed.** It passed once, failed after an unrelated formatting run, then on three runs
in a row: failed, failed, passed. A test that changes its mind without a code change is the sign.
**The failing output.** `AssertionError: assert 'queued' == 'done'`, with the worker's log
line `job ... failed` above it (the pretend model raised `IndexError`: no reply left).
**The fix.** The test gives each of the three runs its own reply and no longer assumes an order.
Run six times in a row afterwards: 24 passed each time.
**Exercise.** The test's clock does not move unless the test moves it. Which other values in a
test are "the same moment" that would differ by milliseconds on a real system?

## 13. A cancel at the last moment left a document's chunks behind (2026-11-26, step 18)

**In plain words.** While a worker ingests a file it remembers the id of what it saved in the
engine, so it can remove that again if the job is taken away. The first version forgot the id
as soon as the work was done, BEFORE the result was written. If the owner cancelled in exactly
that gap, the result was refused (correct) and the clean-up found nothing to remove (wrong):
the chunks stayed in the engine's tables, belonging to no document.
**Where.** `src/prooflayer_cloud/worker.py`, `_ingest`, the line after
`self._beat(job, "finishing")` (line 293), which used to be `self._saved.pop(job["job_id"], None)`.
**How it was found.** By reading `run_once` after writing it, not by a test. The existing
cancel test cancelled DURING the save and passed.
**Reproduced.** `tests/test_cloud_worker.py`, `test_a_cancel_after_the_last_sign_of_life_still_removes_what_was_saved`:
the cancel is made right after the last sign of life. With the old line put back:
`AssertionError: saved chunks were left behind` (`assert 1 == 0`).
**The fix.** `_ingest` no longer forgets the id. `run_once` forgets it in a `finally`, after
the job has reached an end state, and `_lost` and `_failed` remove the chunks when nobody
wants them. The test passes.
**Exercise.** `finally` runs whether the `try` ended well or badly. Why is that the right
place to forget something, and the wrong place to decide whether to delete it?

## 14. Two tests that failed for a reason of their own (2026-11-26, step 18)

**In plain words.** Twice a new test failed and the product code was fine. (a) The retry test
moved the test clock forward an hour to show "nothing is left to run". The access token of
the test lives 15 minutes, so the next request got a 401, and the test died on
`KeyError: 'status'` while reading an error body as if it were an answer. (b) The test for
note 13 read `owner_id` from an upload's response. That response does not carry the owner (on
purpose), so the hook raised `KeyError` inside the worker, the worker recorded
`Internal error (KeyError).` and queued the job again, and the test failed with
`assert 'queued' == 'cancelled'` in BOTH versions of the code.
**Where.** `tests/test_cloud_queue.py` (the clock now moves 600 s) and `tests/test_cloud_worker.py`
(the owner comes from the sign-up).
**Why it matters.** In (b) the plan was "see the test fail on the old code, pass on the new".
It failed on both, and only reading the failure showed that it was failing for its own
reason. Had the old code been checked alone, a broken test would have been taken as proof.
**Exercise.** A test fails with `KeyError` on a response body. What is the first thing to print?

## Notes 15 to 21: what a second read found in step 18's first commit (2026-11-26)

An independent AI read the committed code (fc87221) and ran nothing. Each fault below was then
reproduced here with a test that failed before its fix, except where it says otherwise. All the tests
are in `tests/test_cloud_review18.py`.

## 15. A late worker's clean-up could empty a document that was alive

**In plain words.** The engine makes a document's id from its owner and its BYTES. Delete a document
and upload the same file again, and the new document has the same engine id as the old one. A worker
still busy with the OLD document's job then finds "my job is gone", cleans up "what I saved", and
removes the chunks the new document is made of. The new document says `done` and holds nothing.
**Where.** `src/prooflayer_cloud/worker.py`, `_drop_saved` (line 233), called from `_lost`.
**The failing test.** `test_a_late_worker_does_not_remove_the_chunks_of_the_same_file_uploaded_again`.
**The fix.** The worker remembers the file's checksum beside the engine id and looks before it deletes:
if the same bytes are held by another record of that owner, or by this record and finished, it leaves
them. That is two steps and not one transaction, so a very narrow gap remains.
**Exercise.** Two things share an id on purpose here. What must every "delete by id" then ask first?

## 16. A wrong key was stored as "the model had no answer"

**In plain words.** The engine reports EVERY model failure as an answer that abstains. The worker
retried only "could not connect" and "timed out". A model server that refuses the request (HTTP 401
for a wrong key) is neither, so the job ended `done` with a stored non-answer and was never tried again.
**Where.** `src/prooflayer_cloud/worker.py`, `_ask`, the check after `self.engine.ask(...)` (line 398).
**The failing test.** `test_a_model_server_that_refuses_the_request_is_not_stored_as_an_answer`.
**The fix.** `GuardedClient` records the last model error of any kind (`last_error`); the worker
treats unreachable, timed out, circuit open and refused as "not an answer": retry, then `failed`.
**Exercise.** Which model failures would give the same result if tried again, and which would not?

## 17. The owner was shown the model server's address

**In plain words.** The job's `error` was the model client's own message, which names the server's
URL and can quote 300 characters of its reply. A user has no use for either, and a reply to a wrong
key can echo the key.
**Where.** `src/prooflayer_cloud/worker.py`, `public_message` (line 93); `src/prooflayer_cloud/model_client.py`, `_refusal`.
**The failing test.** `test_the_owner_is_not_shown_the_address_of_the_model_server`.
**The fix.** One plain sentence per kind of failure for the owner; the full error to the log.
**Exercise.** An error message has two readers. Who are they, and what does each need?

## 18. One odd reply could jam the circuit breaker for good

**In plain words.** After its wait the breaker lets ONE trial call through and notes "a trial is on its
way". The note was cleared when the call succeeded or failed with a model error. If the call died of
anything else (a bug while reading the reply), the note stayed, and every later call was refused with
"Next try in 0 s" until the worker was restarted.
**Where.** `src/prooflayer_cloud/model_client.py`, `GuardedClient.complete` (line 159), `CircuitBreaker.abandoned`.
**The failing test.** `test_an_unexpected_error_in_the_trial_call_does_not_jam_the_breaker`.
**The fix.** Any other exception gives the trial slot back and counts nothing.
**Exercise.** A flag is set before a call and cleared after it. Name every way the "after" can be skipped.

## 19. A database error while writing the result ended the worker

**In plain words.** Deleting a document locked the document's row and then its job's row. The worker
locks the job first and then the document. Two transactions taking the same two locks in opposite
orders can each wait for the other; PostgreSQL then ends one of them with an error. If that was the
worker's write of a finished job, the error left `run_once` through the one branch that had no handler.
**Where.** `src/prooflayer_cloud/db.py`, `delete_document` (line 516); `src/prooflayer_cloud/worker.py`, `run_once`, the
`else:` branch (line 191).
**The failing test.** `test_a_database_error_while_writing_the_result_does_not_crash_the_worker`
(the error is put in by hand; a real deadlock was NOT produced).
**The fix.** Delete now takes the job first, like everybody else. The worker logs a failed write and
leaves the job to the sweeper. The lock ORDER itself has no test.
**Exercise.** Why does "everybody takes the locks in the same order" make a deadlock impossible?

## 20. Chunks of a try that failed later outlived a delete

**In plain words.** Try 1 saved the chunks and then failed while making vectors. The job waited for
its next try. The owner deleted the document. No worker was running the job (nobody to clean up), and
the record had no engine id yet (the route had nothing to delete by). The text stayed in the engine.
**Where.** `src/prooflayer_cloud/worker.py`, `_failed` (line 199); `src/prooflayer_cloud/app.py`, `delete_document` (line 410).
**The failing test.** `test_chunks_saved_by_a_try_that_failed_later_do_not_outlive_a_delete`.
**The fix.** A failed try removes what it saved, also when it will be tried again. The delete route
works the engine id out from the owner and the checksum instead of reading it from the record.
**Exercise.** Which is safer to rely on when cleaning up: a note that something was made, or a way
to work out its name from scratch?

## 21. Two smaller ones

**The claims route returned the engine's answer id.** `src/prooflayer_cloud/app.py`, `answer_claims`: the stored body was
unpacked AFTER `answer_id`, so its own `answer_id` won. Test:
`test_the_claims_route_names_the_services_answer_id_not_the_engines`. Fixed by the order.
**A duplicate upload racing a delete of the same file.** `src/prooflayer_cloud/db.py`, `_create_upload`: the insert found a
duplicate, the delete committed, the select found nothing and `.one()` raised (a 500); and the delete
route removed the file the new upload had just written. Changed: the upload is tried again, and the
delete looks for a new holder of the same bytes first. NOT reproduced and NOT tested: it needs two
requests timed to the millisecond.
**Exercise.** In `{"a": 1, **other}`, which value of `a` wins when `other` has one too?


## 22. An error from one form shown under another (2026-11-26, seen in a screenshot)

**In plain words.** Sign-in and sign-up are one React component in two modes. React keeps a
component's state for as long as the same component stays at the same place on the page. So
after a refused sign-in, a click on "Create one" changed the heading and kept everything else:
the email, the password, and the error. The page then read "The account was not created. The
email or the password is wrong." Nothing had been tried; the sentence was false.

**Where.** `cloud/web/src/App.tsx`, function `App`, where `<SignInScreen>` is rendered.

**How it showed.** In the first picture the tour took of the sign-up form
(`benchmarks/cloud/web_tour.sh`). No test had failed: the unit tests rendered the inspector and
the client, not two forms one after the other.

**The failing test.** `src/App.test.tsx`, "does not carry a refused sign-in over to the form that
creates an account". It failed with the alert still on the page.

**The fix.** `key={"sign-up" or "sign-in"}` on the component. A different key tells React "this
is another thing": it throws the old one away with its state and starts a new one.

**Exercise.** The email typed in one form could be useful in the other. How would you keep the
email and still drop the password and the error?

## 23. A field name that was guessed, and a test that agreed with the guess (2026-11-26, caught by `tsc`)

**In plain words.** The client turns the service's error body into an `ApiError`. Its first
version read `details[].message`. The service calls that field `problem`. The unit test passed
all the same, because the test's pretend error body was written by the same hand with the same
wrong name: the code and the test agreed with each other and both disagreed with the service.

**Where.** `cloud/web/src/api/client.ts`, function `toError`.

**How it showed.** `pnpm run typecheck`: `Property 'message' does not exist on type
'{ field: string; problem: string; }'`. That type is generated from the service's own schema.

**The fix.** `d.problem`, in the code and in the test's pretend body.

**Exercise.** A test that makes up the other side's data can only show that the code does what
its author believed. Name two things in this repository that tie the front end to what the
service really sends.

## 24. Three smaller ones from the same pictures

- The checker's reasons sat below the quoted passage. A passage can be a screen long, so the
  reasons were out of sight in the picture. They now come first (`EvidenceInspector.tsx`).
- "Keep" in the delete question removed the two buttons the keyboard was on, and the focus fell
  back to the top of the page. It now returns to "Delete", and the question opens with the
  focus on "Keep", not on "Yes, delete" (`DocumentsScreen.tsx`, `DeleteButton`).
- `web_tour.sh` died with "unexpected end of file": an apostrophe inside
  `"${NAME:-the engine's address}"` opens a quoted string in bash, even between double quotes.
  `bash -n script.sh` finds this without running anything.

## 25. An expert figure that the withholding rule did not know about (2026-11-26, found on the real files)

**In plain words.** The dashboard has a rule: a figure measured against the expert labels is
shown only with the limits the result file records beside it. The code withheld the expert
SCORE when a file had no limits. It forgot that a result holds a second figure measured against
the same labels: the LLM judge's agreement with the expert (kappa). A system with no checker of
its own (a retriever) has no expert score, so its result records no limits, but the judge's
kappa is still in the file. Three of the 26 registered runs are like that.

**Where.** `src/prooflayer_cloud/dashboard.py`, function `_provisional`, which passed only "was
the expert score withheld" on to `_judge`.

**How it showed.** Not as a wrong page. The response model `RunOut` has a check of its own
(`_refuse_expert_without_limits`) that refuses to build a body with an expert figure and no
limits. A loop over every registered run failed on three of them with "expert figure(s) without
the limits beside them: judge.kappa.all_expert_labels, ...". Over HTTP that would have been a 500.
The tests on the tiny dataset had all passed: it has no judge labels.

**The failing test.** `tests/test_cloud_dashboard.py`,
`test_the_judges_agreement_with_the_expert_is_an_expert_figure_too`. It failed with the same
error. Its two result files are a real run with two blocks rewritten by hand to the shape of
the real files; the docstring says so.

**The fix.** `judge_withheld`: the kappa is shown only when `limits_of(result)` finds limits.
Otherwise it is the words "not shown: nothing recorded to read beside it (reason)".

**Exercise.** The check in the model turned a wrong page into an error. Why is a rule written
twice (once where the data is prepared, once where the answer is built) worth the extra code here?

## 26. "This run has no such figure", about a figure the run has (2026-11-26, seen in a screenshot)

**In plain words.** In a comparison, the side whose expert score is withheld showed the reason
in the first row and "this run has no such figure" in the next two (precision and recall). The
file has those figures. They are withheld. The page said something false.

**Where.** `src/prooflayer_cloud/dashboard.py`, `compare_runs`. The withheld copy of a result
holds one expert line (the reason), so `evalbench.compare` found nothing for the other rows.

**How it showed.** In picture `09-compare-one-side-withheld.png` of the tour
(`benchmarks/cloud/dashboard_tour.sh`).

**The failing test.** `test_a_comparison_withholds_the_expert_figure_of_the_side_that_has_no_limits`
now asserts that all three expert rows of that side carry the words. With the fix taken out it fails.

**The fix.** `half(...)` in `compare_runs` fills an empty expert cell of a withheld side with
the withheld words.

**Exercise.** "Absent" and "not shown" look the same in a table cell. Find another place in
this project where the two must not be confused.

## 27. Three smaller ones from the dashboard's pictures

- The list of runs was cut off at the right edge: a setting value is a long path with no space
  to break at, and the table grew wider than its card. The settings are now folded away
  (`<details>`, "3 setting(s)") and wrap anywhere (`EvaluationScreen.tsx`, `Settings`).
- A run id was broken over three lines. It is one word: `white-space: nowrap`.
- In a comparison, the table "What was different between the two runs" ran out of its card: a
  checksum of 64 characters has no place to break. The two comparison pictures were 1381 and
  1431 pixels wide in a window of 1360, which is how it was noticed before it was seen. Fixed
  columns and `overflow-wrap: anywhere` (`.settings-table`).
- "Items with an expert label: 0" on a run of a retriever read as "the dataset has no labels".
  The number in the file is how many items THIS RUN scored against a label. The line now says so.
- `evalbench run` without `--label-facts` still finds the facts file (it has a default path). The
  tour's "run without limits" therefore had limits, and the picture named "withheld" showed a
  score. The tour now makes that run through the library, `run(dataset, adapter)`.

## 28. Two spans for one request, and a trace id chosen by the caller (2026-11-26, found by a test)

**What happened, in plain words.** The service got its own request span in step 21
(`TraceMiddleware`). The first test that looked for "the span of this request" found two spans
with the same name. The second one came from FastAPI itself: this FastAPI version (0.163.2)
traces every request on its own as soon as the process has tracing set up. Nobody had asked
for it. Reading its code showed something worse than a double span. It starts its span from
whatever the caller sent in two headers: `traceparent` ("continue this trace") and `baggage`
("carry these values along"). So any caller could (a) hang its requests under a trace id of
its choosing, and (b) put values into our spans. Inside a job, "who is the owner" travels as
baggage and is copied onto every span, and the usage table charges a model call to the owner
on its span. The web process makes no model call today, so nothing was charged wrongly; the
door was open all the same.

**Where.** `.venv/.../fastapi/applications.py`, `FastAPI.__call__` (it wraps the whole
application in `NativeTelemetry` when a tracer provider is configured) and
`fastapi/telemetry/_asgi.py`, `NativeTelemetry.__call__`, the line
`parent = propagate.extract(Headers(scope=scope), ...)`. On our side:
`src/prooflayer_cloud/app.py`, `create_app`, the `FastAPI(...)` call.

**How it was reproduced.** `tests/test_cloud_telemetry.py`,
`test_two_requests_are_two_traces_and_what_a_caller_sends_is_not_followed`: one request with
`traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-...` and `baggage: prooflayer.owner_id=somebody-else`.
Before the fix the test failed with the caller's id among the trace ids of the finished spans:
`assert '4bf92f35...' not in {'3bece193...', '4bf92f35...', 'b124f89d...', 'bd0e14e4...'}`
(four trace ids for two requests).

**The fix.** `FastAPI(..., telemetry={"tracing": False})`. The one span of a request is ours,
started with `context=Context()`: an empty context, so it has no parent and carries nothing the
caller sent. After the fix the test passes: two requests, two spans, two trace ids, no owner on
either. What is lost: FastAPI's small spans for dependencies, the endpoint and serialization.

**What to take from it.** A library can start doing something new when ANOTHER package is
configured. The test that caught it did not look for this fault; it counted spans and the count
was wrong. "Exactly one" is a stronger check than "at least one".

**Exercise.** In `create_app`, remove `telemetry={"tracing": False}` and run
`.venv/bin/pytest tests/test_cloud_telemetry.py -k two_requests`. Read the four trace ids in the
failure. Which two belong to our middleware, and why does the caller's id appear only once?

## 29. The worker's container could not read its own model, and every browser test still passed (2026-11-26, found by looking inside the image)

**What was wrong, in plain words.** The worker image holds the embedding model: the file that turns a
passage into numbers so that search by meaning works. In the first image the worker's user could not
open the folder the model was in. The engine treats "cannot find the model" as "no model installed", and
the worker then carries on without it: it saves no vectors and searches by keyword only. Nothing failed.
The document still turned to "done", the question was still answered, and 11 of 11 browser tests passed.

**Where.** `deploy/app.Dockerfile`, stage `worker`, the two `ADD` lines (lines 84 and 88 today). They had `--chmod=0444`
("everyone may read, nobody may write"). Docker put that mode on the files AND on every folder it had to
create on the way. For a file, 0444 means readable. For a folder, reading its list of names is not
enough: to open anything inside it you need the "enter" bit (the `x` in `drwxr-xr-x`), and 0444 does not
have it. Not even the folder's owner gets in.

**How it was found.** Not by a test. A command meant to measure the model folder's size printed
`Permission denied` for `/home/app/.cache/huggingface`. Then:

```
$ docker run --rm prooflayer-worker:local ls -ld /home/app/.cache
dr--r--r--. 1 app app 22 Nov 26 16:18 /home/app/.cache
$ docker run --rm prooflayer-worker:local python -c "from prooflayer.retrieve.embedder import OnnxEmbedder; OnnxEmbedder()"
prooflayer.retrieve.embedder.ModelNotInstalled: BAAI/bge-small-en-v1.5 is not in the Hugging Face cache
```

**The check that now fails when this comes back.** Two, because the tests in `tests/` cannot see inside
an image:

1. In the Dockerfile, as the worker's user: `RUN python -c "... OnnxEmbedder() ..."`. If the model cannot
   be loaded the image cannot be built. The same command was seen failing on the old image (above).
2. In `deploy/e2e/run.sh`, after the browser tests: the number of rows in `chunk_vectors` must be at
   least 1. After the fix it printed `rows in chunk_vectors: 2`. This second check was NOT seen failing:
   the old containers had been removed before it was written.

**The fix.** No `--chmod` on the `ADD` lines. The folders get the usual mode, and `chown -R` hands them to
the worker's user. Checked: the build printed "the embedding model loads", the tests passed again, and
the worker's memory after the tests read 286 MiB on the old image and 526 MiB on the fixed one (one
reading each), which fits a model now being loaded.

**What it says about the tests.** "The page works" and "search by meaning works" are different claims.
A fallback that keeps things running also keeps a missing part out of sight. The same holds outside
containers: a worker started on a machine without the model behaves the same way.

**Exercise.** In a scratch folder run `mkdir -p a/b && touch a/b/file && chmod 444 a && ls a ; cat a/b/file`.
Which of the two commands works, and why? Then `chmod 555 a` and try again. (Clean up: `chmod 755 a && rm -r a`.)
