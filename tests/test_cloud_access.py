"""Who may read what: no route without sign-in, nothing of another user's, admin routes for admins.

Three of these tests WALK THE ROUTE TABLE instead of naming routes. A route added next month
is checked on the day it is added, without anybody remembering to write a test for it.
"""

from __future__ import annotations

import re
from pathlib import Path

from cloud_fixtures import SAMPLE_ID

# The only routes that answer without an access token. Adding a line here is a decision.
PUBLIC = {
    ("GET", "/health"),
    ("POST", "/v1/auth/sign-up"),
    ("POST", "/v1/auth/sign-in"),
    ("POST", "/v1/auth/refresh"),
    ("POST", "/v1/auth/sign-out"),
}


def api_routes(app) -> list[tuple[str, str]]:
    """Every (method, path) of the application, read from its OpenAPI description.

    Why not `app.routes`: this FastAPI version keeps an included router as one private object
    there, and a loop over it found NO route at all (the tests below then passed on an empty
    list until a count was asserted). The OpenAPI description is the public list.
    Its one blind spot is a route marked `include_in_schema=False`; the next test forbids that.
    """
    methods = {"get", "post", "put", "patch", "delete"}
    return sorted(
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        for method in item
        if method in methods
    )


def test_no_route_is_hidden_from_the_description_the_walks_read():
    source = Path(__file__).resolve().parents[1] / "src" / "prooflayer_cloud"
    hidden = [p.name for p in source.rglob("*.py") if "include_in_schema" in p.read_text()]
    assert hidden == []


def fill(path: str, ids: dict[str, str] | None = None) -> str:
    """`/v1/jobs/{job_id}` -> `/v1/jobs/<an id>`: the named one, or one that belongs to nothing."""
    return re.sub(r"\{(\w+)\}", lambda m: (ids or {}).get(m.group(1), SAMPLE_ID), path)


def seed(cloud, user: dict, headers: dict) -> dict[str, str]:
    """One document, one answer and one job owned by `user`. Returns their ids by parameter name."""
    document = cloud.db.create_document(user["user_id"], "Paper A", "a.pdf", cloud.clock())
    asked = cloud.client().post(
        "/v1/ask",
        headers=headers,
        json={"question": "What was measured?", "document_ids": [document["document_id"]]},
    )
    assert asked.status_code == 202, asked.text
    return {
        "document_id": document["document_id"],
        "answer_id": asked.json()["answer_id"],
        "job_id": asked.json()["job_id"],
    }


def counts(cloud) -> tuple[int, int, int]:
    return tuple(len(cloud.rows(t)) for t in ("user_documents", "user_answers", "jobs"))


def test_every_route_outside_the_public_list_refuses_a_caller_without_a_token(cloud):
    routes = api_routes(cloud.app)
    assert set(routes) >= PUBLIC, "the public list names a route that does not exist"
    private = [r for r in routes if r not in PUBLIC]
    assert len(private) >= 18, private  # the walk found the routes (an empty walk proves nothing)
    client = cloud.client()
    for method, path in private:
        for headers in (
            {},
            {"Authorization": "Bearer pla_not-a-real-token"},
            {"Authorization": "Basic eA=="},
        ):
            answer = client.request(method, fill(path), headers=headers, json={})
            assert answer.status_code == 401, f"{method} {path} answered {answer.status_code}"
            assert answer.json()["error"]["code"] == "not_signed_in"


def test_every_admin_route_refuses_an_ordinary_user(cloud):
    _, client, headers = cloud.person("ada@example.org")
    admin_routes = [r for r in api_routes(cloud.app) if r[1].startswith("/v1/admin")]
    assert len(admin_routes) >= 8, admin_routes
    for method, path in admin_routes:
        answer = client.request(method, fill(path), headers=headers, json={"is_active": False})
        assert answer.status_code == 403, f"{method} {path} answered {answer.status_code}"
        assert answer.json()["error"]["code"] == "admin_only"
    assert cloud.rows("users")[0]["is_active"] is True  # and nothing was changed


def test_a_user_gets_nothing_of_another_user_on_any_route(cloud):
    ada, _, ada_headers = cloud.person("ada@example.org")
    _, bob_client, bob_headers = cloud.person("bob@example.org")
    ids = seed(cloud, ada, ada_headers)
    before = counts(cloud)

    item_routes = [
        (method, path)
        for method, path in api_routes(cloud.app)
        if "{" in path and not path.startswith("/v1/admin")
    ]
    # Every kind of thing a user owns has at least one route in the walk.
    for name in ids:
        assert any("{" + name + "}" in path for _, path in item_routes), name

    for method, path in item_routes:
        theirs = bob_client.request(method, fill(path, ids), headers=bob_headers)
        nothing = bob_client.request(method, fill(path), headers=bob_headers)
        assert theirs.status_code == 404, f"{method} {path} answered {theirs.status_code}"
        # "Somebody else's" and "does not exist" are the same answer, word for word.
        # (The two ids that name the REQUEST differ by design and are left out.)
        strip = lambda r: {**r.json()["error"], "request_id": "", "trace_id": ""}  # noqa: E731
        assert strip(theirs) == strip(nothing)
    assert counts(cloud) == before  # Bob's DELETE removed nothing

    # Bob's lists are empty, and Bob cannot aim a question at Ada's document.
    for path in ("/v1/documents", "/v1/answers", "/v1/jobs"):
        assert bob_client.get(path, headers=bob_headers).json() == []
    aimed = bob_client.post(
        "/v1/ask",
        headers=bob_headers,
        json={"question": "What was measured?", "document_ids": [ids["document_id"]]},
    )
    assert aimed.status_code == 404 and aimed.json()["error"]["code"] == "document_not_found"
    assert counts(cloud) == before

    # Bob's POST to Ada's job (cancel) changed nothing either: a count would not show that.
    assert {j["status"] for j in cloud.rows("jobs")} == {"queued"}

    # Control: the owner gets a real answer from every one of the same routes, so the 404s
    # above are about WHO asked and not about a broken route. Reads first, then the cancel,
    # DELETE last. Two routes show a FINISHED answer; Ada's is still queued, and their real
    # answer to the owner is then 409 `answer_not_ready` (to Bob the same routes said 404).
    order = {"GET": 0, "POST": 1, "DELETE": 2}
    ada_client = cloud.client()
    for method, path in sorted(item_routes, key=lambda r: order[r[0]]):
        own = ada_client.request(method, fill(path, ids), headers=ada_headers)
        if path.endswith(("/claims", "/evidence")):
            assert own.status_code == 409 and own.json()["error"]["code"] == "answer_not_ready"
        elif path.endswith("/passages"):
            # The same for a document nobody has ingested yet (no worker runs in this test).
            assert own.status_code == 409 and own.json()["error"]["code"] == "document_not_ready"
        else:
            assert own.status_code in (200, 204), f"{method} {path} answered {own.status_code}"
    assert {j["status"] for j in cloud.rows("jobs")} == {"cancelled"}  # Ada's cancel did work


