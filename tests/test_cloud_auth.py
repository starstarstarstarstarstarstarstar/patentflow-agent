"""Sign-up, sign-in, tokens: expiry, rotation, reuse, sign-out (decision D8)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from cloud_fixtures import ORIGIN, PASSWORD

from prooflayer_cloud.app import REFRESH_COOKIE
from prooflayer_cloud.security import token_hash


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def refresh_with(cloud, token: str, address: str = "192.0.2.66"):
    """Call refresh from a caller that holds only this token.

    The cookie is written as a header. Putting it into the test client's cookie jar by hand
    did NOT work: the jar files it under another host name and silently sends nothing, and
    the 401 that came back was for "no cookie", not for the thing under test.
    """
    return cloud.client(address).post(
        "/v1/auth/refresh", headers={"Cookie": f"{REFRESH_COOKIE}={token}"}
    )


def test_sign_up_makes_a_user_and_stores_an_argon2id_hash(cloud):
    made = cloud.sign_up("Ada@Example.org")
    assert made["email"] == "ada@example.org"  # stored lower-case
    assert made["role"] == "user" and made["is_active"] is True
    assert set(made) == {"user_id", "email", "role", "is_active", "created_at"}  # no hash
    (row,) = cloud.rows("users")
    assert row["password_hash"].startswith("$argon2id$")
    assert PASSWORD not in row["password_hash"]


def test_the_same_email_in_other_capitals_is_refused(cloud):
    cloud.sign_up("ada@example.org")
    again = cloud.client().post(
        "/v1/auth/sign-up", json={"email": "ADA@example.org", "password": PASSWORD}
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "email_taken"
    assert len(cloud.rows("users")) == 1


def test_nobody_can_sign_up_as_admin(cloud):
    asked = cloud.client().post(
        "/v1/auth/sign-up",
        json={"email": "eve@example.org", "password": PASSWORD, "role": "admin"},
    )
    assert asked.status_code == 422  # a field that is not listed is refused, not ignored
    assert cloud.rows("users") == []


def test_sign_in_gives_an_access_token_in_the_body_and_the_refresh_token_in_a_cookie(cloud):
    cloud.sign_up("ada@example.org")
    client = cloud.client()
    done = client.post("/v1/auth/sign-in", json={"email": "ada@example.org", "password": PASSWORD})
    assert done.status_code == 200
    body = done.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == cloud.settings.access_ttl_s
    assert body["access_token"].startswith("pla_")
    assert "plr_" not in done.text  # the refresh token is not in the body

    cookie = done.headers["set-cookie"]
    for attribute in ("HttpOnly", "Secure", "SameSite=strict", "Path=/v1/auth"):
        assert attribute in cookie, cookie
    me = client.get("/v1/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200 and me.json()["email"] == "ada@example.org"


def test_a_wrong_password_and_an_unknown_email_get_the_same_answer(cloud):
    cloud.sign_up("ada@example.org")
    client = cloud.client()
    wrong = client.post("/v1/auth/sign-in", json={"email": "ada@example.org", "password": "x" * 12})
    unknown = client.post(
        "/v1/auth/sign-in", json={"email": "bob@example.org", "password": PASSWORD}
    )
    assert wrong.status_code == unknown.status_code == 401
    strip = lambda r: {**r.json()["error"], "request_id": ""}  # noqa: E731
    assert strip(wrong) == strip(unknown)
    assert strip(wrong)["code"] == "invalid_credentials"
    assert cloud.rows("sessions") == []


def test_tokens_are_stored_as_hashes_only(cloud):
    cloud.sign_up("ada@example.org")
    client, _, body = cloud.sign_in("ada@example.org")
    access, refresh = body["access_token"], client.cookies[REFRESH_COOKIE]
    stored = {row["token_hash"]: row["kind"] for row in cloud.rows("session_tokens")}
    assert stored == {token_hash(access): "access", token_hash(refresh): "refresh"}
    assert access not in stored and refresh not in stored


def test_an_access_token_stops_working_when_its_time_is_up_and_refresh_gives_a_new_one(cloud):
    _, client, headers = cloud.person("ada@example.org")
    cloud.clock.advance(cloud.settings.access_ttl_s - 1)
    assert client.get("/v1/me", headers=headers).status_code == 200
    cloud.clock.advance(2)
    late = client.get("/v1/me", headers=headers)
    assert late.status_code == 401
    assert late.json()["error"]["code"] == "not_signed_in"
    assert late.headers["www-authenticate"] == "Bearer"

    renewed = client.post("/v1/auth/refresh")
    assert renewed.status_code == 200
    assert client.get("/v1/me", headers=bearer(renewed.json()["access_token"])).status_code == 200


def test_refresh_replaces_both_tokens_and_the_old_access_token_dies(cloud):
    _, client, headers = cloud.person("ada@example.org")
    old_refresh = client.cookies[REFRESH_COOKIE]
    renewed = client.post("/v1/auth/refresh")
    assert renewed.status_code == 200
    assert client.cookies[REFRESH_COOKIE] != old_refresh
    assert client.get("/v1/me", headers=headers).status_code == 401
    assert client.get("/v1/me", headers=bearer(renewed.json()["access_token"])).status_code == 200


def test_a_refresh_token_used_twice_ends_the_whole_session(cloud):
    _, client, _ = cloud.person("ada@example.org")
    stolen = client.cookies[REFRESH_COOKIE]  # a thief copies the cookie...
    renewed = client.post("/v1/auth/refresh")  # ...the owner refreshes first...
    assert renewed.status_code == 200
    new_access, new_refresh = renewed.json()["access_token"], client.cookies[REFRESH_COOKIE]

    cloud.clock.advance(cloud.settings.refresh_reuse_grace_s + 1)
    second = refresh_with(cloud, stolen)  # ...then, later, the thief tries the copy
    assert second.status_code == 401

    # The server cannot know which of the two is the owner, so the session is over for both.
    assert client.get("/v1/me", headers=bearer(new_access)).status_code == 401
    assert refresh_with(cloud, new_refresh).status_code == 401
    (session,) = cloud.rows("sessions")
    assert session["revoked_reason"] == "refresh_reused"


def test_two_refreshes_with_one_token_at_the_same_moment_give_one_new_pair(cloud):
    _, client, _ = cloud.person("ada@example.org")
    token = client.cookies[REFRESH_COOKIE]

    def refresh(_: int) -> int:
        return refresh_with(cloud, token).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = sorted(pool.map(refresh, range(6)))
    assert statuses == [200, 401, 401, 401, 401, 401]
    # Six tabs of one browser, not a theft: the session is still alive and holds exactly one
    # live pair (one access token; one refresh token that has not been used).
    (session,) = cloud.rows("sessions")
    assert session["revoked_at"] is None
    tokens = cloud.rows("session_tokens")
    assert sorted((t["kind"], t["used_at"] is None) for t in tokens) == [
        ("access", True),
        ("refresh", False),
        ("refresh", True),
    ]


def test_without_the_grace_the_slower_callers_end_the_session_of_the_fastest(make_cloud):
    # What the grace is for, shown by switching it off: six requests at once, one wins, and
    # the five "second uses" end the session the winner was just given.
    cloud = make_cloud(refresh_reuse_grace_s=0)
    _, client, _ = cloud.person("ada@example.org")
    token = client.cookies[REFRESH_COOKIE]
    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = sorted(pool.map(lambda _: refresh_with(cloud, token).status_code, range(6)))
    assert statuses == [200, 401, 401, 401, 401, 401]
    (session,) = cloud.rows("sessions")
    assert session["revoked_reason"] == "refresh_reused"


def test_a_second_use_moments_later_is_refused_without_ending_the_session(cloud):
    _, client, _ = cloud.person("ada@example.org")
    old = client.cookies[REFRESH_COOKIE]
    renewed = client.post("/v1/auth/refresh")
    cloud.clock.advance(cloud.settings.refresh_reuse_grace_s)  # the last moment of the grace
    assert refresh_with(cloud, old).status_code == 401  # the second caller gets nothing
    assert client.get("/v1/me", headers=bearer(renewed.json()["access_token"])).status_code == 200
    cloud.clock.advance(1)  # one second later the same act ends the session
    assert refresh_with(cloud, old).status_code == 401
    assert client.get("/v1/me", headers=bearer(renewed.json()["access_token"])).status_code == 401


def test_a_refresh_token_stops_working_when_its_time_is_up(cloud):
    _, client, _ = cloud.person("ada@example.org")
    cloud.clock.advance(cloud.settings.refresh_ttl_s + 1)
    late = client.post("/v1/auth/refresh")
    assert late.status_code == 401
    assert "Max-Age=0" in late.headers["set-cookie"]  # the browser is told to forget it


def test_one_kind_of_token_is_not_accepted_as_the_other(cloud):
    (
        _,
        client,
        _,
    ) = cloud.person("ada@example.org")
    refresh = client.cookies[REFRESH_COOKIE]
    assert client.get("/v1/me", headers=bearer(refresh)).status_code == 401
    _, _, body = cloud.sign_in("ada@example.org")
    assert refresh_with(cloud, body["access_token"]).status_code == 401
    # Control: the same helper with a real refresh token IS accepted, so the 401 above is
    # about the kind of token and not about how the helper sends it.
    assert refresh_with(cloud, refresh).status_code == 200


def test_sign_out_ends_the_access_token_and_the_refresh_token_at_once(cloud):
    _, client, headers = cloud.person("ada@example.org")
    refresh = client.cookies[REFRESH_COOKIE]
    assert client.post("/v1/auth/sign-out").status_code == 204
    assert REFRESH_COOKIE not in client.cookies
    assert client.get("/v1/me", headers=headers).status_code == 401
    assert refresh_with(cloud, refresh).status_code == 401
    assert cloud.rows("sessions")[0]["revoked_reason"] == "sign_out"
    assert client.post("/v1/auth/sign-out").status_code == 204  # twice is fine


def test_sign_out_with_only_the_access_token_works_too(cloud):
    cloud.sign_up("ada@example.org")
    _, headers, _ = cloud.sign_in("ada@example.org")
    bare = cloud.client()  # no cookie: a program, not a browser
    assert bare.post("/v1/auth/sign-out", headers=headers).status_code == 204
    assert bare.get("/v1/me", headers=headers).status_code == 401


def test_sign_out_all_ends_every_session_of_the_user_and_nobody_elses(cloud):
    _, _, first = cloud.person("ada@example.org")
    _, second, _ = cloud.sign_in("ada@example.org")
    _, other_client, other = cloud.person("bob@example.org")
    assert cloud.client().post("/v1/auth/sign-out-all", headers=first).status_code == 204
    assert cloud.client().get("/v1/me", headers=first).status_code == 401
    assert cloud.client().get("/v1/me", headers=second).status_code == 401
    assert other_client.get("/v1/me", headers=other).status_code == 200


def test_a_switched_off_account_is_out_at_once_and_cannot_come_back(cloud):
    user, client, headers = cloud.person("ada@example.org")
    _, admin_client, admin = cloud.admin()
    off = admin_client.patch(
        f"/v1/admin/users/{user['user_id']}", headers=admin, json={"is_active": False}
    )
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert client.get("/v1/me", headers=headers).status_code == 401
    assert client.post("/v1/auth/refresh").status_code == 401
    again = cloud.client().post(
        "/v1/auth/sign-in", json={"email": "ada@example.org", "password": PASSWORD}
    )
    assert again.status_code == 401 and again.json()["error"]["code"] == "invalid_credentials"


def test_the_cookie_routes_refuse_a_request_started_by_another_site(cloud):
    _, client, _ = cloud.person("ada@example.org")
    foreign = client.post("/v1/auth/refresh", headers={"Origin": "https://evil.test"})
    assert foreign.status_code == 403
    assert foreign.json()["error"]["code"] == "origin_not_allowed"
    assert (
        client.post("/v1/auth/sign-out", headers={"Origin": "https://evil.test"}).status_code == 403
    )
    # The refused request did not use the token up: our own front end can still refresh.
    assert client.post("/v1/auth/refresh", headers={"Origin": ORIGIN}).status_code == 200


def test_a_hash_made_with_weaker_settings_is_remade_at_sign_in(cloud, make_cloud):
    cloud.sign_up("ada@example.org")
    before = cloud.rows("users")[0]["password_hash"]
    # The same database, now with a higher cost setting.
    from cloud_fixtures import Cloud

    stronger = Cloud(cloud.url, argon2_time_cost=3)
    try:
        stronger.sign_in("ada@example.org")
        after = stronger.rows("users")[0]["password_hash"]
        assert after != before and "t=3" in after and "t=2" in before
        stronger.sign_in("ada@example.org")  # and the password still works
    finally:
        stronger.db.close()
