"""Rate limits, strict validation, one error body, request ids, headers, CORS, migrations."""

from __future__ import annotations

import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

import pytest
import sqlalchemy as sa
from cloud_fixtures import ORIGIN, PASSWORD, SAMPLE_ID
from pydantic import ValidationError
from test_prooflayer_imports import _requirement_name, imported_modules

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "prooflayer_cloud"


def sign_in(client, email: str, password: str = PASSWORD):
    return client.post("/v1/auth/sign-in", json={"email": email, "password": password})


# ---------------------------------------------------------------- rate limits


def test_sign_in_is_limited_per_account_whoever_asks_and_the_window_ends(make_cloud):
    cloud = make_cloud(signin_per_email=3)
    cloud.sign_up("ada@example.org")
    # Three wrong guesses from three different addresses use the account's allowance up.
    for n in range(3):
        assert (
            sign_in(cloud.client(f"192.0.2.{n}"), "ada@example.org", "wrong " * 3).status_code
            == 401
        )
    blocked = sign_in(cloud.client("192.0.2.99"), "ada@example.org")  # the RIGHT password
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(blocked.headers["retry-after"]) <= cloud.settings.rate_window_s
    assert cloud.rows("sessions") == []  # no session was opened while limited

    # Another account from the same address is not affected.
    cloud.sign_up("bob@example.org")
    assert sign_in(cloud.client("192.0.2.99"), "bob@example.org").status_code == 200

    cloud.clock.advance(cloud.settings.rate_window_s)  # the next window
    assert sign_in(cloud.client("192.0.2.99"), "ada@example.org").status_code == 200


def test_the_limit_counts_an_email_with_no_account_the_same_way(make_cloud):
    # If only real accounts were limited, "429 or 401" would tell which emails exist.
    cloud = make_cloud(signin_per_email=2)
    client = cloud.client()
    statuses = [sign_in(client, "nobody@example.org").status_code for _ in range(3)]
    assert statuses == [401, 401, 429]


def test_sign_in_is_limited_per_address_across_accounts(make_cloud):
    cloud = make_cloud(signin_per_address=3)
    noisy = cloud.client("192.0.2.50")
    statuses = [sign_in(noisy, f"user{n}@example.org").status_code for n in range(4)]
    assert statuses == [401, 401, 401, 429]
    # A caller at another address still gets through to the password check.
    assert sign_in(cloud.client("192.0.2.51"), "user9@example.org").status_code == 401


def test_sign_up_is_limited_per_address(make_cloud):
    cloud = make_cloud(signup_per_address=2)
    client = cloud.client("192.0.2.50")
    statuses = [
        client.post(
            "/v1/auth/sign-up", json={"email": f"u{n}@example.org", "password": PASSWORD}
        ).status_code
        for n in range(3)
    ]
    assert statuses == [201, 201, 429]
    assert len(cloud.rows("users")) == 2


def test_ask_is_limited_per_user(make_cloud):
    cloud = make_cloud(ask_per_user=2)
    _, ada, ada_headers = cloud.person("ada@example.org")
    _, bob, bob_headers = cloud.person("bob@example.org")
    question = {"question": "What was measured?"}
    statuses = [
        ada.post("/v1/ask", headers=ada_headers, json=question).status_code for _ in range(3)
    ]
    assert statuses == [202, 202, 429]
    assert len(cloud.rows("jobs")) == 2  # the refused question left nothing behind
    # Same address (the test clients share one), another user: not limited.
    assert bob.post("/v1/ask", headers=bob_headers, json=question).status_code == 202


def test_ask_is_limited_per_address_across_users(make_cloud):
    cloud = make_cloud(ask_per_address=3)
    _, _, ada_headers = cloud.person("ada@example.org")
    _, _, bob_headers = cloud.person("bob@example.org")
    shared = cloud.client("192.0.2.50")
    question = {"question": "What was measured?"}
    statuses = [
        shared.post("/v1/ask", headers=headers, json=question).status_code
        for headers in (ada_headers, bob_headers, ada_headers, bob_headers)
    ]
    assert statuses == [202, 202, 202, 429]
    elsewhere = cloud.client("192.0.2.51")
    assert elsewhere.post("/v1/ask", headers=bob_headers, json=question).status_code == 202


