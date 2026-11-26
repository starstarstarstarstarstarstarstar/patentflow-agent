"""Both store back ends for the tests, behind one fixture.

A test that takes the fixture `prooflayer_store` runs twice: once on SQLite (a file in a temporary
folder) and once on PostgreSQL. The PostgreSQL run is SKIPPED, with the reason printed, when
the local container cannot be reached. A skip is not a pass: `pytest -rs` lists them.

The PostgreSQL tests never touch the database a person uses. They drop and re-create their
own database, `prooflayer_test`, once per test session, and build its tables by running the
real Alembic migration. So the migration is tested from zero on every run.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
import sqlalchemy as sa

from prooflayer.store import SqliteStore

# The local container started by `bash deploy/dev/pg.sh up`. The password is the one of that
# local container, which listens on 127.0.0.1 only. Another server: set the variable.
ADMIN_URL = os.environ.get(
    "PROOFLAYER_TEST_PG_URL", "postgresql+psycopg://prooflayer:prooflayer@127.0.0.1:8632/prooflayer"
)
TEST_DATABASE = "prooflayer_test"
START_HINT = "start it with: bash deploy/dev/pg.sh up"


def url_of_test_database() -> str:
    return sa.make_url(ADMIN_URL).set(database=TEST_DATABASE).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def postgres_url() -> str:
    """The URL of a freshly migrated test database, or a skip with the reason."""
    admin = sa.create_engine(
        ADMIN_URL, isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 3}
    )
    try:
        with admin.connect() as conn:
            # CREATE DATABASE cannot run inside a transaction, hence AUTOCOMMIT above.
            conn.execute(sa.text(f"DROP DATABASE IF EXISTS {TEST_DATABASE} WITH (FORCE)"))
            conn.execute(sa.text(f"CREATE DATABASE {TEST_DATABASE}"))
    except sa.exc.OperationalError as error:
        where = sa.make_url(ADMIN_URL)
        first_line = str(error.orig).strip().splitlines()[0] if error.orig else "no detail"
        pytest.skip(
            f"PostgreSQL is not reachable at {where.host}:{where.port} ({first_line}); {START_HINT}"
        )
    finally:
        admin.dispose()
    from prooflayer.store.postgres import upgrade

    url = url_of_test_database()
    upgrade(url)
    return url


@pytest.fixture(params=["sqlite", "postgres"])
def prooflayer_store(request: pytest.FixtureRequest, tmp_path) -> Iterator:
    """An empty store. Every test that takes it runs once per back end."""
    if request.param == "sqlite":
        made = SqliteStore(tmp_path / "store.sqlite3")
    else:
        from prooflayer.store.postgres import PostgresStore

        made = PostgresStore(request.getfixturevalue("postgres_url"))
        with made._engine.begin() as conn:
            # Empty every table before the test. CASCADE follows the foreign keys.
            conn.execute(sa.text("TRUNCATE documents, answers CASCADE"))
    yield made
    made.close()
