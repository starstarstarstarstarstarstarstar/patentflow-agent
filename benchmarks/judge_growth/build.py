"""Build judge growth set 1 by the rule in RULE.md (beside this file). No model is called.

    .venv/bin/python benchmarks/judge_growth/build.py          # write items.jsonl, construction.jsonl,
                                                              # real_faults_used.json
    .venv/bin/python benchmarks/judge_growth/build.py --check  # build again in memory and compare

WHY a new set and not more of the old ones: the 72 expert labels are all used (35 shaped the
judge, 37 scored it once). These items carry their truth with them: for group A the statement was
MADE from the quote by a known change, so nobody has to judge it.

The private support exclusion file is read if it exists (so a document left out of the support
draw for privacy is left out here too); its content is never printed or written.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.planted import find_entities, plant, sentences, stable_rank
from evalbench.schema import Origin, SupportItem

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PATENT = ROOT / "datasets" / "patent-chem-v1"
REAL = ROOT / "datasets" / "real-faults-v0"
EXCLUDED = Path.home() / ".config" / "patentflow" / "evalbench_support_excluded.json"

NAME = "judge-growth-1"
PER_KIND = 20
SECTIONS = ("description", "abstract")
# Rarest kind first: a unit after a number is rare in patent prose, a sentence that can take an
# added clause is everywhere. Going the other way, the common kinds could use up the sentences
# the rare ones need.
KIND_ORDER = ("unit", "entity", "number", "negation", "added_condition")
# The guide's worked calls (GUIDE.md, "One hard case per reason"), A to E.
TRUTH = {
    None: "supported",
    "number": "partial",
    "unit": "partial",
    "added_condition": "partial",
    "entity": "unsupported",
    "negation": "unsupported",
}
REASON = {
    "number": "wrong_number",
    "unit": "wrong_number",
    "added_condition": "over_generalised",
    "entity": "wrong_entity",
    "negation": "negation",
}


def _seen() -> tuple[set[str], set[str], set[str]]:
    """Documents and item ids the judge has already met, and the development documents."""
    support = read_jsonl(PATENT / "support_items.jsonl", SupportItem)
    split = json.loads((PATENT / "sampling" / "judge_split_2.json").read_text(encoding="utf-8"))
    dev1 = json.loads((PATENT / "sampling" / "dev_docs_1.json").read_text(encoding="utf-8"))
    development = set(split["dev_doc_ids"]) | set(dev1["doc_ids"])
    docs = {i.doc_id for i in support} | development | set(split["held_out_doc_ids"])
    return docs, {i.item_id for i in support}, development


def build_constructed() -> tuple[list[SupportItem], list[dict]]:
    seen_docs, _, _ = _seen()
    excluded = (
        set(json.loads(EXCLUDED.read_text(encoding="utf-8"))) if EXCLUDED.is_file() else set()
    )
    with gzip.open(PATENT / "corpus.jsonl.gz", "rt", encoding="utf-8") as fh:
        documents = [json.loads(line) for line in fh]
    overlap = {d["doc_id"] for d in documents} & seen_docs
    if overlap:
        raise SystemExit(f"{len(overlap)} corpus documents hold judged items; the rule assumes 0")

    candidates: list[dict] = []
    entities_of: dict[str, list[str]] = {}
    for doc in documents:
        if doc["doc_id"] in excluded:
            continue
        passages = [p for p in doc["passages"] if p["section"] in SECTIONS]
        entities_of[doc["doc_id"]] = find_entities(" ".join(p["text"] for p in passages))
        for p in passages:
            for start, end in sentences(p["text"]):
                candidates.append(
                    {"doc": doc["doc_id"], "passage": p, "text": p["text"][start:end]}
                )

    used: set[tuple[str, str]] = set()  # (passage id, sentence): one sentence is used once
    records: list[dict] = []
    conditions_used = 0
    for kind in KIND_ORDER:
        ranked = sorted(
            candidates,
            key=lambda c, kind=kind: stable_rank(
                f"{NAME}|{kind}", f"{c['doc']}|{c['passage']['passage_id']}|{c['text']}"
            ),
        )
        docs_taken: set[str] = set()
        taken = 0
        for c in ranked:
            if taken == PER_KIND:
                break
            key = (c["passage"]["passage_id"], c["text"])
            if key in used or c["doc"] in docs_taken:
                continue
            made = plant(kind, c["text"], entities=entities_of[c["doc"]], pick=conditions_used)
            if made is None:
                continue
            if kind == "added_condition":
                conditions_used += 1  # clauses with and without a number take turns
            used.add(key)
            docs_taken.add(c["doc"])
            taken += 1
            common = {
                "doc_id": c["doc"],
                "passage_id": c["passage"]["passage_id"],
                "passage_text": c["passage"]["text"],
                "quote": c["text"],
                "pair": f"{c['doc']}|{kind}|{taken}",
                "pair_kind": kind,
            }
            records.append({**common, "role": "clean", "statement": c["text"]})
            records.append(
                {
                    **common,
                    "role": "fault",
                    "statement": made.statement,
                    "changed_from": made.changed_from,
                    "changed_to": made.changed_to,
                }
            )
        if taken < PER_KIND:
            raise SystemExit(
                f"only {taken} sentences take a {kind} fault; the rule needs {PER_KIND}"
            )

    # A seeded shuffle, then plain numbers: the id gives nothing away.
    records.sort(key=lambda r: stable_rank(f"{NAME}|order", f"{r['pair']}|{r['role']}"))
    for number, r in enumerate(records, start=1):
        r["item_id"] = f"jg1-{number:04d}"
    by_pair: dict[str, dict[str, str]] = {}
    for r in records:
        by_pair.setdefault(r["pair"], {})[r["role"]] = r["item_id"]

    origin = Origin(
        kind="constructed",
        source="benchmarks/judge_growth/build.py",
        produced_by="a deterministic script (evalbench.planted); no model, no person",
    )
    items = [
        SupportItem(
            item_id=r["item_id"],
            doc_id=r["doc_id"],
            passage_id=r["passage_id"],
            family_id=r["doc_id"],
            statement=r["statement"],
            quote=r["quote"],
            passage_text=r["passage_text"],
            origin=origin,
        )
        for r in records
    ]
    construction = []
    for r in records:
        fault_kind = r["pair_kind"] if r["role"] == "fault" else None
        construction.append(
            {
                "item_id": r["item_id"],
                "role": r["role"],
                "fault_kind": fault_kind,
                "pair_kind": r["pair_kind"],
                "pair_item": by_pair[r["pair"]]["fault" if r["role"] == "clean" else "clean"],
                "changed_from": r.get("changed_from"),
                "changed_to": r.get("changed_to"),
                "truth": TRUTH[fault_kind],
                "truth_reason": REASON.get(fault_kind),
                "measured_against": "by construction",
            }
        )
    return items, construction


def real_faults_used() -> dict:
    """Which rows of real-faults-v0 sources (b) and (c) go in, by the rule's two exclusions."""
    _, seen_ids, development = _seen()
    out: dict = {"rule": "RULE.md groups B and C", "groups": {}}
    for group, name in (("B", "script"), ("C", "ai_reading")):
        rows = [json.loads(line) for line in (REAL / f"{name}.jsonl").open(encoding="utf-8")]
        kept = [
            r["item_id"]
            for r in rows
            if r["item_id"] not in seen_ids and r["doc_id"] not in development
        ]
        out["groups"][group] = {
            "file": f"datasets/real-faults-v0/{name}.jsonl",
            "rows": len(rows),
            "dropped_already_a_support_item": sum(r["item_id"] in seen_ids for r in rows),
            "dropped_development_document": sum(
                r["item_id"] not in seen_ids and r["doc_id"] in development for r in rows
            ),
            "kept": sorted(kept),
        }
    return out


def _dump(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, sort_keys=True)


def files() -> dict[str, str]:
    items, construction = build_constructed()
    return {
        "items.jsonl": "".join(_dump(i.model_dump(mode="json")) + "\n" for i in items),
        "construction.jsonl": "".join(_dump(c) + "\n" for c in construction),
        "real_faults_used.json": json.dumps(real_faults_used(), indent=2) + "\n",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    built = files()
    if args.check:
        differ = [n for n, text in built.items() if (HERE / n).read_text(encoding="utf-8") != text]
        print("same" if not differ else f"DIFFER: {', '.join(differ)}")
        return 1 if differ else 0
    for name, text in built.items():
        (HERE / name).write_text(text, encoding="utf-8")
    used = json.loads(built["real_faults_used.json"])
    print(f"group A items {built['items.jsonl'].count(chr(10))}")
    for group, g in used["groups"].items():
        print(f"group {group} kept {len(g['kept'])} of {g['rows']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
