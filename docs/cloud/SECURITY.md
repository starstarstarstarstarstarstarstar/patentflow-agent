# ProofLayer Cloud: controls, and the test for each

This page lists the controls of ProofLayer Cloud (`src/prooflayer_cloud/`, `cloud/web/`, `deploy/`)
and, for each one, the automated test that exercises it. A passing test shows the behaviour in that
test, with the inputs of that test, and nothing more. Nobody but an AI has reviewed this code. No
person has read it, attacked it or run it for real users. The last section says what is not covered.

How to read the tables:

- A test is named by its file, two colons and its function. Run one with
  `.venv/bin/pytest FILE -k FUNCTION`. They need the local PostgreSQL container
  (`bash deploy/dev/pg.sh up`); without it the database tests SKIP, and a skip is not a pass.
- "no test" means what it says: the control is in the code and nothing automated checks it.
- The last column is the part people tend to assume and the test does not show.
- The threat model these controls answer is `docs/cloud/SPEC.md` section 5. Read it first.

## 1. Sign-in and sessions

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| Passwords are stored as argon2id hashes, never as text | `security.py` (`Passwords`), `db.py` (`create_user`) | `tests/test_cloud_auth.py::test_sign_up_makes_a_user_and_stores_an_argon2id_hash` | That the cost settings are strong enough for a given attacker. They are settings with a floor, not a measurement |
| Weak hashing settings are refused at start | `settings.py` | `tests/test_cloud_hardening.py::test_settings_refuse_an_open_cors_origin_a_non_postgres_url_and_weak_hashing` | Nothing about hashes already stored |
| A hash made with weaker settings is remade at the next sign-in | `security.py`, `app.py` (sign-in) | `tests/test_cloud_auth.py::test_a_hash_made_with_weaker_settings_is_remade_at_sign_in` | Accounts that never sign in again keep the old hash |
| A wrong password, an unknown email and a switched-off account get the same answer | `app.py` (sign-in) | `tests/test_cloud_auth.py::test_a_wrong_password_and_an_unknown_email_get_the_same_answer` | The same answer in TIME. An unknown email is given the same argon2 work through a decoy hash (`security.py`); no test times it |
| Nobody can sign up as admin; unknown fields are refused | `schemas.py` (`SignUpIn`) | `tests/test_cloud_auth.py::test_nobody_can_sign_up_as_admin` | |
| One email is one account, whatever the capitals | `db.py` (`create_user`) | `tests/test_cloud_auth.py::test_the_same_email_in_other_capitals_is_refused` | Sign-up answers 409 for a taken email, so it tells whether an email has an account (SPEC section 5) |
| The access token is in the body, the refresh token only in a cookie that is `HttpOnly`, `Secure`, `SameSite=strict`, path `/v1/auth` | `app.py` (sign-in), `security.py` | `tests/test_cloud_auth.py::test_sign_in_gives_an_access_token_in_the_body_and_the_refresh_token_in_a_cookie` | What a browser does with those attributes. The test reads the header text |
| Tokens are stored as SHA-256 only; a copy of the database signs nobody in | `db.py`, `security.py` | `tests/test_cloud_auth.py::test_tokens_are_stored_as_hashes_only` | |
| An access token stops working after its time (15 minutes by default) | `db.py` (`session_of_access`) | `tests/test_cloud_auth.py::test_an_access_token_stops_working_when_its_time_is_up_and_refresh_gives_a_new_one` | The clock in the test is moved by hand |
| A refresh replaces both tokens; the old access token dies | `db.py` (`rotate`) | `tests/test_cloud_auth.py::test_refresh_replaces_both_tokens_and_the_old_access_token_dies` | |
| A refresh token used twice ends the whole session, with no grace period | `db.py` (`rotate`) | `tests/test_cloud_auth.py::test_a_refresh_token_used_twice_ends_the_whole_session` and `tests/test_cloud_review.py::test_a_thief_who_refreshes_first_is_caught_when_the_owner_refreshes_seconds_later` | Until the owner's browser next refreshes, a thief can use the session (SPEC section 5) |
| Two refreshes with one token at the same moment give one new pair | `db.py` (`rotate`, row lock) | `tests/test_cloud_auth.py::test_two_refreshes_with_one_token_at_the_same_moment_give_one_new_pair` | Two threads in one process, not two servers |
| A refresh token stops working after its time | `db.py` | `tests/test_cloud_auth.py::test_a_refresh_token_stops_working_when_its_time_is_up` | |
| A session ends at its maximum age however often it is refreshed | `db.py`, setting `session_max_age_s` | `tests/test_cloud_review.py::test_a_session_ends_at_its_maximum_age_however_often_it_is_refreshed` | Old rows in `sessions` are never deleted |
| An access token is not accepted as a refresh token, nor the other way round | `security.py`, `db.py` | `tests/test_cloud_auth.py::test_one_kind_of_token_is_not_accepted_as_the_other` | |
| Sign-out ends the access token and the refresh token at once | `app.py` (sign-out) | `tests/test_cloud_auth.py::test_sign_out_ends_the_access_token_and_the_refresh_token_at_once`, `tests/test_cloud_auth.py::test_sign_out_with_only_the_access_token_works_too`, `tests/test_cloud_review.py::test_sign_out_ends_the_session_of_the_cookie_and_the_session_of_the_token` | |
| Sign-out everywhere ends every session of that user and nobody else's | `db.py` | `tests/test_cloud_auth.py::test_sign_out_all_ends_every_session_of_the_user_and_nobody_elses` | |
| A switched-off account is out at once and cannot come back; the account is looked up on every request | `db.py`, `app.py` | `tests/test_cloud_auth.py::test_a_switched_off_account_is_out_at_once_and_cannot_come_back` and `tests/test_cloud_review.py::test_no_session_is_opened_for_an_account_that_was_just_switched_off` | The race was shown by ordering the calls by hand (cloud DEBUGGING-NOTES 9), not by real concurrency |
| `create-admin` never changes an account that exists | `__main__.py` (`create_admin`) | `tests/test_cloud_review.py::test_create_admin_never_hands_admin_to_an_account_somebody_else_registered`, `tests/test_cloud_review.py::test_create_admin_twice_is_harmless_and_does_not_switch_an_account_back_on`, `tests/test_cloud_hardening.py::test_create_admin_makes_an_admin_who_can_sign_in` | `promote-admin` trusts the operator: whoever knows that account's password is an admin afterwards |