def test_the_counter_table_holds_no_email_address(make_cloud):
    cloud = make_cloud()
    sign_in(cloud.client(), "ada@example.org")
    keys = [row["key"] for row in cloud.rows("rate_counters")]
    assert len(keys) == 2 and not any("@" in key for key in keys), keys


# ----------------------------------------------------------------- validation

LONG = "x" * 129
BAD_SIGN_UPS = {
    "no @ in the email": {"email": "not-an-email", "password": PASSWORD},
    "a space in the email": {"email": "a b@example.org", "password": PASSWORD},
    "an email longer than 254": {"email": "a" * 250 + "@example.org", "password": PASSWORD},
    "a short password": {"email": "a@example.org", "password": "short"},
    "a password longer than 128": {"email": "a@example.org", "password": LONG},
    "the email as the password": {
        "email": "long.name@example.org",
        "password": "Long.Name@example.org",
    },
    "a number as the password": {"email": "a@example.org", "password": 123456789012},
    "an unknown field": {"email": "a@example.org", "password": PASSWORD, "is_admin": True},
    "no password": {"email": "a@example.org"},
    "a list, not an object": [],
}


@pytest.mark.parametrize("name", BAD_SIGN_UPS)
def test_sign_up_refuses(cloud, name):
    answer = cloud.client().post("/v1/auth/sign-up", json=BAD_SIGN_UPS[name])
    assert answer.status_code == 422, answer.text
    error = answer.json()["error"]
    assert error["code"] == "validation_error" and error["details"]
    # What was sent is not sent back: the body may hold a password.
    assert LONG not in answer.text and "Long.Name" not in answer.text
    assert cloud.rows("users") == []


BAD_QUESTIONS = {
    "a question of two letters": {"question": "ab"},
    "a question longer than 1000": {"question": "x" * 1001},
    "a number as the question": {"question": 5},
    "an unknown mode": {"question": "What was measured?", "mode": "fast"},
    "an id of the wrong shape": {
        "question": "What was measured?",
        "document_ids": ["1; DROP TABLE users"],
    },
    "one document twice": {
        "question": "What was measured?",
        "document_ids": [SAMPLE_ID, SAMPLE_ID],
    },
    "more than 20 documents": {
        "question": "What was measured?",
        "document_ids": [f"{n:032x}" for n in range(21)],
    },
    "an unknown field": {"question": "What was measured?", "owner_id": SAMPLE_ID},
}


@pytest.mark.parametrize("name", BAD_QUESTIONS)
def test_ask_refuses(cloud, name):
    _, client, headers = cloud.person("ada@example.org")
    answer = client.post("/v1/ask", headers=headers, json=BAD_QUESTIONS[name])
    assert answer.status_code == 422, answer.text
    assert answer.json()["error"]["code"] == "validation_error"
    assert cloud.rows("user_answers") == [] and cloud.rows("jobs") == []


@pytest.mark.parametrize(
    "path",
    [
        "/v1/documents/not-an-id",
        "/v1/documents/" + "G" * 32,
        "/v1/documents?limit=0",
        "/v1/documents?limit=101",
        "/v1/documents?offset=-1",
        "/v1/jobs?limit=ten",
    ],
)
def test_a_bad_id_or_page_is_refused(cloud, path):
    _, client, headers = cloud.person("ada@example.org")
    answer = client.get(path, headers=headers)
    assert answer.status_code == 422
    assert answer.json()["error"]["code"] == "validation_error"


def test_an_admin_change_must_say_what_to_change(cloud):
    _, client, admin = cloud.admin()
    for body in ({}, {"role": "owner"}, {"is_active": "no"}, {"role": "admin", "email": "x@y.zz"}):
        answer = client.patch(f"/v1/admin/users/{SAMPLE_ID}", headers=admin, json=body)
        assert answer.status_code == 422, body


def test_a_body_over_the_limit_is_refused_by_its_stated_size_and_by_its_real_size(cloud):
    limit = cloud.settings.max_body_bytes
    big = b'{"email": "a@example.org", "password": "' + b"x" * limit + b'"}'
    client = cloud.client()
    stated = client.post(
        "/v1/auth/sign-up", content=big, headers={"Content-Type": "application/json"}
    )
    assert stated.status_code == 413
    assert stated.json()["error"]["code"] == "body_too_large"
    assert stated.json()["error"]["request_id"] == stated.headers["x-request-id"]

    def in_pieces():  # sent without a Content-Length header
        yield big[:100]
        yield big[100:]

    unstated = client.post(
        "/v1/auth/sign-up", content=in_pieces(), headers={"Content-Type": "application/json"}
    )
    assert "content-length" not in unstated.request.headers
    assert unstated.status_code == 413
    assert unstated.json()["error"]["code"] == "body_too_large"
    assert cloud.rows("users") == []


