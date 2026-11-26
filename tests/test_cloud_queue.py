"""The job queue: who gets a job, what happens when a try fails, and when a worker dies.

Every test here runs on a real PostgreSQL. The first group opens several database sessions at
once on purpose: "two workers never take the same job" is a claim about what the DATABASE
does when two sessions ask at the same instant, and a test with one session cannot show it.
"""

from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest
import sqlalchemy as sa
from cloud_jobs import PAPER, QUESTION, Jobs, model_down

from prooflayer_cloud import schema
from prooflayer_cloud.db import claim_statement, clean_error, new_id


@pytest.fixture
def cloud_with_files(make_cloud, tmp_path):
    return make_cloud(data_dir=tmp_path, job_max_attempts=3, job_backoff_base_s=10.0)


@pytest.fixture
def jobs(cloud_with_files):
    made = Jobs(cloud_with_files)
    yield made
    made.close()


def queue_jobs(cloud, count: int, max_attempts: int = 3) -> list[str]:
    """`count` queued ask jobs of one user, oldest first. Returns their ids in that order."""
    user = cloud.sign_up(f"q{new_id()[:8]}@example.org")
    ids = []
    for n in range(count):
        cloud.clock.advance(1)  # one second apart, so "oldest first" has one right answer
        _, job = cloud.db.create_question(
            user["user_id"], f"question {n}?", {}, cloud.clock(), max_attempts
        )
        ids.append(job["job_id"])
    cloud.clock.advance(1)
    return ids


def session(cloud) -> sa.Connection:
    """A database session of its own, with a transaction open. If it ever has to WAIT for a
    row lock, it gives up after half a second: a test that would hang fails instead."""
    conn = cloud.db._engine.connect()
    conn.begin()
    conn.execute(sa.text("SET LOCAL lock_timeout = '500ms'"))
    return conn


def claim(conn: sa.Connection, cloud, worker: str, *, skip_locked: bool = True) -> str | None:
    statement = claim_statement(worker, new_id(), cloud.clock(), skip_locked=skip_locked)
    row = conn.execute(statement).mappings().first()
    return row["job_id"] if row else None


# ------------------------------------------------------- two workers, one job


def test_two_sessions_at_once_never_get_the_same_job(cloud):
    first, second = queue_jobs(cloud, 2)
    a, b = session(cloud), session(cloud)
    try:
        # A takes a job and does NOT commit: its transaction is still open, the row is locked.
        assert claim(a, cloud, "worker-a") == first
        # B asks at that moment. It does not wait for A and it does not get A's job.
        assert claim(b, cloud, "worker-b") == second
        # A third session finds nothing left, again without waiting.
        c = session(cloud)
        assert claim(c, cloud, "worker-c") is None
        c.rollback()
        c.close()
        a.commit()
        b.commit()
    finally:
        a.close()
        b.close()
    rows = {r["job_id"]: r for r in cloud.rows("jobs")}
    assert {rows[first]["locked_by"], rows[second]["locked_by"]} == {"worker-a", "worker-b"}
    assert [rows[j]["attempts"] for j in (first, second)] == [1, 1]  # each was started once
    assert cloud.db.claim_job("worker-d", cloud.clock()) is None  # and stays taken afterwards


def test_control_without_skip_locked_the_second_session_has_to_wait(cloud):
    """What `SKIP LOCKED` is for. The same statement without it makes the second worker stand
    in line behind the first for the SAME row (here: until the half-second limit)."""
    queue_jobs(cloud, 2)
    a, b = session(cloud), session(cloud)
    try:
        claim(a, cloud, "worker-a")
        with pytest.raises(sa.exc.OperationalError, match="lock timeout"):
            claim(b, cloud, "worker-b", skip_locked=False)
    finally:
        for conn in (a, b):
            conn.rollback()
            conn.close()


