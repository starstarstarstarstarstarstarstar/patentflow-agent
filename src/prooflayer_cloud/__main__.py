"""Command line of the web service.

    python -m prooflayer_cloud migrate               make or update the service's tables
    python -m prooflayer_cloud create-admin EMAIL    make a NEW admin account
    python -m prooflayer_cloud promote-admin EMAIL   give the admin role to an existing account
    python -m prooflayer_cloud serve                 run the server
    python -m prooflayer_cloud worker [--once]       run background jobs (see worker.py)
    python -m prooflayer_cloud sweep                 queue stuck jobs again, once, and say how many

All of them read `PROOFLAYER_CLOUD_DATABASE_URL`. `create-admin` reads the password from
`PROOFLAYER_CLOUD_ADMIN_PASSWORD` or asks for it. It is never a command-line argument: those
are visible to every user of the machine in the process list and stay in the shell history.
"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys
from datetime import UTC, datetime
from typing import Any

from prooflayer_cloud.db import CloudDb, upgrade
from prooflayer_cloud.schemas import SignUpIn
from prooflayer_cloud.security import Passwords
from prooflayer_cloud.settings import CloudSettings


def _hasher(settings: CloudSettings) -> Passwords:
    return Passwords(
        memory_kib=settings.argon2_memory_kib,
        time_cost=settings.argon2_time_cost,
        parallelism=settings.argon2_parallelism,
    )


def create_admin(settings: CloudSettings, email: str, password: str | None) -> str:
    """Make a NEW admin account. Returns one line saying what was done.

    It never changes an account that exists. Sign-up is open and no email is confirmed, so
    anybody can register the address the operator is about to type; an earlier version
    "promoted the existing account" and kept ITS password, which handed the admin role to
    whoever had registered first (docs/cloud/DEBUGGING-NOTES.md note 5).
    """
    db = CloudDb(settings.database_url)
    try:
        existing = db.user_by_email(email.strip().lower())
        if existing is not None and existing["role"] == "admin":
            # So a start-up script can run this on every start.
            return f"{existing['user_id']} is already an admin; nothing was changed"
        if existing is not None:
            raise SystemExit(
                "this email already has an account, made by whoever signed up with it; it was "
                "NOT changed. If it is yours: python -m prooflayer_cloud promote-admin EMAIL"
            )
        if password is None:
            raise SystemExit("a password is needed: set PROOFLAYER_CLOUD_ADMIN_PASSWORD")
        checked = SignUpIn(email=email, password=password)  # the same rules as sign-up
        made = db.create_user(
            checked.email, _hasher(settings).hash(password), "admin", datetime.now(UTC)
        )
        if made is None:
            raise SystemExit("somebody signed up with this email just now; nothing was changed")
        return f"created the admin account {made['user_id']}"
    finally:
        db.close()


def promote_admin(settings: CloudSettings, email: str) -> str:
    """Give the role `admin` to an account that exists. Its password is not touched."""
    db = CloudDb(settings.database_url)
    try:
        existing = db.user_by_email(email.strip().lower())
        if existing is None:
            raise SystemExit("no account has that email")
        db.admin_update_user(existing["user_id"], {"role": "admin"})
        return (
            f"{existing['user_id']} is now an admin. It keeps its own password: whoever "
            "knows that password is an admin from now on"
        )
    finally:
        db.close()


def configure_logging() -> None:
    """Send the service's log lines, the audit lines among them, to the error stream.

    uvicorn sets up its own loggers only. Without this, every line below WARNING that this
    package writes (each sign-in, each admin read) was dropped without a trace.
    """
    from prooflayer_cloud.telemetry import JsonLogFormatter

    # Three families of loggers get the same handler: this service, the engine it calls, and
    # uvicorn (start-up and error lines). Each line is one JSON object with the trace id.
    for name in ("prooflayer_cloud", "prooflayer", "uvicorn"):
        package = logging.getLogger(name)
        package.setLevel(logging.INFO)
        if not package.handlers:  # calling it twice must not print every line twice
            handler = logging.StreamHandler()
            handler.setFormatter(JsonLogFormatter())
            package.addHandler(handler)
            # Without this a line would be printed a second time by a handler on the root
            # logger, if some other code put one there.
            package.propagate = False


def server_config(app: Any, settings: CloudSettings) -> Any:
    """How `serve` runs the application. A function of its own so a test can check it."""
    import uvicorn

    return uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        # Do not announce which server software answers.
        server_header=False,
        # uvicorn's default is to believe `X-Forwarded-For` from any caller on this machine
        # and to put that value where the application reads the caller's address. Every
        # per-address rate limit could then be reset by typing a new header. Off: the
        # address is the real peer, UNLESS the settings name the one proxy this server sits
        # behind (PROOFLAYER_CLOUD_TRUSTED_PROXY): then the header is believed when the
        # connection comes from that address, and from no other.
        proxy_headers=bool(settings.trusted_proxy),
        forwarded_allow_ips=settings.trusted_proxy,
        # uvicorn's own log set-up is left out, so its lines go through OUR handler and come
        # out as JSON like the rest. Its access log is off: `TraceMiddleware` writes one
        # line per request itself, from inside the trace, so that line has the trace id.
        log_config=None,
        access_log=False,
    )


def run_worker(settings: CloudSettings, *, once: bool) -> str:
    """Run the worker until SIGTERM or Ctrl-C; with `once`, until no job is due."""
    import signal
    import threading

    from prooflayer_cloud import telemetry
    from prooflayer_cloud.usage import Prices, UsageExporter
    from prooflayer_cloud.worker import Worker

    configure_logging()
    db = CloudDb(settings.database_url)
    provider = telemetry.install(
        settings,
        "prooflayer-cloud-worker",
        usage=UsageExporter(db, Prices(settings.prices_file)),
    )
    worker = Worker(db, settings)
    try:
        if once:
            worker.sweep()
            ran = 0
            while worker.run_once() is not None:
                ran += 1
            return f"ran {ran} job(s); the queue now holds {db.queue_counts()}"
        stop = threading.Event()
        # SIGTERM is what `docker stop` and systemd send. The handler only sets a flag: the
        # job in hand is finished first and the loop ends after it, so a normal stop never
        # leaves a job half done. (A kill that cannot be caught is the sweeper's business.)
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        worker.run_forever(stop)
        return "the worker stopped"
    finally:
        worker.close()
        # BEFORE the database is closed: the spans still waiting in the background thread
        # are written to the usage table by this call.
        provider.shutdown()
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m prooflayer_cloud")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    commands.add_parser("serve")
    commands.add_parser("create-admin").add_argument("email")
    commands.add_parser("promote-admin").add_argument("email")
    commands.add_parser("worker").add_argument("--once", action="store_true")
    commands.add_parser("sweep")
    args = parser.parse_args(argv)
    settings = CloudSettings()

    if args.command == "migrate":
        print(f"the service's tables are at migration {upgrade(settings.database_url)}")
    elif args.command == "create-admin":
        password = os.environ.get("PROOFLAYER_CLOUD_ADMIN_PASSWORD")
        if password is None and sys.stdin.isatty():
            password = getpass.getpass("Password for the new admin: ")
        print(create_admin(settings, args.email, password))
    elif args.command == "promote-admin":
        print(promote_admin(settings, args.email))
    elif args.command == "worker":
        print(run_worker(settings, once=args.once))
    elif args.command == "sweep":
        db = CloudDb(settings.database_url)
        try:
            swept = db.sweep_stuck(datetime.now(UTC), settings.job_stuck_after_s)
        finally:
            db.close()
        print(f"swept {len(swept)} stuck job(s)")
    else:
        import uvicorn

        from prooflayer_cloud import telemetry
        from prooflayer_cloud.app import create_app
        from prooflayer_cloud.usage import Prices, UsageExporter

        configure_logging()
        app = create_app(settings)
        # The usage rows are written through the application's own database connections.
        provider = telemetry.install(
            settings,
            "prooflayer-cloud-api",
            usage=UsageExporter(app.state.db, Prices(settings.prices_file)),
        )
        # Flushed when the server stops, BEFORE the application closes its database (see the
        # application's `lifespan`); `shutdown` twice is harmless.
        app.state.before_db_close = provider.shutdown
        try:
            uvicorn.Server(server_config(app, settings)).run()
        finally:
            provider.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
