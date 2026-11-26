"""The worker from end to end: an upload becomes a searchable document, a question becomes a
stored answer whose claims and evidence can be read back, and a cancel is honoured.

Real PostgreSQL, real files, the real engine. The two models are stand-ins (`cloud_jobs.py`).
"""

from __future__ import annotations

import pytest
from cloud_jobs import CALCINED, OTHER_PAPER, PAPER, QUESTION, Jobs, claim, drafted, model_down

from prooflayer_cloud.worker import collection_of


@pytest.fixture
def cloud(make_cloud, tmp_path):
    return make_cloud(data_dir=tmp_path, breaker_failures=2, breaker_reset_s=60.0)


@pytest.fixture
def jobs(cloud):
    made = Jobs(cloud)
    made.chunks_at_start = made.store.counts()["chunks"]
    yield made
    made.close()


def chunks_before(jobs) -> int:
    """Chunks in the engine's tables when the test began (other tests' documents stay there)."""
    return jobs.chunks_at_start


def ingested(jobs, client, headers, data: bytes = PAPER, **params) -> dict:
    document = jobs.upload(client, headers, data=data, **params).json()["document"]
    assert [job["status"] for job in jobs.drain()] == ["done"]
    return document


def ask(jobs, client, headers, replies: list, **body) -> dict:
    asked = client.post("/v1/ask", headers=headers, json={"question": QUESTION, **body})
    assert asked.status_code == 202, asked.text
    jobs.replies = replies
    return asked.json()


def test_an_upload_becomes_a_document_that_is_ingested_and_says_so(cloud, jobs):
    ada, client, headers = cloud.person("ada@example.org")
    uploaded = jobs.upload(client, headers).json()
    url = f"/v1/documents/{uploaded['document']['document_id']}/status"
    assert client.get(url, headers=headers).json()["job"]["status"] == "queued"

    (ended,) = jobs.drain()
    status = client.get(url, headers=headers).json()
    document, job = status["document"], status["job"]

    assert (ended["status"], job["status"], document["status"]) == ("done", "done", "done")
    assert (job["attempts"], job["error"], job["stage"]) == (1, None, None)
    assert job["started_at"] and job["finished_at"]
    assert document["pages"] >= 1 and document["chunks"] >= 1
    assert document["vectors"] == document["chunks"]

    # It is in the engine, in a collection that is this user's alone.
    row = cloud.rows("user_documents")[0]
    saved = jobs.store.get_document(row["engine_document_id"])
    assert saved is not None and saved.collection == collection_of(ada["user_id"])
    assert len(jobs.store.chunks_of(row["engine_document_id"])) == document["chunks"]


