"""Logging configuration (plain text, level from PATENTFLOW_LOG_LEVEL)."""

from __future__ import annotations

import logging
import os


def setup_logging(level: str | None = None) -> None:
    level = (level or os.environ.get("PATENTFLOW_LOG_LEVEL") or "INFO").upper()
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=level,
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    else:
        root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)