def test_control_a_claim_without_a_lock_gives_one_job_to_both(cloud):
    """The mistake the queue is built to avoid, done on purpose: "look which job is free,
    then mark it". Both sessions look before either marks, so BOTH take the same job. This
    is the arm that shows the tests above can tell a safe claim from an unsafe one."""
    (only,) = queue_jobs(cloud, 1)
    j = schema.jobs
    look = sa.select(j.c.job_id).where(j.c.status == "queued").limit(1)
    a, b = session(cloud), session(cloud)
    try:
        seen_by_a = a.execute(look).scalar()
        seen_by_b = b.execute(look).scalar()
        for conn, job_id in ((a, seen_by_a), (b, seen_by_b)):
            mark = sa.update(j).where(j.c.job_id == job_id)
            conn.execute(mark.values(status="running", attempts=j.c.attempts + 1))
            conn.commit()
    finally:
        a.close()
        b.close()
    assert seen_by_a == seen_by_b == only
    assert cloud.rows("jobs")[0]["attempts"] == 2  # the one job was started twice


def test_eight_workers_racing_for_sixty_jobs_each_job_goes_to_exactly_one(cloud):
    ids = queue_jobs(cloud, 60)
    now = cloud.clock()
    taken: list[list[str]] = [[] for _ in range(8)]
    errors: list[BaseException] = []
    # A barrier holds every thread at the starting line until all eight are there.
    start = threading.Barrier(8)

    def work(n: int) -> None:
        try:
            start.wait(timeout=10)
            while (job := cloud.db.claim_job(f"worker-{n}", now)) is not None:
                taken[n].append(job["job_id"])
        except BaseException as error:  # noqa: BLE001  (hand it to the test thread)
            errors.append(error)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    everything = [job_id for mine in taken for job_id in mine]
    assert len(everything) == 60, "a job was taken twice or not at all"
    assert sorted(everything) == sorted(ids)
    assert sum(1 for mine in taken if mine) >= 2, "only one thread ever got a job: no race"
    assert {r["attempts"] for r in cloud.rows("jobs")} == {1}
    assert {r["status"] for r in cloud.rows("jobs")} == {"running"}


def test_jobs_are_taken_oldest_first_and_not_before_they_are_due(cloud):
    first, second = queue_jobs(cloud, 2)
    later = cloud.clock() + timedelta(seconds=30)
    with cloud.db._engine.begin() as conn:
        conn.execute(
            sa.update(schema.jobs).where(schema.jobs.c.job_id == first).values(run_after=later)
        )
    assert cloud.db.claim_job("w", cloud.clock())["job_id"] == second
    assert cloud.db.claim_job("w", cloud.clock()) is None  # `first` is not due yet
    cloud.clock.advance(31)
    assert cloud.db.claim_job("w", cloud.clock())["job_id"] == first


# ------------------------------------------------ a failing job: retry, then fail


def test_a_failing_job_is_tried_again_with_longer_waits_and_then_fails_cleanly(
    make_cloud, tmp_path
):
    cloud = make_cloud(
        data_dir=tmp_path, job_max_attempts=3, job_backoff_base_s=10.0, breaker_failures=99
    )
    jobs = Jobs(cloud)
    try:
        _, client, headers = cloud.person("ada@example.org")
        assert jobs.upload(client, headers).status_code == 201
        assert jobs.drain()[0]["status"] == "done"
        asked = client.post("/v1/ask", headers=headers, json={"question": QUESTION}).json()
        job_url = f"/v1/jobs/{asked['job_id']}"
        asked_at = cloud.clock()

        # Try 1: the model cannot be reached.
        jobs.replies = [model_down()]
        after = jobs.worker.run_once()
        assert (after["status"], after["attempts"]) == ("queued", 1)
        assert after["run_after"] == asked_at + timedelta(seconds=10)
        seen = client.get(job_url, headers=headers).json()
        assert "cannot reach the model server" in seen["error"]  # visible while it waits
        assert seen["max_attempts"] == 3 and "lock_token" not in seen

        # Not due yet: the worker leaves it alone.
        cloud.clock.advance(9)
        assert jobs.worker.run_once() is None

        # Try 2, after the wait. The next wait is twice as long.
        cloud.clock.advance(1)
        jobs.replies = [model_down()]
        after = jobs.worker.run_once()
        assert (after["status"], after["attempts"]) == ("queued", 2)
        assert after["run_after"] == cloud.clock() + timedelta(seconds=20)

        # Try 3 is the last one.
        cloud.clock.advance(20)
        jobs.replies = [model_down()]
        after = jobs.worker.run_once()
        assert (after["status"], after["attempts"]) == ("failed", 3)
        assert after["finished_at"] is not None and after["lock_token"] is None

        # Failed cleanly: nothing is left to run, the answer says failed and why, and the
        # routes that show a finished answer say that there is none.
        cloud.clock.advance(600)  # (not an hour: the access token of the test lives 15 minutes)
        assert jobs.worker.run_once() is None
        answer = client.get(f"/v1/answers/{asked['answer_id']}", headers=headers).json()
        assert answer["status"] == "failed" and answer["body"] is None
        assert "cannot reach the model server" in answer["error"]
        claims = client.get(f"/v1/answers/{asked['answer_id']}/claims", headers=headers)
        assert claims.status_code == 409 and claims.json()["error"]["code"] == "answer_not_ready"
        assert len(jobs.clients) == 3  # the model was tried exactly three times
    finally:
        jobs.close()


