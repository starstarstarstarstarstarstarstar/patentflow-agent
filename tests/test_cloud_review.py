"""Faults an independent read of the code found after the first commit, one test each.

Every test here failed before its fix (the outputs are in `docs/cloud/DEBUGGING-NOTES.md`,
notes 5 to 11). They stay in one file so the list of what a second reader caught is visible.
"""

from __future__ import annotations

import logging

import pytest
from cloud_fixtures import PASSWORD
from fastapi.testclient import TestClient

from prooflayer_cloud.app import REFRESH_COOKIE


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def refresh_with(cloud, token: str, address: str = "192.0.2.66"):
    return cloud.client(address).post(
        "/v1/auth/refresh", headers={"Cookie": f"{REFRESH_COOKIE}={token}"}
    )


def test_create_admin_never_hands_admin_to_an_account_somebody_else_registered(cloud):
    from prooflayer_cloud.__main__ import create_admin, promote_admin

    # Sign-up is open and no email is confirmed: anybody can register the address the
    # operator is about to use, with a password only they know.
    cloud.sign_up("boss@example.org", "the attacker knows this")
    with pytest.raises(SystemExit, match="already has an account"):
        create_admin(cloud.settings, "boss@example.org", "the operator typed this")
    assert cloud.rows("users")[0]["role"] == "user"

    # Promoting is its own command and says whose password it is.
    said = promote_admin(cloud.settings, "Boss@Example.org")
    assert "keeps its own password" in said
    assert cloud.rows("users")[0]["role"] == "admin"
    with pytest.raises(SystemExit, match="no account"):
        promote_admin(cloud.settings, "nobody@example.org")


def test_create_admin_twice_is_harmless_and_does_not_switch_an_account_back_on(cloud):
    from prooflayer_cloud.__main__ import create_admin

    assert create_admin(cloud.settings, "root@example.org", PASSWORD).startswith("created")
    # A start-up script may run it on every start: an account that is already an admin is fine.
    assert "already an admin" in create_admin(cloud.settings, "root@example.org", PASSWORD)
    user_id = cloud.rows("users")[0]["user_id"]
    cloud.db.admin_update_user(user_id, {"is_active": False})
    create_admin(cloud.settings, "root@example.org", PASSWORD)
    assert cloud.rows("users")[0]["is_active"] is False


def test_a_thief_who_refreshes_first_is_caught_when_the_owner_refreshes_seconds_later(cloud):
    _, owner, _ = cloud.person("ada@example.org")
    stolen = owner.cookies[REFRESH_COOKIE]
    first = refresh_with(cloud, stolen)  # the thief is first
    assert first.status_code == 200
    thief_access = first.json()["access_token"]
    thief_refresh = first.cookies[REFRESH_COOKIE]

    cloud.clock.advance(3)  # the owner's page notices its token died and refreshes at once
    assert owner.post("/v1/auth/refresh").status_code == 401
    # That second use is the alarm: the session ends for the thief too.
    assert cloud.client().get("/v1/me", headers=bearer(thief_access)).status_code == 401
    assert refresh_with(cloud, thief_refresh).status_code == 401
    assert cloud.rows("sessions")[0]["revoked_reason"] == "refresh_reused"


def test_a_session_ends_at_its_maximum_age_however_often_it_is_refreshed(make_cloud):
    cloud = make_cloud(session_max_age_s=3600, refresh_ttl_s=1800)
    _, client, _ = cloud.person("ada@example.org")
    cloud.clock.advance(1500)
    assert client.post("/v1/auth/refresh").status_code == 200
    cloud.clock.advance(1500)
    assert client.post("/v1/auth/refresh").status_code == 200
    cloud.clock.advance(1500)  # 4500 s after sign-in; the refresh token itself is 1500 s old
    assert client.post("/v1/auth/refresh").status_code == 401
    assert cloud.rows("sessions")[0]["revoked_reason"] == "too_old"


def test_sign_out_ends_the_session_of_the_cookie_and_the_session_of_the_token(cloud):
    # Two accounts in two tabs of one browser: the cookie is B's, the token in this tab is A's.
    _, _, a_headers = cloud.person("ada@example.org")
    _, b_client, b_headers = cloud.person("bob@example.org")
    assert b_client.post("/v1/auth/sign-out", headers=a_headers).status_code == 204
    assert cloud.client().get("/v1/me", headers=a_headers).status_code == 401
    assert cloud.client().get("/v1/me", headers=b_headers).status_code == 401
    assert {s["revoked_reason"] for s in cloud.rows("sessions")} == {"sign_out"}


