"""PatentFlow with the support checker as it was in version 3: a second run to compare with.

`evalbench compare` needs two runs. The cheapest honest pair this project has is the same
system with the old checker and with the current one: no model, no label, a few seconds.

    PYTHONPATH=benchmarks/evalbench .venv/bin/evalbench run \
        --adapter checker_v3_adapter:PatentFlowCheckerV3 --out var/evalbench/checker-v3.json

Everything except the support verdict is the current PatentFlow adapter: the retrievers, the
index, the corpus. The verdict comes from `frozen/verification_v3.py`, the exact copy of the
old checker that `checker_versions.frozen` loads after checking its sha256.

This adapter is for comparisons only. The benchmark itself is run with the built-in
`patentflow` adapter and the current checker.
"""

from __future__ import annotations

import sys
from pathlib import Path

from evalbench.adapters.base import SupportVerdict
from evalbench.adapters.patentflow import PatentFlowAdapter
from evalbench.schema import SupportItem, SupportLabel

# This folder is not a package, so its neighbour is found by putting the folder on the path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from checker_versions import frozen, judge  # noqa: E402  (after the sys.path line)

VERSION = 3


class PatentFlowCheckerV3(PatentFlowAdapter):
    def __init__(self) -> None:
        super().__init__()
        self._checker = frozen(VERSION)

    def describe(self) -> dict[str, str | int | float | bool | None]:
        return {
            **super().describe(),
            # Said in the result file itself, so nobody can read this run as the current system.
            "support_judge": (
                f"frozen copy of the checker, version {VERSION} "
                "(benchmarks/evalbench/frozen/verification_v3.py; rules, no model)"
            ),
            "verifier_version": self._checker.VERIFIER_VERSION,
        }

    def judge_support(self, item: SupportItem) -> SupportVerdict:
        # `judge` builds the fact and the one-passage document exactly as the current adapter
        # does (a test holds the two against each other), then asks the OLD checker.
        verification = judge(self._checker, item)
        failed = [c.name for c in verification.checks if not c.passed]
        return SupportVerdict(
            item_id=item.item_id,
            label=SupportLabel(verification.status.value),
            detail=("failed: " + ", ".join(failed)) if failed else "all checks passed",
        )
