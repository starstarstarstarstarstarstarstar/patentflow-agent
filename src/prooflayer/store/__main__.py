"""`python -m prooflayer.store upgrade [URL]`: bring a PostgreSQL database to the newest layout.

The URL comes from the command line or from the environment variable
`PROOFLAYER_DATABASE_URL`. It is never printed: it holds a password.
"""

from __future__ import annotations

import os
import sys


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "upgrade" or len(argv) > 2:
        print("usage: python -m prooflayer.store upgrade [DATABASE_URL]", file=sys.stderr)
        return 2
    url = argv[1] if len(argv) == 2 else os.environ.get("PROOFLAYER_DATABASE_URL", "")
    if not url:
        print("no database URL: pass one or set PROOFLAYER_DATABASE_URL", file=sys.stderr)
        return 2
    from prooflayer.store.postgres import upgrade

    print(f"database is at layout {upgrade(url)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