def test_an_admin_reads_every_users_things_through_the_admin_routes_only(cloud):
    ada, _, ada_headers = cloud.person("ada@example.org")
    ids = seed(cloud, ada, ada_headers)
    admin_user, client, admin = cloud.admin()

    for name, path in (
        ("document_id", "/v1/admin/documents/{document_id}"),
        ("answer_id", "/v1/admin/answers/{answer_id}"),
        ("job_id", "/v1/admin/jobs/{job_id}"),
    ):
        one = client.get(fill(path, ids), headers=admin)
        assert one.status_code == 200, one.text
        assert one.json()[name] == ids[name] and one.json()["owner_id"] == ada["user_id"]
        listed = client.get(path.rsplit("/", 1)[0], headers=admin)
        assert [row[name] for row in listed.json()] == [ids[name]]
    users = client.get("/v1/admin/users", headers=admin).json()
    assert {u["email"] for u in users} == {"ada@example.org", "admin@example.org"}

    # The ordinary routes show an admin the admin's OWN things, like anybody else: reading
    # across users happens in one place, where it is logged.
    assert client.get(f"/v1/documents/{ids['document_id']}", headers=admin).status_code == 404
    assert client.get("/v1/documents", headers=admin).json() == []
    assert admin_user["user_id"] != ada["user_id"]


def test_an_admin_read_of_another_users_document_is_written_to_the_audit_log(cloud, caplog):
    ada, _, ada_headers = cloud.person("ada@example.org")
    ids = seed(cloud, ada, ada_headers)
    admin_user, client, admin = cloud.admin()
    with caplog.at_level("INFO", logger="prooflayer_cloud.audit"):
        client.get(f"/v1/admin/documents/{ids['document_id']}", headers=admin)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("admin read")]
    assert lines == [
        f"admin read admin={admin_user['user_id']} document={ids['document_id']} owner={ada['user_id']}"
    ]


def test_an_admin_can_promote_a_user_but_cannot_change_their_own_account(cloud):
    ada, ada_client, ada_headers = cloud.person("ada@example.org")
    admin_user, client, admin = cloud.admin()
    assert ada_client.get("/v1/admin/users", headers=ada_headers).status_code == 403
    promoted = client.patch(
        f"/v1/admin/users/{ada['user_id']}", headers=admin, json={"role": "admin"}
    )
    assert promoted.status_code == 200 and promoted.json()["role"] == "admin"
    # The role is read from the database on each request: the token Ada already holds works.
    assert ada_client.get("/v1/admin/users", headers=ada_headers).status_code == 200

    for change in ({"role": "user"}, {"is_active": False}):
        own = client.patch(f"/v1/admin/users/{admin_user['user_id']}", headers=admin, json=change)
        assert own.status_code == 409 and own.json()["error"]["code"] == "not_on_yourself"
    missing = client.patch(f"/v1/admin/users/{SAMPLE_ID}", headers=admin, json={"role": "admin"})
    assert missing.status_code == 404


def test_a_user_deletes_their_own_document_and_lists_are_paged(cloud):
    ada, client, headers = cloud.person("ada@example.org")
    made = [
        cloud.db.create_document(ada["user_id"], f"Paper {n}", f"{n}.pdf", cloud.clock())
        for n in range(3)
    ]
    assert len(client.get("/v1/documents", headers=headers).json()) == 3
    assert len(client.get("/v1/documents?limit=2", headers=headers).json()) == 2
    assert len(client.get("/v1/documents?limit=2&offset=2", headers=headers).json()) == 1
    gone = client.delete(f"/v1/documents/{made[0]['document_id']}", headers=headers)
    assert gone.status_code == 204
    assert client.get(f"/v1/documents/{made[0]['document_id']}", headers=headers).status_code == 404
    assert len(client.get("/v1/documents", headers=headers).json()) == 2


def test_removing_an_account_removes_what_it_owned(cloud):
    ada, _, headers = cloud.person("ada@example.org")
    seed(cloud, ada, headers)
    import sqlalchemy as sa

    with cloud.db._engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE user_id = :u"), {"u": ada["user_id"]})
    assert counts(cloud) == (0, 0, 0)
    assert cloud.rows("sessions") == [] and cloud.rows("session_tokens") == []
