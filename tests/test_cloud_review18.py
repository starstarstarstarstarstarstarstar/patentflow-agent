"""Faults an independent AI read found in the upload and job code after its first commit.

One test per fault that could be reproduced; each failed before its fix
(docs/cloud/DEBUGGING-NOTES.md notes 15 to 20). Two findings have no test and say so there.
"""

from __future__ import annotations

import pytest
from cloud_jobs import CALCINED, QUESTION, Jobs, drafted, model_down
from test_prooflayer_pipeline import ScriptedClient

from prooflayer.generate import LLMError
from prooflayer.generate.generator import DraftAnswer
from prooflayer_cloud.model_client import CircuitBreaker, GuardedClient


@pytest.fixture
def cloud(make_cloud, tmp_path):
    return make_cloud(data_dir=tmp_path, breaker_failures=99)


@pytest.fixture
def jobs(cloud):
    made = Jobs(cloud)
    yield made
    made.close()


class StoreWithHook:
    """The real engine store; `after_save(document)` runs right after the chunks are saved."""

    def __init__(self, real, after_save):
        self._real, self._after_save = real, after_save

    def __getattr__(self, name):
        return getattr(self._real, name)

    def save_document(self, document, chunks):
        self._real.save_document(document, chunks)
        self._after_save(document)


def test_a_late_worker_does_not_remove_the_chunks_of_the_same_file_uploaded_again(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    first = jobs.upload(client, headers).json()["document"]
    second = {}

    def delete_and_upload_again(document):
        # While worker 1 is between "saving" and "embedding": the owner deletes the document,
        # uploads the same file again, and a second worker ingests that one to the end.
        gone = client.delete(f"/v1/documents/{first['document_id']}", headers=headers)
        assert gone.status_code == 204
        second.update(
            jobs.upload(client, headers).json()["document"], engine_id=document.document_id
        )
        assert jobs.another_worker().run_once()["status"] == "done"

    jobs.worker.store = StoreWithHook(jobs.store, delete_and_upload_again)
    assert jobs.worker.run_once()["status"] == "cancelled"  # worker 1 finds its job gone

    row = next(r for r in cloud.rows("user_documents") if r["document_id"] == second["document_id"])
    assert row["status"] == "done" and row["engine_document_id"] == second["engine_id"]
    # The same bytes give the same engine id. Worker 1's clean-up must not take them away.
    assert len(jobs.store.chunks_of(second["engine_id"])) == row["chunks"] > 0


def test_chunks_saved_by_a_try_that_failed_later_do_not_outlive_a_delete(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    document = jobs.upload(client, headers).json()["document"]
    saved = []
    jobs.worker.store = StoreWithHook(jobs.store, lambda doc: saved.append(doc.document_id))

    class BrokenEmbedder:
        def embed(self, *_, **__):
            raise RuntimeError("the embedding model fell over")

    jobs.worker._embedder = BrokenEmbedder()
    after = jobs.worker.run_once()
    assert (after["status"], after["attempts"]) == ("queued", 1)  # it will be tried again
    # The owner deletes the document while the job waits. No worker is running it now, and
    # the record has no engine id yet, so nobody would ever remove what try 1 saved.
    assert (
        client.delete(f"/v1/documents/{document['document_id']}", headers=headers).status_code
        == 204
    )
    assert jobs.store.get_document(saved[0]) is None and jobs.store.chunks_of(saved[0]) == []


def test_a_model_server_that_refuses_the_request_is_not_stored_as_an_answer(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    jobs.upload(client, headers)
    jobs.drain()
    asked = client.post("/v1/ask", headers=headers, json={"question": QUESTION}).json()
    jobs.replies = [
        LLMError(
            "the model server refused the request, HTTP 401: invalid api key sk-live-123",
            retryable=False,
            kind="other",
        )
    ]
    after = jobs.worker.run_once()
    # A wrong key is not "the model had nothing to say". The job is tried again, then fails.
    assert (after["status"], after["attempts"]) == ("queued", 1)
    answer = client.get(f"/v1/answers/{asked['answer_id']}", headers=headers).json()
    assert answer["status"] == "queued" and answer["body"] is None
    assert "sk-live-123" not in str(answer) and "refused" in answer["error"]


def test_the_owner_is_not_shown_the_address_of_the_model_server(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    jobs.upload(client, headers)
    jobs.drain()
    asked = client.post("/v1/ask", headers=headers, json={"question": QUESTION}).json()
    jobs.replies = [model_down()]  # its text names http://127.0.0.1:1/v1
    jobs.worker.run_once()
    shown = str(client.get(f"/v1/answers/{asked['answer_id']}", headers=headers).json())
    shown += str(client.get(f"/v1/jobs/{asked['job_id']}", headers=headers).json())
    shown += client.get(f"/v1/answers/{asked['answer_id']}/claims", headers=headers).text
    assert "127.0.0.1" not in shown and "http://" not in shown
    assert "could not be reached" in shown  # it still says why, in words


def test_the_claims_route_names_the_services_answer_id_not_the_engines(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    jobs.upload(client, headers)
    jobs.drain()
    asked = client.post("/v1/ask", headers=headers, json={"question": QUESTION}).json()
    jobs.replies = [drafted(CALCINED)]
    jobs.drain()
    claims = client.get(f"/v1/answers/{asked['answer_id']}/claims", headers=headers).json()
    assert claims["answer_id"] == asked["answer_id"]


def test_a_database_error_while_writing_the_result_does_not_crash_the_worker(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    jobs.upload(client, headers)
    real = cloud.db.finish_job

    def deadlock(*_):
        raise RuntimeError("deadlock detected")

    cloud.db.finish_job = deadlock
    try:
        left = jobs.worker.run_once()  # must not raise: `worker --once` would end in a traceback
    finally:
        cloud.db.finish_job = real
    assert left["status"] == "running"  # nothing was written; the sweeper takes it from here
    cloud.clock.advance(cloud.settings.job_stuck_after_s + 1)
    assert [j["status"] for j in jobs.worker.sweep()] == ["queued"]
    assert jobs.worker.run_once()["status"] == "done"


def test_an_unexpected_error_in_the_trial_call_does_not_jam_the_breaker():
    now = [1000.0]
    inner = ScriptedClient(model_down(), TypeError("content was a list"), drafted())
    breaker = CircuitBreaker(1, 60.0, clock=lambda: now[0])
    client = GuardedClient(inner, breaker)
    ask = lambda: client.complete("system", "user", DraftAnswer, 100)  # noqa: E731
    with pytest.raises(LLMError):
        ask()
    now[0] += 61
    with pytest.raises(TypeError):
        ask()  # the trial call dies of something that is not an LLMError
    # The trial slot is free again: the next call is let through, and closes the breaker.
    assert ask().answerable is True
    assert breaker.state == "closed"
