"""Uploading a file: the limits, the type check, where the bytes land, and duplicates.

"Upload limits hold" is checked from the outside, through HTTP, and then on the inside: after
every refusal the test looks at the database and at the folder and expects NOTHING there.
"""

from __future__ import annotations

import hashlib
import stat

import pytest
from cloud_jobs import OTHER_PAPER, PAPER, PNG, Jobs

LIMIT = 4096  # the upload limit of these tests, far above the 1024-byte JSON limit beside it


@pytest.fixture
def cloud(make_cloud, tmp_path):
    return make_cloud(data_dir=tmp_path, max_upload_bytes=LIMIT, max_body_bytes=1024)


@pytest.fixture
def jobs(cloud):
    made = Jobs(cloud)
    yield made
    made.close()


def stored_files(cloud) -> list:
    return sorted(p for p in cloud.settings.upload_dir.rglob("*") if p.is_file())


def error_code(response) -> str:
    return response.json()["error"]["code"]


def test_an_upload_is_stored_for_its_owner_with_its_checksum_and_queues_a_job(cloud, jobs):
    ada, client, headers = cloud.person("ada@example.org")
    done = jobs.upload(client, headers, title="Nickel paper")
    body = done.json()
    document = body["document"]

    assert done.status_code == 201, done.text
    assert (body["duplicate"], document["status"]) == (False, "queued")
    assert document["sha256"] == hashlib.sha256(PAPER).hexdigest()  # computed here, compared
    assert (document["size_bytes"], document["media_type"]) == (len(PAPER), "text/plain")
    assert (document["title"], document["source_name"]) == ("Nickel paper", "paper.txt")

    # One file, under the owner's own folder, named by the checksum, readable by the
    # service's account only, holding exactly the bytes that were sent.
    (path,) = stored_files(cloud)
    assert path == cloud.settings.upload_dir / ada["user_id"] / document["sha256"]
    assert path.read_bytes() == PAPER
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

    # And the job that will ingest it.
    job = client.get(f"/v1/jobs/{body['job_id']}", headers=headers).json()
    assert (job["kind"], job["status"], job["subject_id"]) == (
        "ingest",
        "queued",
        document["document_id"],
    )