def test_settings_refuse_an_open_cors_origin_a_non_postgres_url_and_weak_hashing(cloud):
    from prooflayer_cloud.settings import CloudSettings

    good = {"database_url": cloud.url}
    assert CloudSettings(**good).cors_origin  # the control: these values alone are accepted
    for bad in (
        {"cors_origin": "*"},
        {"cors_origin": "https://*.example.org"},
        {"cors_origin": "https://app.example.org/path"},
        {"cors_origin": "app.example.org"},
        {"database_url": "sqlite:///x.db"},
        {"argon2_memory_kib": 1024},
        {"argon2_time_cost": 1},
        {"access_ttl_s": 0},
    ):
        with pytest.raises(ValidationError):
            CloudSettings(**{**good, **bad})


# ------------------------------------------------- error body, ids, headers, CORS

EXPECTED_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'",
    "cache-control": "no-store",
    "cross-origin-resource-policy": "same-site",
    "strict-transport-security": "max-age=31536000; includeSubDomains",
}


def test_every_kind_of_answer_carries_the_security_headers_and_a_request_id(cloud, monkeypatch):
    _, _, headers = cloud.person("ada@example.org")
    client = cloud.client(raise_server_exceptions=False)

    def broken(*_args, **_kwargs):
        raise RuntimeError("secret detail: /srv/prooflayer/db.py line 12")

    monkeypatch.setattr(cloud.db, "list_jobs", broken)
    answers = {
        200: client.get("/v1/me", headers=headers),
        401: client.get("/v1/me"),
        404: client.get("/v1/no-such-route"),
        405: client.put("/v1/me", headers=headers),
        422: client.get("/v1/documents/x", headers=headers),
        500: client.get("/v1/jobs", headers=headers),
    }
    for status, answer in answers.items():
        assert answer.status_code == status, answer.text
        for name, value in EXPECTED_HEADERS.items():
            assert answer.headers.get(name) == value, f"{status}: {name}"
        assert len(answer.headers["x-request-id"]) >= 8
        if status >= 400:
            error = answer.json()["error"]  # the one error body, on every failure
            assert set(error) == {"code", "message", "details", "request_id", "trace_id"}
            assert error["request_id"] == answer.headers["x-request-id"]
            # Step 21: the trace of the request, the same value in the body and the header.
            assert error["trace_id"] == answer.headers["x-trace-id"]
    assert answers[500].json()["error"]["code"] == "internal_error"
    assert "secret detail" not in answers[500].text  # a bug's text stays in the log


def test_a_request_id_sent_by_the_caller_is_kept(cloud):
    answer = cloud.client().get("/health", headers={"X-Request-ID": "trace-1234"})
    assert answer.status_code == 200 and answer.headers["x-request-id"] == "trace-1234"
    assert answer.json()["migration"] == "c0003"


def test_hsts_is_not_sent_when_the_service_is_set_up_for_plain_http(make_cloud):
    cloud = make_cloud(cookie_secure=False)
    answer = cloud.client().get("/health")
    assert "strict-transport-security" not in answer.headers
    assert answer.headers["x-content-type-options"] == "nosniff"


def test_cors_allows_the_one_configured_origin_and_no_other(cloud):
    client = cloud.client()
    preflight = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization",
    }
    ours = client.options("/v1/ask", headers={"Origin": ORIGIN, **preflight})
    assert ours.status_code == 200
    assert ours.headers["access-control-allow-origin"] == ORIGIN  # the exact origin, never "*"
    assert ours.headers["access-control-allow-credentials"] == "true"

    theirs = client.options("/v1/ask", headers={"Origin": "https://evil.test", **preflight})
    assert theirs.status_code == 400
    assert "access-control-allow-origin" not in theirs.headers
    plain = client.get("/health", headers={"Origin": "https://evil.test"})
    assert "access-control-allow-origin" not in plain.headers
    assert (
        client.get("/health", headers={"Origin": ORIGIN}).headers["access-control-allow-origin"]
        == ORIGIN
    )