## 2. Authorization and keeping users apart

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| Every route outside the public list refuses a caller without a token | `app.py` (router groups `signed`, `admin`) | `tests/test_cloud_access.py::test_every_route_outside_the_public_list_refuses_a_caller_without_a_token` | |
| The walk over the routes misses none | `app.py` | `tests/test_cloud_access.py::test_no_route_is_hidden_from_the_description_the_walks_read` | A route that is kept out of the OpenAPI description on purpose would be missed; the test fails if one is |
| The owner is in the SQL of every read and delete; another user's id and a missing id give the same 404 | `db.py` (`_owned`, `delete_document`) | `tests/test_cloud_access.py::test_a_user_gets_nothing_of_another_user_on_any_route` | Routes added later are covered only because the test walks the route list |
| The passages of a document are for its owner only | `app.py`, `db.py` | `tests/test_cloud_web.py::test_the_owner_can_read_the_passages_of_a_document_and_nobody_else_can` | |
| Two users with the same file have two documents | `db.py`, `storage.py` | `tests/test_cloud_uploads.py::test_two_users_with_the_same_file_have_two_documents` | |
| A question is answered from the asker's documents only | `worker.py` (`_ask`, one engine collection per user) | `tests/test_cloud_worker.py::test_a_worker_only_ever_searches_the_documents_of_the_one_who_asked` | The engine's own tables have no owner column. Tested for the keyword and hybrid search the worker uses, with a pretend model |
| Every admin route refuses an ordinary user | `app.py` (`admin` router) | `tests/test_cloud_access.py::test_every_admin_route_refuses_an_ordinary_user`, `tests/test_cloud_dashboard.py::test_only_an_admin_reads_the_dashboard`, `tests/test_cloud_telemetry.py::test_usage_is_for_admins_only` | |
| An admin reads other users' rows through the admin routes only | `app.py`, `db.py` (`admin_*`) | `tests/test_cloud_access.py::test_an_admin_reads_every_users_things_through_the_admin_routes_only` | |
| Every admin read is written to the audit log | `app.py`, `__main__.py` (`configure_logging`) | `tests/test_cloud_access.py::test_an_admin_read_of_another_users_document_is_written_to_the_audit_log`, `tests/test_cloud_review.py::test_an_admin_list_of_everybodys_rows_is_written_to_the_audit_log`, `tests/test_cloud_review.py::test_the_audit_lines_are_written_when_the_server_is_run` | The log is a stream of lines. Nothing stores it, signs it or stops an operator from deleting it |
| An admin cannot change their own account | `app.py` | `tests/test_cloud_access.py::test_an_admin_can_promote_a_user_but_cannot_change_their_own_account` | |
| Removing an account removes what it owned | `db.py` | `tests/test_cloud_access.py::test_removing_an_account_removes_what_it_owned` | |
| The dashboard opens `<folder>/<run id>.json` and never a path that a registry line names | `dashboard.py` | `tests/test_cloud_dashboard.py::test_the_service_opens_no_path_that_a_registry_line_names` | |

