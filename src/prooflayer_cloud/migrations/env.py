"""What Alembic runs to apply the service's migrations. Run BY Alembic; nothing imports it.

The service's tables live in the same database as the engine's, and each set has its own
list of migrations. Alembic remembers the last one applied in a table; two lists need two
such tables, so this one is called `cloud_alembic_version` (the engine keeps `alembic_version`).

The connection always comes from `prooflayer_cloud.db.upgrade(url)`.
"""

from __future__ import annotations

from alembic import context

from prooflayer_cloud import schema

VERSION_TABLE = "cloud_alembic_version"


def run_migrations() -> None:
    connection = context.config.attributes.get("connection")
    if connection is None:
        raise RuntimeError("run the migrations with: python -m prooflayer_cloud migrate")
    context.configure(
        connection=connection, target_metadata=schema.metadata, version_table=VERSION_TABLE
    )
    with context.begin_transaction():
        context.run_migrations()


# `context.config` exists only while Alembic is running a command (see the engine's env.py).
if hasattr(context, "config"):
    run_migrations()
