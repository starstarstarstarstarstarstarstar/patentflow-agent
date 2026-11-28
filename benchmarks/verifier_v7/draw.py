"""Draw the gate version 1 test sample and the tuning pool, by the rule in docs/evalbench/GATE-V1.md.

    .venv/bin/python benchmarks/verifier_v7/draw.py          # write the files, print counts
    .venv/bin/python benchmarks/verifier_v7/draw.py --check  # redraw, compare with the files

It prints counts only, never a statement: the test sample is not read before the owner labels it.
It needs the local run store (`var/`), which holds the facts and passages of every saved run.

Written files:
    datasets/patent-gate-v1/support_items.jsonl         the 150 test items (what the page shows)
    datasets/patent-gate-v1/sampling/support_draw.json  the page's order
    datasets/patent-gate-v1/sampling/gate_strata.json   item -> stratum A/B (the page never opens it)
    datasets/patent-gate-v1/sampling/gate_lock.json     ids, file hash, pool sizes (the gate checks it)
    benchmarks/verifier_v7/tuning_items.jsonl           every fact of the tuning documents
    benchmarks/verifier_v7/test_pool.jsonl              every fact of the test documents (for M_s)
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

DATASET = ROOT / "datasets" / "patent-gate-v1"
RESULTS = [f"benchmarks/retrieval_round2/results_rerun2/Q{i:02d}.json" for i in range(1, 17)]
SIZE_A, SIZE_B, SIZE = 100, 50, 150


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def excluded_documents() -> set[str]:
    out: set[str] = set()
    for name in ("tuning_set.json", "fresh_sample_ids.json"):
        out |= {
            t["document"] for t in json.loads((ROOT / "benchmarks/verifier_v6" / name).read_text())
        }
    files = [ROOT / "datasets/patent-chem-v1/support_items.jsonl"]
    files += sorted((ROOT / "datasets/real-faults-v0").glob("*.jsonl"))
    for f in files:
        for line in f.read_text().splitlines():
            if line.strip():
                out.add(json.loads(line)["doc_id"])
    return out


def side(document: str) -> str:
    return "test" if sha("patentflow-gate-v1-split" + document)[0] in "01234567" else "tuning"


def item_of(run, fact, source: str) -> dict:
    """A SupportItem (as a dict) for one fact of a stored run."""
    doc = next(d for d in run.documents if d.publication_number == fact.publication_number)
    passage = next((p for p in doc.passages if p.passage_id == fact.passage_id), None)
    return {
        "schema_version": 1,
        "item_id": "sys-" + fact.fact_id.removeprefix("F_"),
        "doc_id": fact.publication_number,
        "passage_id": fact.passage_id,
        "family_id": fact.publication_number,
        "statement": fact.statement,
        "quote": fact.quote,
        "passage_text": passage.text if passage else None,
        "origin": {
            "kind": "system_output",
            "source": f"{run.run_id}#{fact.fact_id}",
            "produced_by": "qwen/qwen3.5-9b",
            "note": source,
        },
    }


def collect() -> tuple[list[dict], list[dict], dict]:
    from checker_versions import frozen, judge

    from evalbench.schema import SupportItem
    from patentflow.cli import _service

    v6 = frozen(6)
    store = _service().store
    excluded = excluded_documents()
    test, tuning, seen = [], [], set()
    counts = {"facts": 0, "excluded document": 0, "duplicate fact id": 0}
    for rel in RESULTS:
        run = store.get(json.loads((ROOT / rel).read_text())["run_id"])
        for f in run.facts:
            counts["facts"] += 1
            if f.publication_number in excluded:
                counts["excluded document"] += 1
                continue
            item = item_of(run, f, rel)
            if item["item_id"] in seen:  # same content id in two runs: keep the first
                counts["duplicate fact id"] += 1
                continue
            seen.add(item["item_id"])
            if side(f.publication_number) == "test":
                v = judge(v6, SupportItem.model_validate(item)).status.value
                item["_stratum"] = "A" if v == "supported" else "B"
                test.append(item)
            else:
                tuning.append(item)
    return test, tuning, counts


def draw(test: list[dict]) -> list[dict]:
    a = sorted(
        (i for i in test if i["_stratum"] == "A"),
        key=lambda i: sha("patentflow-gate-v1-draw" + i["item_id"]),
    )
    b = sorted(
        (i for i in test if i["_stratum"] == "B"),
        key=lambda i: sha("patentflow-gate-v1-draw" + i["item_id"]),
    )
    take_b = b[:SIZE_B]
    take_a = a[: SIZE - len(take_b)]
    sample = take_a + take_b
    return sorted(sample, key=lambda i: sha("patentflow-gate-v1-order" + i["item_id"]))


def clean(item: dict) -> dict:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows)


def outputs() -> dict[Path, str]:
    test, tuning, counts = collect()
    sample = draw(test)
    items_text = jsonl([clean(i) for i in sample])
    pool_sizes = {s: sum(1 for i in test if i["_stratum"] == s) for s in ("A", "B")}
    lock = {
        "rule": "docs/evalbench/GATE-V1.md",
        "rule_commit": "0c6ba42",
        "items_sha256": sha(items_text),
        "item_ids": [i["item_id"] for i in sample],
        "test_pool_sizes_v6": pool_sizes,
        "test_documents": sorted({i["doc_id"] for i in test}),
        "tuning_documents": sorted({i["doc_id"] for i in tuning}),
        "rules_v7_sha256": None,  # written by `benchmarks/verifier_v7/lock_v7.py` before the first label
    }
    print(
        f"facts {counts['facts']}; excluded-document facts {counts['excluded document']}; "
        f"duplicate ids {counts['duplicate fact id']}"
    )
    print(
        f"test documents {len(lock['test_documents'])}, test facts {len(test)} "
        f"(A {pool_sizes['A']}, B {pool_sizes['B']}); tuning documents {len(lock['tuning_documents'])}, "
        f"tuning facts {len(tuning)}"
    )
    print(
        f"sample {len(sample)}: A {sum(i['_stratum'] == 'A' for i in sample)}, "
        f"B {sum(i['_stratum'] == 'B' for i in sample)}"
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
        HERE / "tuning_items.jsonl": jsonl([clean(i) for i in tuning]),
        HERE / "test_pool.jsonl": jsonl([{**clean(i), "stratum": i["_stratum"]} for i in test]),
    }


def main() -> None:
    files = outputs()
    if "--check" in sys.argv:
        lock_path = DATASET / "sampling" / "gate_lock.json"
        bad = []
        for path, text in files.items():
            old = path.read_text() if path.is_file() else None
            if path == lock_path and old is not None:
                # The v7 hash and its commit are added after the draw; compare everything else.
                a, b = json.loads(old), json.loads(text)
                for k in ("rules_v7_sha256", "rules_v7_commit"):
                    a.pop(k, None), b.pop(k, None)
                if a != b:
                    bad.append(path)
            elif old != text:
                bad.append(path)
        print(
            "same as the files"
            if not bad
            else "DIFFERENT: " + ", ".join(str(p.relative_to(ROOT)) for p in bad)
        )
        sys.exit(1 if bad else 0)
    if (DATASET / "labels" / "support.jsonl").is_file():
        raise SystemExit("labels exist: the sample must not be redrawn (GATE-V1.md section 7)")
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print(f"written {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