The same separation is also checked once through the real page: the browser test
`cloud/web/e2e/cloud.spec.ts` ("a second user cannot see the first user's document") signs up two
users against the running containers and checks that the second one's list is empty and that the
first one's document cannot be opened. It is one run with one browser, not a search for ways round.

## 3. Input validation and uploads

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| Strict models at sign-up: bad email, short or odd password, unknown field are a 422, and the value sent is not echoed back | `schemas.py` | `tests/test_cloud_hardening.py::test_sign_up_refuses` | No check of a password against lists of leaked passwords |
| Strict models at ask | `schemas.py` | `tests/test_cloud_hardening.py::test_ask_refuses` | |
| Ids must have the right shape; page numbers have limits | `app.py`, `schemas.py` | `tests/test_cloud_hardening.py::test_a_bad_id_or_page_is_refused` | |
| An admin change must say what to change | `schemas.py` | `tests/test_cloud_hardening.py::test_an_admin_change_must_say_what_to_change` | |
| Text the database cannot store (a zero byte, half a character) is a 422, not a 500 | `schemas.py` (`storable`) | `tests/test_cloud_review.py::test_text_the_database_cannot_store_is_refused_as_bad_input_not_as_a_server_error`, `tests/test_cloud_queue.py::test_an_error_text_with_a_zero_byte_can_still_be_stored` | |
| The kind of a file is read from its bytes, never from its name; a refused file leaves nothing on disk | `app.py` (upload), `prooflayer.api.service.detect_media_type` | `tests/test_cloud_uploads.py::test_the_type_is_read_from_the_bytes_and_a_refused_file_leaves_nothing` | That a file of an accepted kind is harmless. The parser reads it with no sandbox |
| The name the sender typed is never a path | `storage.py` | `tests/test_cloud_uploads.py::test_the_name_the_sender_typed_is_never_a_path` | |
| A stored file is mode 0600 in a folder of mode 0700, under the owner's id and the SHA-256 the server computed | `storage.py` | `tests/test_cloud_uploads.py::test_an_upload_is_stored_for_its_owner_with_its_checksum_and_queues_a_job` | Files are not encrypted on disk |
| A file over the limit (25 MiB) is refused, by the stated length and by the counted bytes | `middleware.py` | `tests/test_cloud_uploads.py::test_a_file_over_the_limit_is_refused_with_and_without_a_length_header` | An upload is held in memory while it is checked |
| One account cannot store more than its quota (500 MiB) | `app.py`, `db.py` | `tests/test_cloud_uploads.py::test_one_account_cannot_store_more_than_its_quota` | The quota is "look, then insert": uploads arriving together can pass it by the files in flight |
| An upload without a token is refused and stores nothing | `app.py` | `tests/test_cloud_uploads.py::test_an_upload_without_a_token_is_refused_and_stores_nothing` | |
| Deleting a document removes the record, the file and the chunks | `app.py`, `worker.py`, `storage.py` | `tests/test_cloud_uploads.py::test_deleting_a_document_removes_the_record_the_file_and_the_chunks` | The retry of a duplicate upload against a delete has no test (section 11) |
| SQL goes through bound parameters only | `db.py` | no test | A rule kept by reading the code. Nothing searches the source for string-built SQL |

