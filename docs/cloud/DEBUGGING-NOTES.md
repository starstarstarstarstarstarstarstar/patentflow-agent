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
