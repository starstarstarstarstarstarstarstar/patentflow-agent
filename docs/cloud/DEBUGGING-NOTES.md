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

**The fix.** A second use within `refresh_reuse_grace_s` (10 seconds) of the first is refused
and the session is left alone. Later than that, the session ends as before. Both sides are
tested: `test_a_second_use_moments_later_is_refused_without_ending_the_session`.
What it costs: a thief who replays a token within those 10 seconds is refused without the
session being ended.

**Exercise.** Why does the slower tab still get a 401 and not a new pair of tokens?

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
