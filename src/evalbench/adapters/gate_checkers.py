"""The fact checkers gates 1 and 2 score (`evalbench.gate`).

Gate 1: versions 5, 6 and 7 from their frozen copies (`benchmarks/evalbench/frozen/`; the version 7
copy is byte-identical to the file gate 1 locked). Gate 2: frozen version 7 and the live
`prooflayer.verify.rules` (version 8), whose hash the gate has already compared with the lock. Each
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
    from checker_versions import frozen, judge  # noqa: PLC0415

    def released_by(checker):
        return lambda item: judge(checker, item).status.value == "supported"

    return {
        "v5": released_by(frozen(5)),
        "v6": released_by(frozen(6)),
        "v7": released_by(frozen(7)),
    }


def checkers_v2() -> dict[str, Callable[[SupportItem], bool]]:
    """Gate 2: version 7 from its frozen copy, version 8 = the live rules file (hash checked)."""
    sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))
    from checker_versions import around_rules, frozen, judge  # noqa: PLC0415

    from prooflayer.verify import rules  # noqa: PLC0415

    def released_by(checker):
        return lambda item: judge(checker, item).status.value == "supported"

    return {"v7": released_by(frozen(7)), "v8": released_by(around_rules(rules))}
