"""Command line of the web service.

    python -m prooflayer_cloud migrate               make or update the service's tables
    python -m prooflayer_cloud create-admin EMAIL    make an admin (or promote an account)
    python -m prooflayer_cloud serve                 run the server

All three read `PROOFLAYER_CLOUD_DATABASE_URL`. `create-admin` reads the password from
`PROOFLAYER_CLOUD_ADMIN_PASSWORD` or asks for it. It is never a command-line argument: those
are visible to every user of the machine in the process list and stay in the shell history.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from datetime import UTC, datetime

from prooflayer_cloud.db import CloudDb, upgrade
from prooflayer_cloud.schemas import SignUpIn
from prooflayer_cloud.security import Passwords
from prooflayer_cloud.settings import CloudSettings


def create_admin(settings: CloudSettings, email: str, password: str | None) -> str:
    """Make `email` an admin. Returns one line saying what was done."""
    db = CloudDb(settings.database_url)
    try:
        existing = db.user_by_email(email.strip().lower())
        if existing is not None:
            # The account keeps its own password: this command does not reset one.
            db.admin_update_user(existing["user_id"], {"role": "admin", "is_active": True})
            return f"promoted the existing account {existing['user_id']} to admin"
        if password is None:
            raise SystemExit("no account has that email, so a password is needed")
        checked = SignUpIn(email=email, password=password)  # the same rules as sign-up
        hasher = Passwords(
            memory_kib=settings.argon2_memory_kib,
            time_cost=settings.argon2_time_cost,
            parallelism=settings.argon2_parallelism,
        )
        made = db.create_user(checked.email, hasher.hash(password), "admin", datetime.now(UTC))
        assert made is not None
        return f"created the admin account {made['user_id']}"
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m prooflayer_cloud")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    commands.add_parser("serve")
    commands.add_parser("create-admin").add_argument("email")
    args = parser.parse_args(argv)
    settings = CloudSettings()

    if args.command == "migrate":
        print(f"the service's tables are at migration {upgrade(settings.database_url)}")
    elif args.command == "create-admin":
        password = os.environ.get("PROOFLAYER_CLOUD_ADMIN_PASSWORD")
        if password is None and sys.stdin.isatty():
            password = getpass.getpass("Password for the new admin: ")
        print(create_admin(settings, args.email, password))
    else:
        import uvicorn

        from prooflayer_cloud.app import create_app

        # server_header=False: do not announce which server software answers.
        uvicorn.run(
            create_app(settings), host=settings.host, port=settings.port, server_header=False
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