def test_no_session_is_opened_for_an_account_that_was_just_switched_off(cloud):
    # The order that matters: sign-in has already checked the password, THEN an admin
    # switches the account off, THEN sign-in opens the session. It must not open.
    user = cloud.sign_up("ada@example.org")
    cloud.db.admin_update_user(user["user_id"], {"is_active": False})
    opened = cloud.db.open_session(user["user_id"], "pla_x", "plr_x", cloud.clock(), 900, 3600)
    assert opened is None
    assert cloud.rows("sessions") == [] and cloud.rows("session_tokens") == []


def test_a_forwarded_for_header_does_not_buy_a_fresh_rate_limit(make_cloud):
    from prooflayer_cloud.__main__ import server_config

    cloud = make_cloud(signup_per_address=2)
    config = server_config(cloud.app, cloud.settings)
    config.load()  # builds the application exactly as `serve` runs it, without a socket
    # A caller on this machine (a tunnel, a proxy that passes the header through).
    client = TestClient(
        config.loaded_app, base_url="https://testserver", client=("127.0.0.1", 50000)
    )
    statuses = [
        client.post(
            "/v1/auth/sign-up",
            json={"email": f"u{n}@example.org", "password": PASSWORD},
            headers={"X-Forwarded-For": f"203.0.113.{n}"},
        ).status_code
        for n in range(3)
    ]
    assert statuses == [201, 201, 429]


def test_the_audit_lines_are_written_when_the_server_is_run(cloud, caplog):
    from prooflayer_cloud.__main__ import configure_logging

    audit = logging.getLogger("prooflayer_cloud.audit")
    package = logging.getLogger("prooflayer_cloud")
    before = (package.level, list(package.handlers))
    try:
        package.setLevel(logging.NOTSET)
        package.handlers.clear()
        configure_logging()
        assert audit.isEnabledFor(logging.INFO)
        assert package.handlers, "no handler: the lines would go nowhere"
        configure_logging()
        assert len(package.handlers) == 1  # calling it twice does not print every line twice
    finally:
        package.setLevel(before[0])
        package.handlers[:] = before[1]


def test_an_admin_list_of_everybodys_rows_is_written_to_the_audit_log(cloud, caplog):
    admin_user, client, admin = cloud.admin()
    with caplog.at_level("INFO", logger="prooflayer_cloud.audit"):
        for what in ("users", "documents", "answers", "jobs"):
            assert client.get(f"/v1/admin/{what}", headers=admin).status_code == 200
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("admin list")]
    assert lines == [
        f"admin list admin={admin_user['user_id']} what={what}"
        for what in ("users", "documents", "answers", "jobs")
    ]


BAD_TEXT = {
    "sign-up, a zero byte in the email": (
        "/v1/auth/sign-up",
        b'{"email": "a\\u0000b@example.org", "password": "correct horse battery"}',
    ),
    "sign-up, an email that grows when lower-cased": (
        "/v1/auth/sign-up",
        (
            '{"email": "' + "İ" * 240 + '@example.org", "password": "correct horse battery"}'
        ).encode(),
    ),
    "sign-in, a zero byte in the email": (
        "/v1/auth/sign-in",
        b'{"email": "a\\u0000b@example.org", "password": "correct horse battery"}',
    ),
    "sign-in, half a character in the password": (
        "/v1/auth/sign-in",
        b'{"email": "ada@example.org", "password": "\\ud800 correct horse"}',
    ),
    "ask, a zero byte in the question": ("/v1/ask", b'{"question": "What was\\u0000 measured?"}'),
}


@pytest.mark.parametrize("name", BAD_TEXT)
def test_text_the_database_cannot_store_is_refused_as_bad_input_not_as_a_server_error(cloud, name):
    _, _, headers = cloud.person("ada@example.org")
    path, body = BAD_TEXT[name]
    client = cloud.client(raise_server_exceptions=False)
    answer = client.post(
        path, content=body, headers={**headers, "Content-Type": "application/json"}
    )
    assert answer.status_code == 422, answer.text
    assert answer.json()["error"]["code"] == "validation_error"


def test_a_database_error_in_the_log_does_not_carry_the_values_that_were_sent(cloud, caplog):
    import sqlalchemy as sa

    with pytest.raises(sa.exc.DBAPIError) as caught:
        cloud.db.create_user(
            "x" * 300 + "@example.org", "$argon2id$secret-hash", "user", cloud.clock()
        )
    assert "secret-hash" not in str(caught.value) and "xxxx" not in str(caught.value)


def test_counters_of_keys_that_never_come_back_are_cleaned_up(make_cloud):
    cloud = make_cloud()
    for window in range(3):
        for n in range(5):
            cloud.client().post(
                "/v1/auth/sign-in",
                json={"email": f"made-up-{window}-{n}@example.org", "password": PASSWORD},
            )
        cloud.clock.advance(cloud.settings.rate_window_s)
    cloud.client().post(
        "/v1/auth/sign-in", json={"email": "last@example.org", "password": PASSWORD}
    )
    assert len(cloud.rows("rate_counters")) == 2  # this window's address and email, nothing older
