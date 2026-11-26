"""Print the constructed-controls table of one or more `evalbench run` results, as Markdown.

    .venv/bin/python benchmarks/papers/papers_table.py var/evalbench/papers/papers-*.json

One column per result file. Every number is read from the result files; nothing is typed in.
Each figure is BY CONSTRUCTION: a script planted the fault, nobody judged the item.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evalbench.planted import FAULT_KINDS


def controls(path: Path) -> tuple[str, dict, dict]:
    result = json.loads(path.read_text(encoding="utf-8"))
    block = result["citation_verification"]["expert"]["beside_the_score"]
    if block["status"] != "recorded":
        raise SystemExit(f"{path}: no constructed controls in this result ({block['reason']})")
    # The column is named after the file: two runs of one adapter with different settings
    # (PatentFlow on its old path and on the engine) would otherwise carry the same name.
    return path.name.removesuffix(".json"), block["constructed_controls"], result


def main(argv: list[str]) -> int:
    if not argv:
        raise SystemExit(__doc__)
    columns = [controls(Path(a)) for a in argv]
    first = columns[0][2]
    print(
        f"Dataset `{first['dataset']['name']}` {first['dataset']['version']}, "
        f"{first['items']['support'].get('total', '')}"
        " support items. Measured against: by construction (planted faults), no human label.\n"
    )
    print("| | " + " | ".join(name for name, _, _ in columns) + " |")
    print("|---|" + "---|" * len(columns))

    def row(label: str, cell) -> None:
        print(f"| {label} | " + " | ".join(cell(c) for _, c, _ in columns) + " |")

    row("clean items passed", lambda c: f"{c['clean_passed']} of {c['clean_total']}")
    row("planted faults rejected", lambda c: f"{c['planted_rejected']} of {c['planted_total']}")
    for kind in FAULT_KINDS:
        row(
            f"&nbsp;&nbsp;{kind}",
            lambda c, kind=kind: (
                f"{c['by_fault_kind'][kind]['rejected']} of {c['by_fault_kind'][kind]['total']}"
            ),
        )
    print()
    # The verdicts the system gave, kind by kind, for the first file only (a detail table).
    name, block, _ = columns[0]
    print(f"Verdicts on the planted faults, {name}:\n")
    print(
        "| fault kind | supported (the fault got through) | partial | unsupported | invalid_citation |"
    )
    print("|---|---|---|---|---|")
    for kind in FAULT_KINDS:
        v = block["by_fault_kind"][kind]["verdicts"]
        print(
            f"| {kind} | {v.get('supported', 0)} | {v.get('partial', 0)} | "
            f"{v.get('unsupported', 0)} | {v.get('invalid_citation', 0)} |"
        )
    same = all(
        c["planted_passed"] == columns[0][1]["planted_passed"]
        and c["clean_failed"] == columns[0][1]["clean_failed"]
        for _, c, _ in columns
    )
    print(
        f"\nThe same items passed and failed in all {len(columns)} files: {'yes' if same else 'NO'}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
