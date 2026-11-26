"""Read the JSON lines the service and the worker printed, and show them for a person.

    python benchmarks/cloud/trace_text.py traces LOG [LOG...]     the spans, as indented trees
    python benchmarks/cloud/trace_text.py logs TRACE_ID LOG [LOG...]   one request's log lines
    python benchmarks/cloud/trace_text.py check LOG [LOG...]      count lines; fail on a bad one

`serve` and `worker` print two kinds of line on the error stream, both JSON: a log line
(`level`, `logger`, `message`, `trace_id`) and a finished span (`"kind": "span"`). This script
only reads and prints. The tree is drawn by the service's own `trace_as_text`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from prooflayer_cloud.telemetry import trace_as_text


def lines_of(paths: list[str]) -> tuple[list[dict], list[str]]:
    """(the JSON objects, the lines that are not JSON)."""
    good, bad = [], []
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                good.append(json.loads(line))
            except json.JSONDecodeError:
                bad.append(line)
    return good, bad


def main(argv: list[str]) -> int:
    what, paths = argv[0], argv[1:]
    wanted = paths.pop(0) if what == "logs" else ""
    found, bad = lines_of(paths)
    spans = [one for one in found if one.get("kind") == "span"]
    logs = [one for one in found if one.get("kind") != "span"]
    if what == "traces":
        print(trace_as_text(spans))
    elif what == "logs":
        # Every log line that carries the given trace id: one request's lines, together.
        for one in logs:
            if one["trace_id"] == wanted:
                print(json.dumps(one, ensure_ascii=False))
    elif what == "check":
        traced = len([one for one in logs if one["trace_id"]])
        keys = all("trace_id" in one and "span_id" in one for one in logs)
        print(
            f"lines: {len(found) + len(bad)}; JSON: {len(found)} "
            f"({len(logs)} log lines, {len(spans)} spans); not JSON: {len(bad)}"
        )
        print(
            f"log lines with a trace id: {traced} of {len(logs)}; every log line has the key: {keys}"
        )
        print(f"traces: {len({s['trace_id'] for s in spans})}")
        for line in bad[:5]:
            print(f"  NOT JSON: {line[:160]}")
        return 1 if bad or not keys else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
