"""Blind audit of sampled facts.

    python benchmarks/audit_tools.py samples   # write benchmarks/audit/samples.json
    python benchmarks/audit_tools.py merge     # grades_raw.json + verifier labels -> grades.json

`samples.json` holds every audit sample of the landscape benchmark and the prosecution test
WITHOUT the verifier's label, shuffled, so the grader cannot tell which facts the pipeline
accepted. The grader (a person or a second model that did not produce the facts) follows
benchmarks/audit/INSTRUCTIONS.md and writes grades_raw.json: [{fact_id, grade, reason}].
`merge` adds the verifier label back so the summaries can report accuracy per label.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
AUDIT = BENCH / "audit"
SOURCES = [("landscape", BENCH / "results"), ("prosecution", BENCH / "prosecution" / "results")]
GRADES = {"correct", "partly", "wrong", "unknown"}


def load() -> list[dict]:
    out = []
    for kind, folder in SOURCES:
        for p in sorted(folder.glob("*.json")):
            r = json.loads(p.read_text())
            for s in r.get("audit_sample", []):
                out.append({**s, "kind": kind, "source": p.stem,
                            "question": r.get("question") or r.get("objective") or ""})
    return out


def samples() -> None:
    items = load()
    random.Random("patentflow-audit").shuffle(items)
    blind = [
        {"fact_id": s["fact_id"], "kind": s["kind"], "question": s["question"],
         "document": s["publication_number"], "statement": s["statement"], "quote": s["quote"],
         "passage_text": s["passage_text"], "passage_truncated": len(s["passage_text"]) >= 2500}
        for s in items
    ]
    AUDIT.mkdir(exist_ok=True)
    (AUDIT / "samples.json").write_text(json.dumps(blind, indent=1, ensure_ascii=False))
    print(f"{len(blind)} samples -> {AUDIT / 'samples.json'}")


def merge() -> None:
    labels = {s["fact_id"]: s for s in load()}
    raw = json.loads((AUDIT / "grades_raw.json").read_text())
    out, seen = [], set()
    for g in raw:
        fid = g["fact_id"]
        if fid not in labels or fid in seen or g.get("grade") not in GRADES:
            raise SystemExit(f"bad grade row: {g}")
        seen.add(fid)
        s = labels[fid]
        out.append({"fact_id": fid, "kind": s["kind"], "source": s["source"],
                    "verifier": s["verifier"], "verifier_v1": s.get("verifier_v1", s["verifier"]),
                    "grade": g["grade"], "reason": g.get("reason", "")})
    missing = sorted(set(labels) - seen)
    if missing:
        raise SystemExit(f"{len(missing)} samples have no grade: {missing[:5]}")
    (AUDIT / "grades.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(f"{len(out)} grades -> {AUDIT / 'grades.json'}")


if __name__ == "__main__":
    {"samples": samples, "merge": merge}[sys.argv[1] if len(sys.argv) > 1 else "samples"]()
