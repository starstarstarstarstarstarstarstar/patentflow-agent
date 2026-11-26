"""The web service for the tests: a real PostgreSQL, a clock that can be moved, small helpers.

Nothing here is faked except the time. Passwords are hashed with real argon2id (at the lowest
cost the settings allow, so the suite stays quick), tokens are stored in the real tables and
every request goes through the real middleware.

The tests are SKIPPED, with the reason printed, when the local container cannot be reached
(`bash deploy/dev/pg.sh up`). A skip is not a pass: `pytest -rs` lists them.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from prooflayer_stores import ADMIN_URL

ORIGIN = "https://app.test"
PASSWORD = "correct horse battery"  # 21 characters; only ever used inside the test database
SAMPLE_ID = "0" * 32  # has the shape of an id and belongs to nothing


class Clock:
    """The service asks this for the time, so a test can jump ahead instead of waiting."""

    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class Cloud:
    """One running application plus the helpers the tests share."""

    def __init__(self, url: str, **overrides: object) -> None:
        from prooflayer_cloud.app import create_app
        from prooflayer_cloud.settings import CloudSettings

        self.url = url
        self.clock = Clock()
        values: dict[str, object] = {
            "database_url": url,
            "cors_origin": ORIGIN,
            # The smallest cost the settings accept (19 MiB, 2 passes): still real argon2id.
            "argon2_memory_kib": 19456,
            "argon2_time_cost": 2,
            "argon2_parallelism": 1,
            **overrides,
        }
        self.settings = CloudSettings(**values)
        self.app = create_app(self.settings, clock=self.clock)
        self.db = self.app.state.db
        self._people = 0

    def client(self, address: str = "198.51.100.7", **kwargs: object) -> TestClient:
        """A new caller with its own cookie jar. https, because the cookie is `Secure`."""
        return TestClient(
            self.app, base_url="https://testserver", client=(address, 50000), **kwargs
        )

    def sign_up(self, email: str, password: str = PASSWORD) -> dict:
        # A new address per sign-up, so building the people of a test never trips the
        # sign-up limit by accident.
        self._people += 1
        done = self.client(f"203.0.113.{self._people}").post(
            "/v1/auth/sign-up", json={"email": email, "password": password}
        )
        assert done.status_code == 201, done.text
        return done.json()

    def sign_in(self, email: str, password: str = PASSWORD, client: TestClient | None = None):
        """Sign in and return (client, headers, body). The client keeps the refresh cookie."""
        client = client or self.client()
        done = client.post("/v1/auth/sign-in", json={"email": email, "password": password})
        assert done.status_code == 200, done.text
        body = done.json()
        return client, {"Authorization": f"Bearer {body['access_token']}"}, body

    def person(self, email: str):
        """Sign up and sign in: (user, client, headers)."""
        user = self.sign_up(email)
        client, headers, _ = self.sign_in(email)
        return user, client, headers

    def admin(self, email: str = "admin@example.org"):
        user = self.sign_up(email)
        self.db.admin_update_user(user["user_id"], {"role": "admin"})
        client, headers, _ = self.sign_in(email)
        return user, client, headers

    def rows(self, table: str) -> list[dict]:
        with self.db._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(f"SELECT * FROM {table}")).mappings()]


CLOUD_TEST_DATABASE = "prooflayer_cloud_test"


@pytest.fixture(scope="session")
def cloud_url(postgres_url: str) -> str:
    """A database of the service's own, holding the engine's tables AND the service's.

    Taking `postgres_url` first gives the skip-with-a-reason when the container is down.
    The service gets its OWN test database because the engine's tests assert that theirs
    holds the engine's tables and nothing else (the first version of this fixture added the
    service's tables there and broke that test). Both migrations are run here, in the order a
    real installation runs them, so two histories in one database are tested on every run.
    """
    from prooflayer.store.postgres import upgrade as upgrade_engine
    from prooflayer_cloud.db import upgrade as upgrade_service

    admin = sa.create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(sa.text(f"DROP DATABASE IF EXISTS {CLOUD_TEST_DATABASE} WITH (FORCE)"))
            conn.execute(sa.text(f"CREATE DATABASE {CLOUD_TEST_DATABASE}"))
    finally:
        admin.dispose()
    url = sa.make_url(ADMIN_URL).set(database=CLOUD_TEST_DATABASE)
    url = url.render_as_string(hide_password=False)
    upgrade_engine(url)
    upgrade_service(url)
    return url


@pytest.fixture
def make_cloud(cloud_url: str) -> Iterator:
    """`make_cloud(setting=value)` builds an application on emptied tables."""
    made: list[Cloud] = []

    def build(**overrides: object) -> Cloud:
        from prooflayer_cloud import schema

        cloud = Cloud(cloud_url, **overrides)
        with cloud.db._engine.begin() as conn:
            conn.execute(sa.text(f"TRUNCATE {', '.join(sorted(schema.TABLE_NAMES))} CASCADE"))
        made.append(cloud)
        return cloud

    yield build
    for cloud in made:
        cloud.db.close()


@pytest.fixture
def cloud(make_cloud) -> Cloud:
    return make_cloud()
