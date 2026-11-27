"""Score the citation checker on `datasets/real-faults-v0/`: catch rate on faults, pass rate on correct.

Run it from the repository root (no model, no network, under a second):

    .venv/bin/python benchmarks/real_faults/score.py          # print the tables, write results.json
    .venv/bin/python benchmarks/real_faults/score.py --check  # print, and fail if results.json differs

"Caught" means the checker's verdict is anything but `supported`: only `supported` lets a
statement into a report. "Passed" means the verdict is `supported`.

Two checkers: version 5 (the frozen copy, `benchmarks/evalbench/frozen/rules_v5.py`) and the rules
on disk (`src/prooflayer/verify/rules.py`). This script only measures. It changes no rule, and the
rules were not changed after this set was built (step 04 of round 2: no tuning on this set).

The three sources are never added together: each one knows the truth in a different way
(`expert`, `counted by script`, `AI reading`), so each gets its own table.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from evalbench.metrics import wilson_interval  # noqa: E402
from evalbench.schema import Origin, SupportItem  # noqa: E402

DATA = ROOT / "datasets" / "real-faults-v0"
RESULTS = Path(__file__).resolve().parent / "results.json"
MEASURED_AGAINST = {
    "expert": "expert (labels on system outputs; limits in docs/evalbench/LABEL-LOG.md)",
    "script": "counted by script (proven absence of the quote in the cited passage)",
    "ai_reading": "AI reading (Claude read a seeded sample; not accuracy, not a headline)",
}


def load(name: str) -> list[dict]:
    path = DATA / f"{name}.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def as_item(r: dict) -> SupportItem:
    """The row as the support item the benchmark would judge: same fields, same passage."""
    return SupportItem(
        item_id=r["item_id"],
        doc_id=r["doc_id"],
        passage_id=r["passage_id"],
        family_id=r["doc_id"],
        statement=r["statement"],
        quote=r["quote"],
        passage_text=r["passage_text"],
        origin=Origin(kind="system_output", source=r["origin"], produced_by=r["produced_by"]),
    )


def cell(hits: int, n: int) -> dict:
    lo_hi = wilson_interval(hits, n) if n else None
    return {"hits": hits, "n": n, "wilson_95": [round(x, 3) for x in lo_hi] if lo_hi else None}


def text(c: dict) -> str:
    if not c["n"]:
        return "0 of 0"
    lo, hi = c["wilson_95"]
    return f"{c['hits']} of {c['n']} ({lo:.2f} to {hi:.2f})"


def score(rows: list[dict], names: list[str], verdict_of) -> dict:
    """Per checker: caught faults by kind and overall, passed correct ones."""
    out: dict = {}
    for name in names:
        by_kind: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        caught = [0, 0]
        passed = [0, 0]
        for r in rows:
            v = verdict_of(r)[name]
            if r["truth"] == "fault":
                by_kind[r["fault_kind"]][0] += v != "supported"
                by_kind[r["fault_kind"]][1] += 1
                caught[0] += v != "supported"
                caught[1] += 1
            else:
                passed[0] += v == "supported"
                passed[1] += 1
        out[name] = {
            "faults_caught": cell(*caught),
            "by_fault_kind": {k: cell(*v) for k, v in sorted(by_kind.items())},
            "correct_passed": cell(*passed),
        }
    return out


def weighted(rows: list[dict], names: list[str], verdict_of, sizes: dict[str, int]) -> dict:
    """AI-reading sample: scale each stratum to its size in the frame. An estimate, said so."""
    out = {}
    for name in names:
        caught = missed = passed = blocked = 0.0
        for stratum, size in sizes.items():
            in_s = [r for r in rows if r["stratum"] == stratum]
            w = size / len(in_s)
            for r in in_s:
                ok = verdict_of(r)[name] == "supported"
                if r["truth"] == "fault":
                    caught += w * (not ok)
                    missed += w * ok
                else:
                    passed += w * ok
                    blocked += w * (not ok)
        out[name] = {
            "estimated_faults_in_frame": round(caught + missed, 1),
            "estimated_catch_rate": round(caught / (caught + missed), 3)
            if caught + missed
            else None,
            "estimated_pass_rate_on_correct": round(passed / (passed + blocked), 3),
        }
    return out


def build() -> dict:
    from build import checkers, verdicts

    v5, disk = checkers()
    names = ["v5", f"v{disk.VERIFIER_VERSION}"]
    cache: dict[str, dict] = {}

    def verdict_of(r: dict) -> dict:
        if r["item_id"] not in cache:
            cache[r["item_id"]] = verdicts(as_item(r), v5, disk)
        return cache[r["item_id"]]

    expert = load("expert")
    script = load("script")
    reading = load("ai_reading")
    frame = json.loads((DATA / "sampling" / "ai_reading_frame.json").read_text(encoding="utf-8"))
    sizes: dict[str, int] = defaultdict(int)
    for s in frame["strata"].values():
        sizes[s] += 1

    result = {
        "checkers": names,
        "measured_against": MEASURED_AGAINST,
        "expert": {
            "all": score(expert, names, verdict_of),
            "not_ai_led": score([r for r in expert if not r["ai_led"]], names, verdict_of),
            "ai_led_count": sum(r["ai_led"] for r in expert),
        },
        "script": score(script, names, verdict_of),
        # Quotes that ARE in the passage once punctuation is taken out too: a bracket or a full
        # stop differs, not a word. Their own table, so the word-level figure is not padded.
        "script_words_differ": score(
            [r for r in script if not r["punctuation_only"]], names, verdict_of
        ),
        "script_punctuation_only": score(
            [r for r in script if r["punctuation_only"]], names, verdict_of
        ),
        "ai_reading": {
            "raw": score(reading, names, verdict_of),
            "by_stratum": {
                s: score([r for r in reading if r["stratum"] == s], names, verdict_of)
                for s in sorted(sizes)
            },
            "stratum_sizes_in_frame": dict(sorted(sizes.items())),
            "weighted_estimate": weighted(reading, names, verdict_of, dict(sizes)),
        },
        "verdict_changes_v5_to_disk": sorted(
            r["item_id"]
            for r in expert + script + reading
            if verdict_of(r)[names[0]] != verdict_of(r)[names[1]]
        ),
    }
    return result


def show(result: dict) -> None:
    a, b = result["checkers"]

    def table(title: str, block: dict) -> None:
        print(f"\n{title}")
        print(f"  {'':34s} {a:>24s} {b:>24s}")
        print(
            f"  {'faults caught':34s} {text(block[a]['faults_caught']):>24s} {text(block[b]['faults_caught']):>24s}"
        )
        for k in block[a]["by_fault_kind"]:
            print(
                f"    {k:32s} {text(block[a]['by_fault_kind'][k]):>24s} {text(block[b]['by_fault_kind'][k]):>24s}"
            )
        print(
            f"  {'correct passed':34s} {text(block[a]['correct_passed']):>24s} {text(block[b]['correct_passed']):>24s}"
        )

    e = result["expert"]
    table(f"EXPERT, all {e['ai_led_count']} AI-led labels included", e["all"])
    table("EXPERT, AI-led labels left out", e["not_ai_led"])
    table("COUNTED BY SCRIPT, all", result["script"])
    table("COUNTED BY SCRIPT, words differ", result["script_words_differ"])
    table("COUNTED BY SCRIPT, punctuation only", result["script_punctuation_only"])
    r = result["ai_reading"]
    table("AI READING (Claude), raw sample", r["raw"])
    for s, block in r["by_stratum"].items():
        table(f"AI READING, stratum {s} (frame size {r['stratum_sizes_in_frame'][s]})", block)
    print("\nAI READING, weighted to the frame (an estimate):")
    for name, w in r["weighted_estimate"].items():
        print(f"  {name}: {w}")
    print(
        f"\nverdict changes v5 -> disk on these items: {len(result['verdict_changes_v5_to_disk'])}"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="fail if results.json would change")
    args = ap.parse_args(argv)
    result = build()
    show(result)
    body = json.dumps(result, indent=1, sort_keys=True) + "\n"
    if args.check:
        if not RESULTS.is_file() or RESULTS.read_text(encoding="utf-8") != body:
            print("results.json differs from what the data gives now")
            return 1
        return 0
    RESULTS.write_text(body, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
