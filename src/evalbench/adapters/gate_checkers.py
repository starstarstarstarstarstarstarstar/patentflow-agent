"""The three fact checkers gate version 1 scores (`evalbench.gate`).

Versions 5 and 6 come from their frozen copies (`benchmarks/evalbench/frozen/`); version 7 is the
live `prooflayer.verify.rules`, whose hash the gate has already compared with the lock. Each
checker is returned as one question: does it release (call `supported`) this item?
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from evalbench.schema import SupportItem

ROOT = Path(__file__).resolve().parents[3]


def checkers() -> dict[str, Callable[[SupportItem], bool]]:
    sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))
    from checker_versions import around_rules, frozen, judge  # noqa: PLC0415

    from prooflayer.verify import rules  # noqa: PLC0415

    def released_by(checker):
        return lambda item: judge(checker, item).status.value == "supported"

    return {
        "v5": released_by(frozen(5)),
        "v6": released_by(frozen(6)),
        "v7": released_by(around_rules(rules)),
    }
