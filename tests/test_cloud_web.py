"""What the front end (cloud/web) depends on in the service.

Two things: a route that returns a document's passages (the "document view" screen), and a
copy of the service's OpenAPI schema that the TypeScript types are generated from. The copy
is checked here, so a change to the service that the front end has not followed fails a test.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from cloud_jobs import CALCINED as CALCINED_CLAIM
from cloud_jobs import QUESTION, Jobs, drafted

WEB = Path(__file__).resolve().parents[1] / "cloud" / "web"


@pytest.fixture
def cloud(make_cloud, tmp_path):
    return make_cloud(data_dir=tmp_path)


@pytest.fixture
def jobs(cloud):
    made = Jobs(cloud)
    yield made
    made.close()


def test_the_owner_can_read_the_passages_of_a_document_and_nobody_else_can(cloud, jobs):
    _, client, headers = cloud.person("ada@example.org")
    document_id = jobs.upload(client, headers).json()["document"]["document_id"]

    # Before the worker has run there is nothing to show, and the answer says so.
    early = client.get(f"/v1/documents/{document_id}/passages", headers=headers)
    assert early.status_code == 409
    assert early.json()["error"]["code"] == "document_not_ready"

    jobs.drain()
    body = client.get(f"/v1/documents/{document_id}/passages", headers=headers).json()
    assert body["document"]["document_id"] == document_id
    assert body["total"] == len(body["passages"]) >= 1
    assert "calcined at 800 C for 4 hours" in " ".join(p["text"] for p in body["passages"])
    assert [p["ordinal"] for p in body["passages"]] == sorted(
        p["ordinal"] for p in body["passages"]
    )
    assert all(p["pages"] == [1] for p in body["passages"])

    # Paging: one passage a page, and the total stays the whole count.
    one = client.get(
        f"/v1/documents/{document_id}/passages", headers=headers, params={"limit": 1}
    ).json()
    assert len(one["passages"]) == 1 and one["total"] == body["total"]

    # Somebody else's token: the same 404 as for an id that does not exist.
    _, other, other_headers = cloud.person("eve@example.org")
    stranger = other.get(f"/v1/documents/{document_id}/passages", headers=other_headers)
    assert stranger.status_code == 404
    assert stranger.json()["error"]["code"] == "document_not_found"


def test_the_schema_names_the_fields_the_evidence_inspector_reads(cloud, jobs):
    # The claims used to be `list[dict]` in the schema: the generated TypeScript type was
    # "anything", and a renamed field in the engine would not have failed any check.
    schemas = cloud.app.openapi()["components"]["schemas"]
    assert {"claim_id", "statement", "support", "evidence", "checks"} <= set(
        schemas["ClaimOut"]["properties"]
    )
    assert {"name", "passed", "detail"} <= set(schemas["CheckOut"]["properties"])
    assert {"quote", "found_in_source", "claim_kept"} <= set(schemas["QuoteOut"]["properties"])

    # Naming the fields must not drop the ones that are not named.
    _, client, headers = cloud.person("ada@example.org")
    jobs.upload(client, headers)
    jobs.drain()
    asked = client.post("/v1/ask", json={"question": QUESTION}, headers=headers).json()
    jobs.replies = [drafted(CALCINED_CLAIM)]
    jobs.drain()
    stored = cloud.db.get_answer(cloud.rows("users")[0]["user_id"], asked["answer_id"])["body"]
    served = client.get(f"/v1/answers/{asked['answer_id']}/claims", headers=headers).json()
    assert served["claims"] == stored["claims"]


def test_the_front_ends_copy_of_the_schema_is_the_services_schema(cloud):
    # To bring the copy up to date (the service needs a database to start, so the test
    # that has one writes the file):
    #   PROOFLAYER_WRITE_OPENAPI=1 .venv/bin/pytest tests/test_cloud_web.py -k copy
    #   then, in cloud/web: pnpm run generate
    schema = json.loads(json.dumps(cloud.app.openapi()))
    path = WEB / "openapi.json"
    if os.environ.get("PROOFLAYER_WRITE_OPENAPI") == "1":
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8")) == schema
