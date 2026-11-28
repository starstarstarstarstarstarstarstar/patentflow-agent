"""Write the sha256 of the version 7 rules file into the gate lock (GATE-V1.md section 4).

    .venv/bin/python benchmarks/verifier_v7/lock_v7.py

Run once, before the owner's first label, then commit the lock file. Refuses when a label exists,
when the rules file differs from the last commit, when it is not version 7, or when a hash is
already written (the lock is never rewritten).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "src" / "prooflayer" / "verify" / "rules.py"
LOCK = ROOT / "datasets" / "patent-gate-v1" / "sampling" / "gate_lock.json"
LABELS = ROOT / "datasets" / "patent-gate-v1" / "labels" / "support.jsonl"


def main() -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from prooflayer.verify.rules import VERIFIER_VERSION

    lock = json.loads(LOCK.read_text())
    if lock.get("rules_v7_sha256"):
        print(f"already locked: {lock['rules_v7_sha256']}")
        return 1
    if LABELS.is_file() and LABELS.read_text().strip():
        print("labels exist: too late to lock (GATE-V1.md section 4)")
        return 1
    if VERIFIER_VERSION != 7:
        print(f"rules file is version {VERIFIER_VERSION}, not 7")
        return 1
    dirty = subprocess.run(
        ["git", "diff", "--quiet", "HEAD", "--", str(RULES)], cwd=ROOT
    ).returncode
    if dirty:
        print("rules.py differs from the last commit: commit it first")
        return 1
    commit = subprocess.check_output(
        ["git", "log", "-1", "--format=%h", "--", str(RULES)], cwd=ROOT, text=True
    )
    lock["rules_v7_sha256"] = hashlib.sha256(RULES.read_bytes()).hexdigest()
    lock["rules_v7_commit"] = commit.strip()
    LOCK.write_text(json.dumps(lock, indent=1) + "\n")
    print(f"locked rules.py {lock['rules_v7_sha256']} (last changed in {lock['rules_v7_commit']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