def test_the_wait_between_tries_never_passes_the_cap(make_cloud, tmp_path):
    cloud = make_cloud(
        data_dir=tmp_path, job_max_attempts=6, job_backoff_base_s=10.0, job_backoff_cap_s=25.0
    )
    (job_id,) = queue_jobs(cloud, 1, max_attempts=6)
    waits = []
    for _ in range(5):
        job = cloud.db.claim_job("w", cloud.clock())
        after = cloud.db.fail_job(
            job_id, job["lock_token"], cloud.clock(), "x", retry=True,
            backoff_base_s=10.0, backoff_cap_s=25.0,
        )  # fmt: skip
        waits.append((after["run_after"] - cloud.clock()).total_seconds())
        cloud.clock.advance(waits[-1])
    assert waits == [10.0, 20.0, 25.0, 25.0, 25.0]


def test_a_failure_that_trying_again_cannot_fix_fails_at_once(jobs):
    cloud = jobs.cloud
    _, client, headers = cloud.person("ada@example.org")
    # A page of spaces passes the upload checks (it IS text) and holds nothing to ingest.
    uploaded = jobs.upload(client, headers, data=b"   \n\n  .  \n").json()
    (ended,) = jobs.drain()
    assert (ended["status"], ended["attempts"]) == ("failed", 1)
    status = client.get(
        f"/v1/documents/{uploaded['document']['document_id']}/status", headers=headers
    ).json()
    assert status["document"]["status"] == "failed"
    assert status["document"]["error"] == status["job"]["error"]
    assert status["document"]["error"]  # a sentence a person can read, not an empty field


def test_an_error_text_with_a_zero_byte_can_still_be_stored():
    assert clean_error("bad \x00 byte \x1b[31m") == "bad   byte  [31m"
    assert len(clean_error("x" * 5000)) == 1000
    assert clean_error("\x00") == "The job failed and gave no message."


# -------------------------------------------- a worker that dies in the middle


class Killed(BaseException):
    """Stands for `kill -9`: not an `Exception`, so no `except Exception` in the worker sees
    it, exactly as no Python code runs when a process is killed."""


def dies_while_saving(jobs: Jobs):
    """A second worker whose process "dies" at the moment it saves the chunks."""
    worker = jobs.another_worker("worker-that-dies")

    class DyingStore:
        def __getattr__(self, name):
            return getattr(jobs.store, name)

        def save_document(self, *_):
            raise Killed

    worker.store = DyingStore()
    return worker


def test_a_job_whose_worker_died_is_recovered_by_the_sweeper(make_cloud, tmp_path):
    cloud = make_cloud(data_dir=tmp_path, job_max_attempts=3, job_stuck_after_s=300.0)
    jobs = Jobs(cloud)
    try:
        _, client, headers = cloud.person("ada@example.org")
        uploaded = jobs.upload(client, headers).json()
        document_url = f"/v1/documents/{uploaded['document']['document_id']}/status"

        with pytest.raises(Killed):
            dies_while_saving(jobs).run_once()

        # What a dead worker leaves behind: a job that says `running`, for ever.
        left = client.get(document_url, headers=headers).json()
        assert (left["job"]["status"], left["job"]["stage"]) == ("running", "saving")
        assert left["document"]["status"] == "running"
        dead_token = cloud.rows("jobs")[0]["lock_token"]
        assert jobs.worker.run_once() is None  # no other worker can take it meanwhile

        # Too early: a job that is merely slow is left alone.
        cloud.clock.advance(299)
        assert jobs.worker.sweep() == []

        # Past the limit: taken back, queued again, and it says why.
        cloud.clock.advance(2)
        (swept,) = jobs.worker.sweep()
        assert (swept["status"], swept["attempts"]) == ("queued", 1)
        assert "worker stopped" in swept["error"] and swept["lock_token"] is None
        assert client.get(document_url, headers=headers).json()["document"]["status"] == "queued"

        # A healthy worker finishes it. The try of the dead one counted.
        (ended,) = jobs.drain()
        assert (ended["status"], ended["attempts"]) == ("done", 2)
        done = client.get(document_url, headers=headers).json()["document"]
        assert done["status"] == "done" and done["chunks"] >= 1 and done["error"] is None

        # And if the "dead" worker was only very slow and wakes up now, its late result is
        # refused: the token it holds is no longer the job's.
        late = cloud.db.finish_job(ended["job_id"], dead_token, cloud.clock(), {"chunks": 999})
        assert late is False
        assert client.get(document_url, headers=headers).json()["document"]["chunks"] != 999
    finally:
        jobs.close()


