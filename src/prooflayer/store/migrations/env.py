"""What Alembic runs to apply migrations. This file is run BY Alembic; nothing imports it.

A migration is a small script that changes the layout of a database (adds a table, a column).
Alembic keeps the id of the last one applied in a table called `alembic_version`, so it knows
which scripts are still to run.

Two ways in:

- from the code: `prooflayer.store.postgres.upgrade(url)` opens a connection and hands it over
  in `config.attributes["connection"]`;
- from the command line (`alembic upgrade head` in the repository root): the URL is read from
  the environment variable `PROOFLAYER_DATABASE_URL`.

Migrations are written by hand (`versions/`), not generated from the Python table
definitions. A test compares the two so they cannot drift apart
(`tests/test_prooflayer_store.py::test_the_migration_and_the_python_tables_agree`).
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import context

from prooflayer.store import schema


def run_migrations() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection, target_metadata=schema.metadata)
        with context.begin_transaction():
            context.run_migrations()
        return
    url = os.environ.get("PROOFLAYER_DATABASE_URL", "")
    if not url:
        raise RuntimeError("set PROOFLAYER_DATABASE_URL to the database to migrate")
    engine = sa.create_engine(url)
    with engine.connect() as own_connection:
        context.configure(connection=own_connection, target_metadata=schema.metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


# `context.config` exists only while Alembic is running a command. If something else imports
# this file (a test that imports every module of the package does), there is nothing to
# migrate and nothing may happen.
if hasattr(context, "config"):
    run_migrations()
