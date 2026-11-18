"""Score the evidence verifier against a labelled set, and check a full run's citations.

Two measurements:

1. Verifier vs gold labels (eval/verification_set.jsonl). Each item is a statement, a quote and a
   cited passage from the offline fixture corpus, labelled by meaning: supported, partial,
   unsupported or invalid_citation. We report:
   - report-gate precision/recall/F1, where "positive" means the verifier lets the fact into
     the report (status supported). Precision here is citation precision: of the facts that
     would be reported, the share whose citation truly supports the statement.
   - invalid-citation detection precision/recall.
   - 4-class accuracy and the confusion matrix.
   The set deliberately contains cases a string-level verifier gets wrong (negation, background
   art, a reagent called a material). Those keep the numbers honest; they are not bugs to hide.

2. End-to-end citation exactness: run the offline pipeline and check that every fact in the
   report has a quote that occurs verbatim in its cited passage of the cited publication.

Usage: python -m patentflow.evaluation.metrics [--dataset PATH] [--json] [--min-precision 0.9]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from patentflow.pipeline.verification import check_fact, normalize
from patentflow.retrieval.index import load_fixture_documents
from patentflow.schemas import ExtractedFact, FactCategory, PatentDocument

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATASET = ROOT / "eval" / "verification_set.jsonl"
DEFAULT_CORPUS = ROOT / "data" / "fixtures" / "sodium_ion_anode_snippets.json"
LABELS = ["supported", "partial", "unsupported", "invalid_citation"]


def _prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {
        "precision": round(p, 4),
        "recall": round(r, 4),
        "f1": round(f, 4),
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


def load_items(path: Path) -> list[dict[str, Any]]:
    items = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            items.append(json.loads(line))
    return items


def score_verifier(items: list[dict], documents: dict[str, PatentDocument]) -> dict[str, Any]:
    confusion: dict[str, Counter] = {g: Counter() for g in LABELS}
    errors = []
    for it in items:
        fact = ExtractedFact(
            publication_number=it["publication_number"],
            passage_id=it["passage_id"],
            category=FactCategory.material,
            statement=it["statement"],
            quote=it["quote"],
            extractor="eval",
        )
        pred = check_fact(fact, documents).status.value
        confusion[it["gold"]][pred] += 1
        if pred != it["gold"]:
            errors.append(
                {
                    "id": it["id"],
                    "gold": it["gold"],
                    "pred": pred,
                    "statement": it["statement"],
                    "why": it.get("why", ""),
                }
            )

    def count(gold_pred) -> int:
        return sum(confusion[g][p] for g in LABELS for p in LABELS if gold_pred(g, p))

    gate = _prf(
        tp=count(lambda g, p: g == "supported" and p == "supported"),
        fp=count(lambda g, p: g != "supported" and p == "supported"),
        fn=count(lambda g, p: g == "supported" and p != "supported"),
    )
    invalid = _prf(
        tp=count(lambda g, p: g == "invalid_citation" and p == "invalid_citation"),
        fp=count(lambda g, p: g != "invalid_citation" and p == "invalid_citation"),
        fn=count(lambda g, p: g == "invalid_citation" and p != "invalid_citation"),
    )
    correct = count(lambda g, p: g == p)
    return {
        "items": len(items),
        "gold_counts": {g: sum(confusion[g].values()) for g in LABELS},
        "report_gate": gate,
        "citation_precision": gate["precision"],
        "invalid_citation_detection": invalid,
        "accuracy": round(correct / len(items), 4) if items else 0.0,
        "confusion": {g: {p: confusion[g][p] for p in LABELS} for g in LABELS},
        "errors": errors,
    }


def citation_exactness(run) -> dict[str, Any]:
    ids = run.report_fact_ids()
    bad = []
    for fid in ids:
        f = run.fact(fid)
        doc = run.document(f.publication_number) if f else None
        passage = doc.passage(f.passage_id) if doc and f else None
        if not passage or normalize(f.quote) not in normalize(passage.text):
            bad.append(fid)
    return {
        "report_facts": len(ids),
        "exact": len(ids) - len(bad),
        "rate": round((len(ids) - len(bad)) / len(ids), 4) if ids else 1.0,
        "bad": bad,
    }


def run_end_to_end(corpus: Path) -> dict[str, Any]:
    import tempfile

    from patentflow.config import Settings
    from patentflow.schemas import ResearchRequest
    from patentflow.service import PatentFlowService
    from patentflow.storage.db import RunStore

    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(
            provider="offline",
            llm_backend="mock",
            offline_corpus=corpus,
            db_path=Path(tmp) / "eval.sqlite3",
        )
        svc = PatentFlowService(settings, RunStore(settings.db_path))
        run = svc.research(
            ResearchRequest(
                question="What anode materials and synthesis conditions are disclosed for "
                "sodium-ion batteries?"
            )
        )
        out = citation_exactness(run)
        out["run_status"] = run.status.value
        out["verification"] = dict(Counter(v.status.value for v in run.verifications.values()))
        return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dataset", default=str(DEFAULT_DATASET))
    ap.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--min-precision", type=float, help="exit 1 if citation precision falls below this"
    )
    ap.add_argument("--skip-e2e", action="store_true")
    a = ap.parse_args(argv)

    dataset = Path(a.dataset)
    if not dataset.is_absolute() and not dataset.exists():
        dataset = ROOT / dataset
    _, docs = load_fixture_documents(Path(a.corpus))
    documents = {d.publication_number: d for d in docs}
    result: dict[str, Any] = {
        "dataset": str(dataset.name),
        "verifier": score_verifier(load_items(dataset), documents),
    }
    if not a.skip_e2e:
        result["end_to_end"] = run_end_to_end(Path(a.corpus))

    if a.json:
        print(json.dumps(result, indent=2))
    else:
        v = result["verifier"]
        g = v["report_gate"]
        print(f"Verification set: {v['items']} items {v['gold_counts']}")
        print(
            f"  citation precision (report gate): {g['precision']:.3f}  "
            f"recall: {g['recall']:.3f}  F1: {g['f1']:.3f}  (tp={g['tp']} fp={g['fp']} "
            f"fn={g['fn']})"
        )
        inv = v["invalid_citation_detection"]
        print(
            f"  invalid-citation detection: precision {inv['precision']:.3f}, "
            f"recall {inv['recall']:.3f}"
        )
        print(f"  4-class accuracy: {v['accuracy']:.3f}")
        print("  confusion (rows gold, cols predicted):")
        print("    " + " ".join(f"{p[:11]:>12}" for p in LABELS))
        for gl in LABELS:
            print(f"    {gl[:11]:<11}" + "".join(f"{v['confusion'][gl][p]:>12}" for p in LABELS))
        for e in v["errors"]:
            print(
                f"  miss {e['id']}: gold {e['gold']}, got {e['pred']}: {e['statement'][:70]}"
                f" ({e['why']})"
            )
        if "end_to_end" in result:
            e2e = result["end_to_end"]
            print(
                f"End-to-end offline run: {e2e['run_status']}; {e2e['exact']}/"
                f"{e2e['report_facts']} report facts have verbatim quotes in the cited passage "
                f"(rate {e2e['rate']:.3f})"
            )
    if a.min_precision is not None and result["verifier"]["citation_precision"] < a.min_precision:
        print(f"citation precision below {a.min_precision}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