def test_a_job_that_kills_its_worker_every_time_is_given_up_after_the_cap(make_cloud, tmp_path):
    cloud = make_cloud(data_dir=tmp_path, job_max_attempts=2, job_stuck_after_s=300.0)
    jobs = Jobs(cloud)
    try:
        _, client, headers = cloud.person("ada@example.org")
        uploaded = jobs.upload(client, headers).json()
        states = []
        for _ in range(2):
            with pytest.raises(Killed):
                dies_while_saving(jobs).run_once()
            cloud.clock.advance(301)
            (swept,) = jobs.worker.sweep()
            states.append((swept["status"], swept["attempts"]))
        assert states == [("queued", 1), ("failed", 2)]
        assert jobs.worker.run_once() is None  # it does not go round a third time
        status = client.get(
            f"/v1/documents/{uploaded['document']['document_id']}/status", headers=headers
        ).json()
        assert status["document"]["status"] == "failed"
        assert "Given up" in status["document"]["error"]
    finally:
        jobs.close()


def test_the_worker_loop_sweeps_finishes_the_recovered_job_and_stops_when_told(
    make_cloud, tmp_path
):
    """`run_forever` itself, on a thread: nobody calls `sweep()` or `run_once()` by hand here."""
    cloud = make_cloud(
        data_dir=tmp_path, job_stuck_after_s=300.0, worker_poll_s=0.05, worker_sweep_every_s=0.05
    )
    jobs = Jobs(cloud)
    stop = threading.Event()
    loop = threading.Thread(target=jobs.worker.run_forever, args=(stop,))
    try:
        _, client, headers = cloud.person("ada@example.org")
        assert jobs.upload(client, headers).status_code == 201
        with pytest.raises(Killed):
            dies_while_saving(jobs).run_once()
        cloud.clock.advance(301)  # the dead worker's job is now past the limit

        loop.start()
        deadline = time.monotonic() + 20
        while cloud.rows("jobs")[0]["status"] != "done" and time.monotonic() < deadline:
            time.sleep(0.05)
        job = cloud.rows("jobs")[0]
        assert (job["status"], job["attempts"], job["locked_by"]) == ("done", 2, None)
        assert loop.is_alive()  # an empty queue does not end the loop; only `stop` does
    finally:
        stop.set()
        if loop.is_alive():
            loop.join(timeout=10)
        jobs.close()
    assert not loop.is_alive()


def test_the_sweeper_leaves_a_job_alone_while_its_worker_shows_signs_of_life(cloud):
    (job_id,) = queue_jobs(cloud, 1)
    job = cloud.db.claim_job("w", cloud.clock())
    for _ in range(5):  # 5 x 200 s: far past the limit in total, never past it in one step
        cloud.clock.advance(200)
        assert cloud.db.heartbeat(job_id, job["lock_token"], cloud.clock(), "answering") is True
        assert cloud.db.sweep_stuck(cloud.clock(), 300.0) == []
    cloud.clock.advance(301)
    assert [j["job_id"] for j in cloud.db.sweep_stuck(cloud.clock(), 300.0)] == [job_id]
    # The swept worker's next sign of life is refused, which is how it learns to stop.
    assert cloud.db.heartbeat(job_id, job["lock_token"], cloud.clock(), "answering") is False


def test_upload_fixture_bytes_are_text():
    assert PAPER.decode("utf-8")