## 4. Rate limits and body limits

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| Sign-in is limited per account, whoever asks, and the window ends | `db.py` (`hit`), `app.py` (`limit`) | `tests/test_cloud_hardening.py::test_sign_in_is_limited_per_account_whoever_asks_and_the_window_ends` | Anybody can delay one person's sign-in by guessing on their email |
| An email with no account is counted the same way | `app.py` | `tests/test_cloud_hardening.py::test_the_limit_counts_an_email_with_no_account_the_same_way` | |
| Sign-in is limited per address across accounts | `app.py` | `tests/test_cloud_hardening.py::test_sign_in_is_limited_per_address_across_accounts` | The limits are fixed windows: up to twice the allowance can pass across the edge of two windows |
| Sign-up is limited per address | `app.py` | `tests/test_cloud_hardening.py::test_sign_up_is_limited_per_address` | |
| Ask is limited per user and per address | `app.py` | `tests/test_cloud_hardening.py::test_ask_is_limited_per_user`, `tests/test_cloud_hardening.py::test_ask_is_limited_per_address_across_users` | |
| Uploads are limited per user | `app.py` | `tests/test_cloud_uploads.py::test_uploads_are_rate_limited_per_user` | |
| The counter table holds no email address | `db.py` (`hit`) | `tests/test_cloud_hardening.py::test_the_counter_table_holds_no_email_address` | |
| Counters of keys that never come back are cleaned up | `db.py` | `tests/test_cloud_review.py::test_counters_of_keys_that_never_come_back_are_cleaned_up` | |
| A typed `X-Forwarded-For` header does not buy a fresh allowance | `__main__.py` (`server_config`) | `tests/test_cloud_review.py::test_a_forwarded_for_header_does_not_buy_a_fresh_rate_limit` | The app run another way (plain `uvicorn`) gets uvicorn's default back |
| A body over the limit (64 KiB, every route but the upload) is refused by its stated size and by its real size | `middleware.py` | `tests/test_cloud_hardening.py::test_a_body_over_the_limit_is_refused_by_its_stated_size_and_by_its_real_size` | |
| The larger limit is for the upload route only | `middleware.py` | `tests/test_cloud_uploads.py::test_the_larger_limit_is_for_the_upload_route_only` | |

No load test was run. The limits were tested by counting a handful of requests with a clock moved by
hand.