def test_the_docs_page_is_off_by_default_and_the_description_names_the_token(cloud, make_cloud):
    client = cloud.client()
    assert client.get("/docs").status_code == 404
    spec = client.get("/openapi.json").json()
    assert spec["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert spec["paths"]["/v1/documents"]["get"]["security"] == [{"HTTPBearer": []}]

    shown = make_cloud(docs_enabled=True).client().get("/docs")
    assert shown.status_code == 200
    assert "content-security-policy" not in shown.headers  # the page needs its script
    assert shown.headers["x-frame-options"] == "DENY"


# ------------------------------------------------------- migrations, CLI, imports


def test_the_migration_and_the_python_tables_agree(cloud):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from prooflayer_cloud import schema

    def ours(name, type_, _parent) -> bool:
        # The engine's tables are in the same database and are not this package's business.
        return type_ != "table" or name in schema.TABLE_NAMES

    with cloud.db._engine.connect() as conn:
        context = MigrationContext.configure(
            conn, opts={"include_name": ours, "compare_type": True}
        )
        assert compare_metadata(context, schema.metadata) == []
        tables = set(sa.inspect(conn).get_table_names())
    # Two migration histories side by side: the engine's and the service's.
    assert {"alembic_version", "cloud_alembic_version", "documents", "user_documents"} <= tables
    assert tables >= schema.TABLE_NAMES


def test_the_service_refuses_to_start_on_a_database_without_its_tables(postgres_url):
    from prooflayer_cloud.app import create_app
    from prooflayer_cloud.settings import CloudSettings

    # The engine's test database: reachable, the engine's tables are there, the service's
    # are not. That is a real installation where one of the two migrations was forgotten.
    with pytest.raises(RuntimeError, match="python -m prooflayer_cloud migrate"):
        create_app(CloudSettings(database_url=postgres_url))


def test_create_admin_makes_an_admin_who_can_sign_in(cloud):
    from prooflayer_cloud.__main__ import create_admin

    said = create_admin(cloud.settings, "Root@Example.org", PASSWORD)
    assert said.startswith("created the admin account")
    _, headers, body = cloud.sign_in("root@example.org")
    assert body["user"]["role"] == "admin"
    assert cloud.client().get("/v1/admin/users", headers=headers).status_code == 200
    with pytest.raises(ValidationError):  # the sign-up rules hold here too
        create_admin(cloud.settings, "weak@example.org", "short")


def test_the_service_imports_no_application_and_the_harness_in_one_file_only():
    """Until step 20 this test read "no application and no harness". Step 20 made ONE
    exception, on purpose (docs/DECISIONS.md entry 30): `dashboard.py` shows EvalBench's
    result files and imports EvalBench's own reader and comparison for that, so that no
    second copy of those rules exists. Every other file still imports neither, and no file
    imports the application (`patentflow`).
    """
    files = sorted(PACKAGE.rglob("*.py"))
    assert len(files) >= 9
    found = {p.name: imported_modules(p) & {"patentflow", "evalbench"} for p in files}
    assert {name: mods for name, mods in found.items() if mods} == {"dashboard.py": {"evalbench"}}


def test_everything_the_service_imports_is_declared_in_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extras = project["optional-dependencies"]
    declared = {
        _requirement_name(r)
        for r in [*project["dependencies"], *extras["prooflayer"], *extras["cloud"]]
    }
    used = set().union(*(imported_modules(p) for p in PACKAGE.rglob("*.py")))
    # `evalbench` is a package of this same repository and wheel (src/evalbench), like
    # `prooflayer`. Since step 20 one file of the service imports it (see the test above).
    first_party = {"prooflayer", "prooflayer_cloud", "evalbench", "__future__"}
    third_party = used - set(sys.stdlib_module_names) - first_party
    assert "argon2" in third_party  # the scan sees the package this step added
    provided_by = packages_distributions()
    undeclared = {
        module: sorted(provided_by.get(module, []))
        for module in sorted(third_party)
        if not {d.lower().replace("_", "-") for d in provided_by.get(module, [])} & declared
    }
    assert undeclared == {}
