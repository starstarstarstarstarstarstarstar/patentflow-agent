"""Draw the gate version 2 sample, by the rule in docs/evalbench/GATE-V2.md (committed at 6570f50).

    .venv/bin/python benchmarks/gate_v2/draw.py          # write the files, print counts
    .venv/bin/python benchmarks/gate_v2/draw.py --check  # redraw, compare with the files

It prints counts only, never a statement: the sample is not read before the owner labels it.
It needs the local run store (`var/`), which holds the facts and passages of the round 3 runs
(`benchmarks/retrieval_round3/results/Q01..Q16.json`, made by `rerun_benchmark.py --index
var/bulk_index_r3.sqlite3`).

Strata (GATE-V2 section 4), by the two scored checkers:
    R  version 7 releases, version 8 releases
    X  version 7 releases, version 8 holds back (rule A)
    H  both hold back
A fact version 8 releases and version 7 holds back stops the draw: rule A only lowers verdicts.

The lock records the sha256 of the version 8 `rules.py` the strata were made with; the gate
scores that exact file and refuses any other.

Written files:
    datasets/patent-gate-v2/support_items.jsonl         the 150 items (what the page shows)
    datasets/patent-gate-v2/sampling/support_draw.json  the page's order
    datasets/patent-gate-v2/sampling/gate_strata.json   item -> stratum R/X/H (the page never opens it)
    datasets/patent-gate-v2/sampling/gate_lock.json     ids, file hash, pool sizes, rules hash
    benchmarks/gate_v2/test_pool.jsonl                  every pool fact with its stratum (for M_s)
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))

DATASET = ROOT / "datasets" / "patent-gate-v2"
GATE1_LOCK = ROOT / "datasets" / "patent-gate-v1" / "sampling" / "gate_lock.json"
RULES = ROOT / "src" / "prooflayer" / "verify" / "rules.py"
RESULTS = [f"benchmarks/retrieval_round3/results/Q{i:02d}.json" for i in range(1, 17)]
SHARES = {"R": 110, "X": 20, "H": 20}
SIZE = 150
RULE_COMMIT = "6570f50"


def gate1_draw():
    """benchmarks/verifier_v7/draw.py, loaded by path (this file is also called draw.py)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "gate1_draw", ROOT / "benchmarks" / "verifier_v7" / "draw.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def excluded_documents() -> set[str]:
    """Gate 1's test and tuning documents and every document GATE-V1 section 3 excluded."""
    lock = json.loads(GATE1_LOCK.read_text())
    return (
        set(lock["test_documents"])
        | set(lock["tuning_documents"])
        | gate1_draw().excluded_documents()
    )


def collect() -> tuple[list[dict], dict]:
    from checker_versions import around_rules, frozen, judge

    from evalbench.schema import SupportItem
    from patentflow.cli import _service
    from prooflayer.verify import rules

    if rules.VERIFIER_VERSION != 8:
        raise SystemExit(f"rules.py is version {rules.VERIFIER_VERSION}, not 8")
    v7, v8 = frozen(7), around_rules(rules)
    item_of = gate1_draw().item_of
    store = _service().store
    excluded = excluded_documents()
    pool, seen = [], set()
    counts = {"facts": 0, "excluded document": 0, "duplicate fact id": 0}
    for rel in RESULTS:
        run = store.get(json.loads((ROOT / rel).read_text())["run_id"])
        for f in run.facts:
            counts["facts"] += 1
            if f.publication_number in excluded:
                counts["excluded document"] += 1
                continue
            item = item_of(run, f, rel)
            if item["item_id"] in seen:  # same content id twice: keep the first, in question order
                counts["duplicate fact id"] += 1
                continue
            seen.add(item["item_id"])
            si = SupportItem.model_validate(item)
            r7 = judge(v7, si).status.value == "supported"
            r8 = judge(v8, si).status.value == "supported"
            if r8 and not r7:
                raise SystemExit(f"{item['item_id']}: version 8 releases what version 7 holds back")
            item["_stratum"] = "R" if r8 else ("X" if r7 else "H")
            pool.append(item)
    return pool, counts


def draw(pool: list[dict]) -> list[dict]:
    by = {
        s: sorted(
            (i for i in pool if i["_stratum"] == s),
            key=lambda i: sha("patentflow-gate-v2-draw" + i["item_id"]),
        )
        for s in SHARES
    }
    take_x, take_h = by["X"][: SHARES["X"]], by["H"][: SHARES["H"]]
    take_r = by["R"][: SIZE - len(take_x) - len(take_h)]
    sample = take_r + take_x + take_h
    return sorted(sample, key=lambda i: sha("patentflow-gate-v2-order" + i["item_id"]))


def clean(item: dict) -> dict:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows)


def outputs() -> dict[Path, str]:
    from evalbench.io import sha256_file

    pool, counts = collect()
    sample = draw(pool)
    items_text = jsonl([clean(i) for i in sample])
    sizes = {s: sum(1 for i in pool if i["_stratum"] == s) for s in SHARES}
    lock = {
        "gate_version": 2,
        "scored": "v8",
        "rule": "docs/evalbench/GATE-V2.md",
        "rule_commit": RULE_COMMIT,
        "items_sha256": sha(items_text),
        "item_ids": [i["item_id"] for i in sample],
        "test_pool": "benchmarks/gate_v2/test_pool.jsonl",
        "test_pool_sizes": sizes,
        "test_documents": sorted({i["doc_id"] for i in pool}),
        "results": RESULTS,
        "rules_sha256": sha256_file(RULES),
    }
    print(
        f"facts {counts['facts']}; excluded-document facts {counts['excluded document']}; "
        f"duplicate ids {counts['duplicate fact id']}"
    )
    print(
        f"pool documents {len(lock['test_documents'])}, pool facts {len(pool)} "
        f"(R {sizes['R']}, X {sizes['X']}, H {sizes['H']})"
    )
    print(
        "sample "
        + str(len(sample))
        + ": "
        + ", ".join(f"{s} {sum(i['_stratum'] == s for i in sample)}" for s in SHARES)
    )
    return {
        DATASET / "support_items.jsonl": items_text,
        DATASET / "sampling" / "support_draw.json": json.dumps(
            {"order": [i["item_id"] for i in sample], "batch_1": {"size": len(sample)}}, indent=1
        )
        + "\n",
        DATASET / "sampling" / "gate_strata.json": json.dumps(
            {i["item_id"]: i["_stratum"] for i in sample}, indent=1, sort_keys=True
        )
        + "\n",
        DATASET / "sampling" / "gate_lock.json": json.dumps(lock, indent=1) + "\n",
        HERE / "test_pool.jsonl": jsonl([{**clean(i), "stratum": i["_stratum"]} for i in pool]),
    }


def main() -> None:
    files = outputs()
    if "--check" in sys.argv:
        bad = [p for p, t in files.items() if (p.read_text() if p.is_file() else None) != t]
        print(
            "same as the files"
            if not bad
            else "DIFFERENT: " + ", ".join(str(p.relative_to(ROOT)) for p in bad)
        )
        sys.exit(1 if bad else 0)
    if (DATASET / "labels" / "support.jsonl").is_file():
        raise SystemExit("labels exist: the sample must not be redrawn (GATE-V2.md section 7)")
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print(f"written {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