def test_a_question_is_a_job_and_its_answer_claims_and_evidence_can_be_read_back(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    document = ingested(jobs, client, headers, title="Nickel paper")
    made_up = claim("The pellets were calcined at 950 C.", "calcined at 950 C for 4 hours")
    asked = ask(jobs, client, headers, [drafted(CALCINED, made_up)])
    answer_url = f"/v1/answers/{asked['answer_id']}"

    # Before the worker ran: recorded, queued, no answer yet.
    waiting = client.get(answer_url, headers=headers).json()
    assert (waiting["status"], waiting["body"]) == ("queued", None)
    assert client.get(answer_url + "/claims", headers=headers).status_code == 409

    (ended,) = jobs.drain()
    assert ended["status"] == "done" and ended["kind"] == "ask"
    stored = client.get(answer_url, headers=headers).json()
    assert stored["status"] == "done" and stored["error"] is None

    # The claims: one kept and checked against the source, one made up and withheld.
    claims = client.get(answer_url + "/claims", headers=headers).json()
    assert (claims["abstained"], claims["support"]) == (False, "supported")
    (kept,) = claims["claims"]
    (dropped,) = claims["dropped"]
    assert kept["support"] == "supported" and kept["verifier"].startswith("rules/")
    assert kept["evidence"][0]["spans"], "a supported claim points at a place in the source"
    assert dropped["support"] != "supported" and "950" in dropped["statement"]
    assert "950" not in claims["text"]  # what was withheld is not in the answer's text

    # The evidence: the passage both claims quote, under MY document id, with the text the
    # model was shown, and for each quote whether it was found there.
    evidence = client.get(answer_url + "/evidence", headers=headers).json()
    (passage,) = evidence["passages"]
    assert (passage["document_id"], passage["title"]) == (document["document_id"], "Nickel paper")
    assert passage["shown_to_model"] is True and "calcined at 800 C" in passage["text"]
    assert set(passage["cited_by"]) == {kept["claim_id"], dropped["claim_id"]}
    found = {quote["claim_id"]: quote["found_in_source"] for quote in passage["quotes"]}
    assert found == {kept["claim_id"]: True, dropped["claim_id"]: False}
    # A quote's span is a place in the passage's own text.
    quote = next(q for q in passage["quotes"] if q["found_in_source"])
    assert quote["quote"] in passage["text"]


def test_a_worker_only_ever_searches_the_documents_of_the_one_who_asked(cloud, jobs):
    _, ada_client, ada_headers = cloud.person("ada@example.org")
    _, bob_client, bob_headers = cloud.person("bob@example.org")
    hers = ingested(jobs, ada_client, ada_headers, data=PAPER)
    his = ingested(jobs, bob_client, bob_headers, data=OTHER_PAPER)

    # Bob asks Ada's question. The words fit HER paper far better than his.
    asked = ask(jobs, bob_client, bob_headers, [drafted(CALCINED)])
    jobs.drain()
    body = bob_client.get(f"/v1/answers/{asked['answer_id']}", headers=bob_headers).json()["body"]

    rows = {r["document_id"]: r["engine_document_id"] for r in cloud.rows("user_documents")}
    seen = {hit["chunk"]["document_id"] for hit in body["retrieved"]}
    assert seen == {rows[his["document_id"]]}, "the search read a document that is not Bob's"
    assert rows[hers["document_id"]] not in str(body)
    # What the pretend model was shown is what the search returned: nothing of Ada's.
    shown_prompt = jobs.clients[-1].prompts[0][1]
    assert "300 C" in shown_prompt and "800 C" not in shown_prompt
    # The quote Bob's "model" offered is from Ada's paper; it is not in his, so it is dropped.
    assert body["claims"] == [] and body["abstained"] is True


def test_a_queued_job_can_be_cancelled_and_is_then_never_run(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    uploaded = jobs.upload(client, headers).json()
    cancel_url = f"/v1/jobs/{uploaded['job_id']}/cancel"

    cancelled = client.post(cancel_url, headers=headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert jobs.worker.run_once() is None
    status = client.get(
        f"/v1/documents/{uploaded['document']['document_id']}/status", headers=headers
    ).json()
    assert (status["document"]["status"], status["job"]["attempts"]) == ("cancelled", 0)

    again = client.post(cancel_url, headers=headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "job_already_ended"


def test_cancelling_a_running_job_discards_its_result_and_what_it_saved(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    uploaded = jobs.upload(client, headers).json()
    saved_ids = []

    class CancelsWhileSaving:
        """The real store, plus: at the moment the chunks are saved, the owner cancels."""

        def __getattr__(self, name):
            return getattr(jobs.store, name)

        def save_document(self, document, chunks):
            jobs.store.save_document(document, chunks)
            saved_ids.append(document.document_id)
            done = client.post(f"/v1/jobs/{uploaded['job_id']}/cancel", headers=headers)
            assert done.status_code == 200, done.text

    jobs.worker.store = CancelsWhileSaving()
    ended = jobs.worker.run_once()

    assert ended["status"] == "cancelled"  # the worker did not write `done` over the cancel
    row = cloud.rows("user_documents")[0]
    assert (row["status"], row["engine_document_id"], row["chunks"]) == ("cancelled", None, None)
    # The chunks it had already saved are gone again: they belonged to nothing.
    assert saved_ids and jobs.store.get_document(saved_ids[0]) is None


def test_a_cancel_after_the_last_sign_of_life_still_removes_what_was_saved(cloud, jobs):
    """The narrowest moment: the work is finished, the worker has said "finishing", and the
    cancel arrives before the result is written. The result must be refused AND the saved
    chunks removed (docs/cloud/DEBUGGING-NOTES.md note 13: an early version forgot them)."""
    ada, client, headers = cloud.person("ada@example.org")
    assert jobs.upload(client, headers).status_code == 201
    real_heartbeat = cloud.db.heartbeat

    def heartbeat_then_cancel(job_id, lock_token, now, stage):
        alive = real_heartbeat(job_id, lock_token, now, stage)
        if stage == "finishing":
            assert cloud.db.cancel_job(ada["user_id"], job_id, now)[1] is True
        return alive

    cloud.db.heartbeat = heartbeat_then_cancel
    try:
        ended = jobs.worker.run_once()
    finally:
        cloud.db.heartbeat = real_heartbeat

    assert ended["status"] == "cancelled"
    row = cloud.rows("user_documents")[0]
    assert (row["status"], row["engine_document_id"]) == ("cancelled", None)
    assert jobs.store.counts()["chunks"] == chunks_before(jobs), "saved chunks were left behind"


def test_a_question_about_a_document_still_being_ingested_waits_for_it(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    document = jobs.upload(client, headers).json()["document"]
    # Asked before the ingest job ran. Put the question FIRST in the queue to force the case.
    asked = ask(jobs, client, headers, [], document_ids=[document["document_id"]])
    with cloud.db._engine.begin() as conn:
        from prooflayer_cloud import schema

        conn.execute(
            schema.jobs.update()
            .where(schema.jobs.c.job_id == asked["job_id"])
            .values(run_after=cloud.clock().replace(year=2000))
        )
    first = jobs.worker.run_once()
    assert (first["kind"], first["status"]) == ("ask", "queued")
    assert "Still being ingested" in first["error"]
    assert jobs.clients == []  # the model was not asked about a document that is not there yet

    assert jobs.worker.run_once()["kind"] == "ingest"
    cloud.clock.advance(cloud.settings.job_backoff_base_s)
    jobs.replies = [drafted(CALCINED)]
    assert jobs.worker.run_once()["status"] == "done"


def test_a_question_about_a_deleted_document_fails_at_once_and_says_so(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    document = ingested(jobs, client, headers)
    asked = ask(jobs, client, headers, [], document_ids=[document["document_id"]])
    assert (
        client.delete(f"/v1/documents/{document['document_id']}", headers=headers).status_code
        == 204
    )
    (ended,) = jobs.drain()
    assert (ended["status"], ended["attempts"]) == ("failed", 1)
    assert "no longer exists" in ended["error"]
    assert client.get(f"/v1/jobs/{asked['job_id']}", headers=headers).json()["status"] == "failed"


def test_with_the_model_down_the_breaker_opens_and_later_jobs_fail_fast(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    ingested(jobs, client, headers)

    # Two questions meet a model server that cannot be reached (breaker_failures=2).
    for _ in range(2):
        ask(jobs, client, headers, [model_down()])
        after = jobs.worker.run_once()
        assert after["status"] == "queued" and "cannot reach the model server" in after["error"]
    assert jobs.worker.breaker.state == "open" and len(jobs.clients) == 2

    # The third does not get as far as the model: no client is even made for it.
    third = ask(jobs, client, headers, [drafted(CALCINED)])
    after = jobs.worker.run_once()
    assert after["job_id"] == third["job_id"] and after["status"] == "queued"
    assert "circuit breaker open" in after["error"] and "Next try in" in after["error"]
    assert len(jobs.clients) == 2
    # The reason is where the owner looks.
    seen = client.get(f"/v1/answers/{third['answer_id']}", headers=headers).json()
    assert seen["status"] == "queued" and "circuit breaker open" in seen["error"]

    # Meanwhile an upload is still ingested: the breaker is about the model only.
    assert ingested(jobs, client, headers, data=OTHER_PAPER)["status"] == "queued"

    # The model comes back. After the breaker's wait, the waiting questions are answered.
    # (All three are due at the same moment, so their order is not fixed: each run gets its
    # own scripted reply instead of the test guessing which job comes first.)
    cloud.clock.advance(120)
    jobs.worker.breaker._clock = lambda: 10**9  # the breaker's own clock: far past its wait
    results = {}
    for _ in range(3):
        jobs.replies = [drafted(CALCINED)]
        ended = jobs.worker.run_once()
        results[ended["job_id"]] = ended["status"]
    assert results[third["job_id"]] == "done" and set(results.values()) == {"done"}
    assert jobs.worker.breaker.state == "closed"
    assert jobs.worker.run_once() is None


def test_a_model_that_answers_i_cannot_tell_is_a_stored_answer_not_a_failure(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    ingested(jobs, client, headers)
    asked = ask(
        jobs, client, headers, [{"answerable": False, "reason": "not in the text", "claims": []}]
    )
    (ended,) = jobs.drain()
    assert ended["status"] == "done"
    claims = client.get(f"/v1/answers/{asked['answer_id']}/claims", headers=headers).json()
    assert claims["abstained"] is True and claims["abstain_reason"] == "out_of_scope"


def test_a_bug_in_a_job_is_retried_and_shows_no_internals(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    jobs.upload(client, headers)

    def broken(*_):
        raise RuntimeError("secret detail: /srv/prooflayer/internal/path")

    jobs.worker.engine.chunker.chunk = broken
    after = jobs.worker.run_once()
    assert (after["status"], after["attempts"]) == ("queued", 1)
    assert after["error"] == "Internal error (RuntimeError)."
    assert "secret detail" not in str(cloud.rows("jobs")) + str(cloud.rows("user_documents"))


def test_the_agent_mode_runs_and_keeps_its_trace_with_the_answer(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    ingested(jobs, client, headers)
    asked = ask(
        jobs,
        client,
        headers,
        [{"queries": [QUESTION]}, drafted(CALCINED)],
        mode="agent",
    )
    (ended,) = jobs.drain()
    assert ended["status"] == "done", ended
    body = client.get(f"/v1/answers/{asked['answer_id']}", headers=headers).json()["body"]
    assert body["claims"][0]["support"] == "supported"
    # The agent's steps are stored with the answer, not only in a file on the worker's disk.
    assert [t["node"] for t in body["trace"]["transitions"]][:3] == ["plan", "retrieve", "extract"]