## 5. Jobs and the worker

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| Two workers never take the same job | `db.py` (`claim_statement`, `FOR UPDATE SKIP LOCKED`) | `tests/test_cloud_queue.py::test_two_sessions_at_once_never_get_the_same_job`, `tests/test_cloud_queue.py::test_eight_workers_racing_for_sixty_jobs_each_job_goes_to_exactly_one`, with the control `tests/test_cloud_queue.py::test_control_a_claim_without_a_lock_gives_one_job_to_both` | Threads and database sessions in one test process. Several worker PROCESSES under load were never run |
| A worker given up for dead cannot write its late result (every write carries the claim's lock token) | `db.py` (`_held`) | `tests/test_cloud_queue.py::test_a_job_whose_worker_died_is_recovered_by_the_sweeper`, `tests/test_cloud_queue.py::test_the_sweeper_leaves_a_job_alone_while_its_worker_shows_signs_of_life` | A kill during a database write was not tried |
| A late worker's clean-up does not remove the chunks of the same file uploaded again | `worker.py` | `tests/test_cloud_review18.py::test_a_late_worker_does_not_remove_the_chunks_of_the_same_file_uploaded_again` | |
| Chunks saved by a try that failed later do not outlive a delete | `worker.py` | `tests/test_cloud_review18.py::test_chunks_saved_by_a_try_that_failed_later_do_not_outlive_a_delete` | A worker killed after it saved chunks, whose job is then given up, still leaves them (SPEC section 5) |
| A failing job is tried again with longer waits, a capped wait, and a capped number of tries | `db.py` (`fail_job`) | `tests/test_cloud_queue.py::test_a_failing_job_is_tried_again_with_longer_waits_and_then_fails_cleanly`, `tests/test_cloud_queue.py::test_the_wait_between_tries_never_passes_the_cap`, `tests/test_cloud_queue.py::test_a_job_that_kills_its_worker_every_time_is_given_up_after_the_cap` | |
| A cancelled job is never run; a cancel while it runs discards the result and what it saved | `db.py` (`cancel_job`), `worker.py` | `tests/test_cloud_worker.py::test_a_queued_job_can_be_cancelled_and_is_then_never_run`, `tests/test_cloud_worker.py::test_cancelling_a_running_job_discards_its_result_and_what_it_saved`, `tests/test_cloud_worker.py::test_a_cancel_after_the_last_sign_of_life_still_removes_what_was_saved` | Cancel does not interrupt work in progress. A model call runs to its end |
| A bug in a job is retried and the owner is shown no internals | `worker.py` (`public_message`) | `tests/test_cloud_worker.py::test_a_bug_in_a_job_is_retried_and_shows_no_internals` | |
| A database error while writing a result does not end the worker | `worker.py` | `tests/test_cloud_review18.py::test_a_database_error_while_writing_the_result_does_not_crash_the_worker` | |
| The parser runs with limits | `worker.py` | no test | There are no limits: no sandbox, no page limit, no time limit for one parse (section 11) |

## 6. Model calls

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| After failures in a row the circuit opens and later calls fail at once, saying why | `model_client.py` (`CircuitBreaker`) | `tests/test_cloud_model_client.py::test_it_opens_after_failures_in_a_row_and_then_fails_fast_and_says_why`, `tests/test_cloud_worker.py::test_with_the_model_down_the_breaker_opens_and_later_jobs_fail_fast` | The breaker's memory is one worker process |
| After the wait one trial call goes through; a failed trial opens it again; nobody else passes while the trial is out | `model_client.py` | `tests/test_cloud_model_client.py::test_after_the_wait_one_trial_goes_through_and_success_closes_it`, `tests/test_cloud_model_client.py::test_a_failed_trial_opens_it_again_for_a_full_wait`, `tests/test_cloud_model_client.py::test_while_the_trial_is_out_nobody_else_is_let_through` | |
| An unexpected error in the trial call does not jam the breaker | `model_client.py` | `tests/test_cloud_review18.py::test_an_unexpected_error_in_the_trial_call_does_not_jam_the_breaker` | |
| A model server that refuses the request is not stored as an answer | `worker.py` | `tests/test_cloud_review18.py::test_a_model_server_that_refuses_the_request_is_not_stored_as_an_answer` | |
| The owner is not shown the address of the model server | `model_client.py` (`public_message`) | `tests/test_cloud_review18.py::test_the_owner_is_not_shown_the_address_of_the_model_server` | |
| A claim the checker did not support is withheld from the answer, and shown as withheld | `prooflayer.pipeline`, `worker.py` | `tests/test_cloud_worker.py::test_a_question_is_a_job_and_its_answer_claims_and_evidence_can_be_read_back` | How good the checker is. That is measured elsewhere and has known gaps (`docs/prooflayer/EVAL.md` section 7) |
| Text in a document cannot give the model instructions | nowhere | no test | Nothing defends against instructions planted in an uploaded document. The checker only drops claims whose quote is not in a passage |

## 7. Headers, CORS and cookies

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| Every kind of answer (200, 401, 404, 405, 422, 500) carries the headers (`nosniff`, a content policy of `default-src 'none'`, no referrer, `no-store`) and a request id; a 500 shows no detail of the bug | `middleware.py` (`security_headers`), `errors.py` | `tests/test_cloud_hardening.py::test_every_kind_of_answer_carries_the_security_headers_and_a_request_id` | These are the API's headers. The page's own content policy is set by the web server (section 10) |
| HSTS is sent only when the service is set up for HTTPS | `middleware.py` | `tests/test_cloud_hardening.py::test_hsts_is_not_sent_when_the_service_is_set_up_for_plain_http` | TLS itself: the process speaks plain HTTP and TLS belongs to what stands in front |
| CORS allows the one configured origin and no other; `*` is refused at start | `app.py`, `settings.py` | `tests/test_cloud_hardening.py::test_cors_allows_the_one_configured_origin_and_no_other`, `tests/test_cloud_hardening.py::test_settings_refuse_an_open_cors_origin_a_non_postgres_url_and_weak_hashing` | |
| The two routes that act on the cookie alone refuse a request started by another site | `app.py` (`same_origin_or_no_browser`) | `tests/test_cloud_auth.py::test_the_cookie_routes_refuse_a_request_started_by_another_site` | A caller that sends no `Origin` header at all is not a browser and is let through |
| The interactive docs page is off by default | `app.py`, setting `docs_enabled` | `tests/test_cloud_hardening.py::test_the_docs_page_is_off_by_default_and_the_description_names_the_token` | `/openapi.json` is public on purpose |
| The service refuses to start on a database without its tables | `app.py`, `db.py` | `tests/test_cloud_hardening.py::test_the_service_refuses_to_start_on_a_database_without_its_tables` | |

## 8. Logs and traces

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| The prompt and the model's reply are not on a model-call span | `prooflayer/tracing.py`, `prooflayer/generate/` | `tests/test_prooflayer_tracing.py::test_a_model_call_is_one_span_with_model_tokens_retries_and_time` | One span of one call is read. No test walks every span of a whole job for private text |
| The question is not on a search span | `prooflayer/retrieve/` | `tests/test_prooflayer_tracing.py::test_a_hybrid_search_is_one_span_with_one_span_of_each_part_inside` | The same limit: the spans of that one search |
| A caller cannot choose the trace id or join its request to another trace (`traceparent`, `baggage` are not followed) | `app.py` (`FastAPI(telemetry={"tracing": False})`), `telemetry.py` | `tests/test_cloud_telemetry.py::test_two_requests_are_two_traces_and_what_a_caller_sends_is_not_followed` | |
| An unexpected error keeps its trace id in the body, the header and the log, and its text stays in the log | `errors.py`, `telemetry.py` | `tests/test_cloud_telemetry.py::test_an_unexpected_error_keeps_its_trace_id_in_the_body_the_header_and_the_log` | |
| A database error does not carry the values that were sent | `db.py` (engine made with `hide_parameters`) | `tests/test_cloud_review.py::test_a_database_error_in_the_log_does_not_carry_the_values_that_were_sent` | The test reads the text of the exception, which is what gets logged. It does not read a log line |
| Spans go to the console unless an OTLP address or both Langfuse keys are set | `telemetry.py` | `tests/test_cloud_telemetry.py::test_the_console_is_the_default_and_the_others_need_to_be_configured`, `tests/test_cloud_telemetry.py::test_langfuse_is_used_only_when_both_of_its_keys_are_set` | Neither was ever sent anywhere. The tests only build the exporters |
| No password, token or email is written to a log line or a span | `app.py`, `telemetry.py` | no test | OBSERVABILITY section 2 states the rule for spans. Nothing automated searches the log output or all spans for these |

## 9. The front end (`cloud/web`)

These are vitest tests (run `pnpm test` in `cloud/web`), named here by file and title.

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| The access token is kept in memory and sent as a Bearer header | `src/api/client.ts` | `src/api/client.test.ts`, "keeps the token in memory and sends it as a Bearer header" | |
| The token is written nowhere a script could find it later (no browser storage) | `src/api/client.ts` | `src/api/client.test.ts`, "writes the token nowhere a script could find it later" | A script injected into the page can still use the token while the page is open (SPEC section 5) |
| The cookie is sent to the sign-in routes only | `src/api/client.ts` | `src/api/client.test.ts`, "sends the cookie to the sign-in routes only" | |
| One refresh at a time, however many requests found the token expired | `src/api/client.ts` | `src/api/client.test.ts`, "is replaced by ONE refresh, however many requests found it expired" | One tab. Two tabs are guarded by the browser's Web Locks, untested |
| The built bundle holds no secret of a known shape and no browser storage call | `scripts/check-bundle.mjs` | `pnpm run build && pnpm run check:bundle` (a script, not a test file) | A search for known shapes. It cannot show that a secret of an unknown shape is absent |
| Text from documents and from the model is put on the page as text | every screen (`dangerouslySetInnerHTML` is used nowhere) | no test | Kept by reading the code. No test feeds a passage with `<script>` in it to a screen |
| The admin screens are not offered to, and not loaded for, an ordinary user | `src/App.tsx`, the two admin screens | `src/screens/EvaluationScreen.test.tsx` and `src/screens/UsageScreen.test.tsx`, "is not offered to, and not loaded for, an ordinary user" | This is for tidiness only. The service decides who may read (section 2) |
| The page's types match the service's schema | `cloud/web/openapi.json` | `tests/test_cloud_web.py::test_the_front_ends_copy_of_the_schema_is_the_services_schema` | |

## 10. Containers and deployment (`deploy/`, `.github/workflows/`)

These tests read the files. They do not start a container. What was actually run is in
`docs/cloud/DEPLOY.md`.

| Control | Where it lives | The test that proves it | What the test does NOT show |
|---|---|---|---|
| Every image runs as a numbered user that is not root (uid 10001 for the service and the worker, 10002 for the web server) | `deploy/app.Dockerfile`, `deploy/web.Dockerfile`, `deploy/e2e/model.Dockerfile` | `tests/test_deploy_files.py::test_every_image_runs_as_a_numbered_user_that_is_not_root` | What a process could do after breaking out of its container. No image was scanned for known vulnerabilities |
| Every image has a healthcheck | `deploy/app.Dockerfile`, `deploy/web.Dockerfile`, `deploy/e2e/model.Dockerfile` | `tests/test_deploy_files.py::test_every_image_has_a_healthcheck` | That the check tells a stuck process from a working one |
| Compose publishes one port, the web server's, on 127.0.0.1:8650 only. The database and the service are reachable on the compose network only | `deploy/compose.yaml` | `tests/test_deploy_files.py::test_compose_publishes_one_port_on_this_machine_only` | The firewall of a real host |
| No password is in a tracked file. Passwords come from an env file made at first start with random values (`var/deploy/local.env`, git-ignored) | `deploy/compose.yaml`, `deploy/stack.sh` | `tests/test_deploy_files.py::test_compose_holds_no_password` | There is no secrets manager. The env file is a plain file on the host, readable by whoever can read that folder |
| The web server (Caddy) sends a Content-Security-Policy for the page and passes only `/v1/*` and `/health` on to the service | `deploy/Caddyfile` | `tests/test_deploy_files.py::test_the_web_server_sends_a_content_policy` | That the policy stops a given injected script. Nobody tried to get round it |
| `serve` believes `X-Forwarded-For` from one named proxy only (setting `PROOFLAYER_CLOUD_TRUSTED_PROXY`; by default from nobody), so the per-address limits see the browser's address behind the proxy | `__main__.py` (`server_config`), `settings.py` | `tests/test_deploy_files.py::test_forwarded_headers_are_believed_from_the_named_proxy_only`, and the default in `tests/test_cloud_review.py::test_a_forwarded_for_header_does_not_buy_a_fresh_rate_limit` | A wrong value of the setting (a whole network, or the wrong address) hands the header back to callers |
| The deploy job starts by hand only and stops without doing anything when its secrets are absent | `.github/workflows/deploy.yml` | `tests/test_deploy_files.py::test_the_deploy_job_is_manual_and_stops_without_secrets` | The job was never run. Nothing was deployed |
| The service image carries only what the service declares | `pyproject.toml` (extras) | `tests/test_cloud_hardening.py::test_everything_the_service_imports_is_declared_in_pyproject`, `tests/test_cloud_hardening.py::test_the_service_imports_no_application_and_the_harness_in_one_file_only` | These read the imports of the source. They say nothing about what else is installed in an image |
| The containers of the service, the worker and the web server start with no special rights (`cap_drop: ALL`, `no-new-privileges`), and the service's own files are read-only while it runs | `deploy/compose.yaml` | `tests/test_deploy_files.py::test_our_containers_start_without_special_rights` | The file says so. Seen once on the running containers: writing into the service's image folders was refused (`docs/cloud/DEPLOY.md` section 3). The database container is the stock image and starts as root |
| `docker build` is sent an allow-list of folders, so a private file cannot enter an image by accident | `.dockerignore` | `tests/test_deploy_files.py::test_the_images_are_built_from_an_allow_list` | That nothing private is inside the folders that ARE let in |
| The worker image cannot be built when the worker's user cannot load the embedding model; the two model files are refused when their SHA-256 differs | `deploy/app.Dockerfile` (the `RUN python -c` line and `ADD --checksum`), `deploy/e2e/run.sh` (the count of saved vectors) | no test in `tests/`: the build itself is the check | Found by hand, not by a test: `docs/cloud/DEBUGGING-NOTES.md` note 29 |
| CI neither deploys nor reads a secret; the integration job fails when the database tests were skipped | `.github/workflows/tests.yml` | `tests/test_deploy_files.py::test_ci_has_the_jobs_the_brief_names` | The workflows were checked with `actionlint` and never run on GitHub (nothing was pushed) |

## 11. What is not covered

Each line is a real limit. Where a document says more, it is named.

Review and testing as a whole

- No review by a person. Two reads by a second AI found 15 faults in steps 17 and 18
  (`docs/cloud/DEBUGGING-NOTES.md` notes 5 to 11 and 15 to 21); that is a reason to expect more, not
  a sign that none are left.
- No penetration test. No load test. No speed figure. Nothing was run behind a real proxy on a real
  host, and TLS was never run live: the deployment files were checked offline only.
- Two fixes of step 18 have NO test: the lock order (job row first, then its document or answer),
  and the retry of a duplicate upload that meets a delete.
- No image was scanned for known vulnerabilities, and no dependency audit runs in CI.
- No type checker runs on the Python code.

Accounts

- No email confirmation, no password reset, no route to change a password, no second factor, no
  check of a password against lists of leaked passwords.
- Sign-up answers 409 for a taken email, so it tells whether an email has an account.
- The per-account sign-in limit lets anybody delay one person's sign-in by guessing on their email.
- The rate limits are fixed windows: up to twice the allowance can pass across the edge of two
  windows.
- Two tabs of one browser that refresh in the same instant end their own session. The page guards
  this with Web Locks where the browser has them; untested.
- Old rows in `sessions` are never deleted. `promote-admin` trusts the operator.
- No test times sign-in for a known against an unknown email.

Documents and jobs

- An uploaded file is parsed by PyMuPDF inside the worker process: no sandbox, no page limit, no
  time limit for one parse, no virus scan. A file built to crash or stall the parser takes the
  worker down or holds it.
- An upload is held in memory while it is checked (up to 25 MiB a request). The quota can be passed
  by the size of the files in flight.
- Files are not encrypted on disk. There is no route that gives a file back.
- The engine's own tables have no owner column. One user's passages are kept out of another user's
  search by the worker alone. The engine also keeps a copy of each answer with no owner; no route
  of this service reads it.
- A worker killed after it saved chunks, whose job is then given up, leaves those chunks behind.
  No search reads them; nothing removes them.
- Cancel does not interrupt a running job. A parse or a model call that honestly takes more than
  30 minutes is taken for a dead worker.
- Several worker processes under load were never run. A kill during a database write was not tried.
- Nothing defends against instructions planted in a document for the model to follow.

Logs, traces and cost

- Langfuse and OTLP were never sent anywhere; a test only builds the exporters. No metrics.
- Nothing automated searches the log lines or every span for a password, a token or an email.
- The audit log is lines on the error stream. Nothing keeps, signs or ships it.
- The usage table only grows.

Front end

- Looked at by an AI in one browser at one window size. No person, no phone, no second browser, no
  screen reader.
- No test feeds markup inside a passage to a screen.
- The bundle check knows a fixed list of shapes.

Deployment

- No secrets manager. Passwords are in one env file on the host.
- No backup of the database or of the uploaded files was made, and no restore was tried.
- No firewall rules, no intrusion detection, no alerting on anything.
- The deploy job was never run. Nothing was deployed anywhere.
