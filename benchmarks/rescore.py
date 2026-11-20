"""Re-score saved runs with the current verifier, without calling the model.

    python benchmarks/rescore.py            # update result files, write the flip sample
    python benchmarks/rescore.py --report   # also write benchmarks/VERIFIER-V2.md

Verifier version 2 lets words of a statement come from the sentence around the quote (see
`pipeline/verification.py`). This script applies it to the facts and passages stored for every
benchmark run. The first verdicts are kept in each result file as `verification_v1`.
Runs made after the change (the prosecution second pass) carry `verifier_version` from the start
and get no version 1 label. `VERIFIER-V2.md` was written before that second pass: `--report`
now reads the newer prosecution runs, so do not regenerate it expecting the same table.

Version 3 (quotation-mark style ignored when matching a quote) was applied with this script too:
3 more prosecution facts accepted, none lost, landscape unchanged. See `VERIFIER-V3.md`. The
flip sample files are the record of the version 2 audit and are only rewritten with
`--flip-sample`.

Facts that change from held back to accepted ("flips") are the risk of a looser rule, so a
fixed random sample of them goes to a blind grader (benchmarks/audit/flip_samples.json, same
instructions as the first audit). Pass mark, set before grading: at most 1 sampled flip
graded wrong, and at least 80% graded correct. Otherwise the rule is tightened or reverted.

Only verdicts are recomputed. Stored reports and summaries were written from version 1
verdicts and are not regenerated.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks"
AUDIT = BENCH / "audit"
SETS = [("landscape", BENCH / "results"), ("prosecution", BENCH / "prosecution" / "results")]
FLIP_SAMPLE = 40
MAX_WRONG, MIN_CORRECT = 1, 0.80
sys.path.insert(0, str(ROOT / "src"))


def rescore() -> tuple[list[dict], dict]:
    from patentflow.cli import _service
    from patentflow.pipeline.verification import (
        PROSECUTION_LABEL_WORDS,
        VERIFIER_VERSION,
        check_fact,
    )

    store = _service().store
    flips, totals = [], {}
    for kind, folder in SETS:
        before, after = Counter(), Counter()
        for path in sorted(folder.glob("*.json")):
            r = json.loads(path.read_text())
            run = store.get(r["run_id"])
            docs = {d.publication_number: d for d in run.documents}
            labels = PROSECUTION_LABEL_WORDS if run.kind == "prosecution" else frozenset()
            passages = {p.passage_id: p.text for d in run.documents for p in d.passages}
            new = {}
            for f in run.facts:
                old = run.verifications[f.fact_id].status.value
                v = check_fact(f, docs, extra_label_words=labels)
                new[f.fact_id] = v.status.value
                before[old] += 1
                after[v.status.value] += 1
                if old != "supported" and v.status.value == "supported":
                    flips.append({"fact_id": f.fact_id, "kind": kind, "source": path.stem, "was": old,
                                  "question": r.get("question") or r.get("objective") or "",
                                  "document": f.publication_number, "statement": f.statement, "quote": f.quote,
                                  "passage_text": passages.get(f.passage_id, "")[:2500]})
                if old == "supported" and v.status.value != "supported":
                    raise SystemExit(f"{f.fact_id} lost its accepted status: the new rule must only add")
            counts = Counter(new.values())
            # Only a run that was first scored by version 1 has version 1 verdicts to keep.
            had_v1 = "verification_v1" in r or r.get("verifier_version", 1) == 1
            if had_v1:
                r.setdefault("verification_v1", r["verification"])
            elif r.get("verifier_version") == 2 and r["verification"] != dict(counts):
                r.setdefault("verification_v2", r["verification"])  # a run first scored by version 2
            r["verification"] = dict(counts)
            r["verifier_version"] = VERIFIER_VERSION
            r["report_facts"] = counts.get("supported", 0)
            r["partial_claims"] = counts.get("partial", 0)
            r["unsupported_claims"] = counts.get("unsupported", 0) + counts.get("invalid_citation", 0)
            for s in r.get("audit_sample", []):
                if had_v1:
                    s.setdefault("verifier_v1", s["verifier"])
                s["verifier"] = new[s["fact_id"]]
            path.write_text(json.dumps(r, indent=1, default=str))
        totals[kind] = {"before": dict(before), "after": dict(after)}
    return flips, totals


def write_flip_sample(flips: list[dict]) -> list[dict]:
    rng = random.Random("patentflow-flips")
    land = [f for f in flips if f["kind"] == "landscape"]
    sample = rng.sample(land, min(FLIP_SAMPLE, len(land))) + [f for f in flips if f["kind"] != "landscape"]
    rng.shuffle(sample)
    blind = [{k: f[k] for k in ("fact_id", "kind", "question", "document", "statement", "quote", "passage_text")}
             | {"passage_truncated": len(f["passage_text"]) >= 2500} for f in sample]
    (AUDIT / "flip_samples.json").write_text(json.dumps(blind, indent=1, ensure_ascii=False))
    (AUDIT / "flips_all.json").write_text(json.dumps(
        [{k: f[k] for k in ("fact_id", "kind", "source", "was")} for f in flips], indent=1))
    return sample


def report(flips: list[dict], totals: dict) -> None:
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"  # noqa: E731
    lines = ["# Verifier version 2: re-score of every saved run", "",
             "Generated by `benchmarks/rescore.py`. No model was called: the stored facts and passages of each run",
             "were checked again with the new rule.", "",
             "**The change.** Version 1 accepted a fact only if at least 80% of the statement's content words were in",
             "the quote. Version 2 also accepts when the missing words are in the sentence around the quote (at most",
             "300 characters either side), provided the quote still anchors the statement (all its numbers, or at",
             "least half its words) and names every two-letter element symbol the statement names. Numbers, units,",
             "chemical formulas and negation must still be in the quote itself. Version 2 can only add accepted facts.",
             "", "| Run set | Facts | Accepted v1 | Accepted v2 | Partial v1 → v2 | Unsupported v1 → v2 |", "|---|---|---|---|---|---|"]
    for kind, t in totals.items():
        b, a = t["before"], t["after"]
        n = sum(b.values())
        bad = lambda c: c.get("unsupported", 0) + c.get("invalid_citation", 0)  # noqa: E731
        lines.append(f"| {kind} | {n} | {b.get('supported', 0)} ({pct(b.get('supported', 0), n)}) | "
                     f"{a.get('supported', 0)} ({pct(a.get('supported', 0), n)}) | "
                     f"{b.get('partial', 0)} → {a.get('partial', 0)} | {bad(b)} → {bad(a)} |")
    by_src = Counter(f["source"] for f in flips)
    lines += ["", f"Newly accepted facts: {len(flips)} "
              f"({', '.join(f'{k} {n}' for k, n in sorted(by_src.items()))}).", ""]
    gp = AUDIT / "grades.json"
    if gp.exists():
        labels = {s["fact_id"]: s for _, folder in SETS for p in folder.glob("*.json")
                  for s in json.loads(p.read_text()).get("audit_sample", [])}
        lines += ["## First audit sample under each version", "",
                  "The 93 facts graded blind in the first audit, by what each version does with them.", "",
                  "| | Correct | Partly | Wrong |", "|---|---|---|---|"]
        for name, field in (("Accepted by v1", "verifier_v1"), ("Accepted by v2", "verifier")):
            c = Counter(g["grade"] for g in json.loads(gp.read_text())
                        if labels[g["fact_id"]].get(field, labels[g["fact_id"]]["verifier"]) == "supported")
            lines.append(f"| {name} ({sum(c.values())}) | {c.get('correct', 0)} | {c.get('partly', 0)} | {c.get('wrong', 0)} |")
        for name, field in (("Held back by v1", "verifier_v1"), ("Held back by v2", "verifier")):
            c = Counter(g["grade"] for g in json.loads(gp.read_text())
                        if labels[g["fact_id"]].get(field, labels[g["fact_id"]]["verifier"]) != "supported")
            lines.append(f"| {name} ({sum(c.values())}) | {c.get('correct', 0)} | {c.get('partly', 0)} | {c.get('wrong', 0)} |")
    fp = AUDIT / "flip_grades_raw.json"
    if fp.exists():
        g = json.loads(fp.read_text())
        c = Counter(x["grade"] for x in g)
        n = len(g)
        ok = c.get("wrong", 0) <= MAX_WRONG and c.get("correct", 0) / n >= MIN_CORRECT
        lines += ["", "## Blind audit of newly accepted facts", "",
                  f"A fixed random sample of {n} of the {len(flips)} newly accepted facts, graded by a second model "
                  "(claude-sonnet) from the passage text alone, without being told what the sample was. It had the "
                  "instructions of the first audit plus one more: check that the statement attaches each value to the "
                  "subject the passage attaches it to, and grade a wrong subject as wrong. That is the error a rule "
                  "that reads the surrounding sentence could let through.", "",
                  f"- Grades: {c.get('correct', 0)} correct, {c.get('partly', 0)} partly, {c.get('wrong', 0)} wrong"
                  + (f", {c['unknown']} unknown" if c.get("unknown") else ""),
                  f"- Pass mark set before grading: at most {MAX_WRONG} wrong and at least {MIN_CORRECT:.0%} correct: "
                  f"**{'PASS' if ok else 'FAIL'}** ({pct(c.get('correct', 0), n)} correct)",
                  "- Every grade with its reason: `benchmarks/audit/flip_grades_raw.json`"]
        if c.get("unknown"):
            lines.append("- 'Unknown' means the quote lay beyond the 2,500-character cut of the sample text. The "
                         "verifier found each such quote in the full passage.")
    lines += ["", "## Limits", "",
              "- Reports and summaries stored for these runs were written from version 1 verdicts and were not regenerated.",
              "- The grader is a model, not a patent professional.",
              "- A fact accepted through its surrounding sentence carries a warning in the report telling the reviewer to read the passage."]
    (BENCH / "VERIFIER-V2.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--flip-sample", action="store_true", help="rewrite benchmarks/audit/flip_samples.json")
    a = ap.parse_args()
    flips, totals = rescore()
    print(json.dumps(totals), "| changed since the stored verdicts", len(flips))
    if a.flip_sample:  # the files in benchmarks/audit/ are the record of the version 2 audit
        print("sampled", len(write_flip_sample(flips)))
    if a.report:
        report(flips, totals)