def test_a_file_over_the_limit_is_refused_with_and_without_a_length_header(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    too_big = b"a" * (LIMIT + 1)

    declared = jobs.upload(client, headers, data=too_big)  # Content-Length says 4097
    assert declared.status_code == 413 and error_code(declared) == "body_too_large"

    def in_pieces():
        # A generator body is sent in pieces with NO Content-Length: the size is only known
        # by counting. This is how a sender would try to get past a header check.
        for start in range(0, len(too_big), 512):
            yield too_big[start : start + 512]

    counted = client.post("/v1/documents", content=in_pieces(), headers=headers)
    assert "content-length" not in counted.request.headers
    assert counted.status_code == 413 and error_code(counted) == "body_too_large"

    exactly = jobs.upload(client, headers, data=b"a" * LIMIT)  # the limit itself is allowed
    assert exactly.status_code == 201, exactly.text
    assert len(cloud.rows("user_documents")) == 1 and len(stored_files(cloud)) == 1


def test_the_larger_limit_is_for_the_upload_route_only(cloud):
    _, client, headers = cloud.person("ada@example.org")
    padded = {"question": "What was measured?" + " " * 2000}  # 2 KB of JSON: over 1024
    refused = client.post("/v1/ask", headers=headers, json=padded)
    assert refused.status_code == 413 and error_code(refused) == "body_too_large"
    assert cloud.rows("jobs") == []


@pytest.mark.parametrize(
    ("data", "name", "status", "code"),
    [
        (PNG, "paper.pdf", 415, "unsupported_media_type"),  # an image called .pdf
        (b"PK\x03\x04" + b"\x00" * 30, "paper.txt", 415, "unsupported_media_type"),  # a zip
        (b"\xff\xfe\x00\x01 not utf-8", "notes.txt", 415, "unsupported_media_type"),
        (b"", "empty.pdf", 400, "empty_file"),
        (b"  \n ", "spaces.txt", 400, "empty_file"),
    ],
)
def test_the_type_is_read_from_the_bytes_and_a_refused_file_leaves_nothing(
    cloud, jobs, data, name, status, code
):
    _, client, headers = cloud.person("ada@example.org")
    refused = jobs.upload(client, headers, data=data, filename=name)
    assert (refused.status_code, error_code(refused)) == (status, code)
    assert cloud.rows("user_documents") == [] and cloud.rows("jobs") == []
    assert stored_files(cloud) == []


def test_the_name_the_sender_typed_is_never_a_path(cloud, jobs):
    ada, client, headers = cloud.person("ada@example.org")
    # Text that calls itself an image, with a name that tries to climb out of the folder.
    done = jobs.upload(client, headers, filename="../../../etc/cron.d/evil.png\x00")
    document = done.json()["document"]
    assert done.status_code == 201
    assert (document["media_type"], document["source_name"]) == ("text/plain", "evil.png")
    (path,) = stored_files(cloud)
    assert path.parent == cloud.settings.upload_dir / ada["user_id"]
    assert path.name == hashlib.sha256(PAPER).hexdigest()


def test_the_same_bytes_again_are_one_document_and_one_job(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    first = jobs.upload(client, headers).json()
    again = jobs.upload(client, headers, filename="another-name.txt")
    body = again.json()
    assert again.status_code == 200 and body["duplicate"] is True
    assert body["document"]["document_id"] == first["document"]["document_id"]
    assert body["job_id"] == first["job_id"]
    assert body["document"]["source_name"] == "paper.txt"  # the first upload's record stands
    assert len(cloud.rows("user_documents")) == 1 and len(cloud.rows("jobs")) == 1
    assert len(stored_files(cloud)) == 1


def test_two_users_with_the_same_file_have_two_documents(cloud, jobs):
    ada, ada_client, ada_headers = cloud.person("ada@example.org")
    bob, bob_client, bob_headers = cloud.person("bob@example.org")
    hers = jobs.upload(ada_client, ada_headers)
    his = jobs.upload(bob_client, bob_headers)
    assert (hers.status_code, his.status_code) == (201, 201)  # NOT a duplicate for Bob:
    assert his.json()["duplicate"] is False  # "you already have it" would tell him she does
    assert hers.json()["document"]["document_id"] != his.json()["document"]["document_id"]
    folders = {path.parent.name for path in stored_files(cloud)}
    assert folders == {ada["user_id"], bob["user_id"]}
    # And after ingest they are two documents in the engine as well.
    assert [job["status"] for job in jobs.drain()] == ["done", "done"]
    engine_ids = {row["engine_document_id"] for row in cloud.rows("user_documents")}
    assert len(engine_ids) == 2


def test_a_failed_upload_can_be_sent_again_and_gets_a_new_job(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    nothing_in_it = b" . \n\n . "
    first = jobs.upload(client, headers, data=nothing_in_it).json()
    assert jobs.drain()[0]["status"] == "failed"
    again = jobs.upload(client, headers, data=nothing_in_it)
    body = again.json()
    assert again.status_code == 200 and body["duplicate"] is True
    assert body["document"]["status"] == "queued" and body["document"]["error"] is None
    assert body["job_id"] != first["job_id"]


def test_one_account_cannot_store_more_than_its_quota(make_cloud, tmp_path):
    cloud = make_cloud(data_dir=tmp_path, user_storage_bytes=len(PAPER) + 10)
    jobs = Jobs(cloud)
    try:
        _, client, headers = cloud.person("ada@example.org")
        assert jobs.upload(client, headers).status_code == 201
        over = jobs.upload(client, headers, data=OTHER_PAPER)
        assert over.status_code == 413 and error_code(over) == "storage_quota_exceeded"
        assert len(cloud.rows("user_documents")) == 1 and len(stored_files(cloud)) == 1
        # A file the account already holds costs nothing more and is still answered.
        assert jobs.upload(client, headers).status_code == 200
        # Somebody else's quota is their own.
        _, bob_client, bob_headers = cloud.person("bob@example.org")
        assert jobs.upload(bob_client, bob_headers, data=OTHER_PAPER).status_code == 201
    finally:
        jobs.close()


def test_uploads_are_rate_limited_per_user(make_cloud, tmp_path):
    cloud = make_cloud(data_dir=tmp_path, upload_per_user=2)
    jobs = Jobs(cloud)
    try:
        _, client, headers = cloud.person("ada@example.org")
        codes = [
            jobs.upload(client, headers, data=PAPER + str(n).encode()).status_code for n in range(3)
        ]
        assert codes == [201, 201, 429]
        assert len(cloud.rows("user_documents")) == 2 and len(stored_files(cloud)) == 2
    finally:
        jobs.close()


def test_an_upload_without_a_token_is_refused_and_stores_nothing(cloud):
    refused = cloud.client().post("/v1/documents", content=PAPER)
    assert refused.status_code == 401 and error_code(refused) == "not_signed_in"
    assert stored_files(cloud) == []


def test_deleting_a_document_removes_the_record_the_file_and_the_chunks(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    document = jobs.upload(client, headers).json()["document"]
    jobs.drain()
    engine_id = cloud.rows("user_documents")[0]["engine_document_id"]
    assert jobs.store.get_document(engine_id) is not None and len(stored_files(cloud)) == 1

    gone = client.delete(f"/v1/documents/{document['document_id']}", headers=headers)
    assert gone.status_code == 204
    assert cloud.rows("user_documents") == [] and stored_files(cloud) == []
    assert jobs.store.get_document(engine_id) is None and jobs.store.chunks_of(engine_id) == []
