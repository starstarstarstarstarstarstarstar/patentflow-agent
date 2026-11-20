"""Prosecution-history test: does extract -> verify hold up on examination records?

Usage (model served by an OpenAI-compatible server; USPTO_ODP_API_KEY set):
    python benchmarks/prosecution_test.py                 # every application without a result
    python benchmarks/prosecution_test.py --summarize-only

Applications were fixed before any extraction ran (benchmarks/prosecution/applications.json):
one hand-picked first case, plus the two most recently filed patented applications whose
title contains "atomic layer deposition" (filed 2021-2023) that have a Non-Final Rejection
and applicant remarks in XML.

Pass mark, set in advance: the independent quote check (does each fact's quote occur in the
passage it cites) should be at least 90%, close to the 91.4% of the landscape benchmark.
The audit sample is graded separately by a reviewer who does not see the verifier's label.

Second pass (2026-11-20): the first pass held back 25 of 67 facts, mostly claim amendments,
because USPTO marks insertions letter by letter and the claim number was not in the quotable
text. After the parser fix the three applications were run again. Marks set before that run:
quote check still at least 90%; share of facts the verifier accepts above the first pass's
62.7%; at most 1 audited accepted fact graded wrong. First-pass files: `first_pass/`.

Unseen set (`--set unseen`): 20 applications across technology centers, chosen by the rule in
`prosecution/SELECTION-UNSEEN.md`, which also fixes the marks. Results go to
`prosecution/unseen/`. Audit sample there: up to 4 accepted and 1 held-back fact per application.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks" / "prosecution"
RESULTS = BENCH / "results"
ENV = {"PATENTFLOW_LLM_BACKEND": "openai_compatible", "PATENTFLOW_LLM_MAX_TOKENS": "6000"}
AUDIT_SUPPORTED, AUDIT_OTHER = 8, 2
PASS_MARK = 0.90


UNSEEN = BENCH / "unseen"
UNSEEN_MARKS = {"quote": 0.90, "accepted": 0.70, "audit_wrong": 0.05}
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def norm(s: str) -> str:
    # Quotation-mark style folded since 2026-11-20 (verifier version 3 does the same); results
    # stored before that were measured without it.
    s = s.replace("—", "-").replace("–", "-").replace(" ", " ").translate(_QUOTES)
    return re.sub(r"\s+", " ", s).strip().lower()


def run_one(app: str, timeout: int) -> dict:
    t0 = time.time()
    try:
        p = subprocess.run(
            [str(ROOT / ".venv/bin/patentflow"), "prosecution", app, "--out", str(ROOT / "var/reports")],
            cwd=ROOT, env={**os.environ, **ENV}, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:  # one slow application must not stop the set
        return {"run_id": None, "status": "timeout", "exit": None, "wall_s": round(time.time() - t0, 1),
                "log_tail": f"no result within {timeout} s"}
    out = p.stdout + p.stderr
    m = re.search(r"^run (run_[0-9a-f]+): (\w+)", out, re.MULTILINE)
    return {"run_id": m.group(1) if m else None, "status": m.group(2) if m else "no-run",
            "exit": p.returncode, "wall_s": round(time.time() - t0, 1), "log_tail": out[-1200:]}


def measure(entry: dict, base: dict) -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from patentflow.cli import _service
    from patentflow.pipeline.verification import VERIFIER_VERSION

    res = {**entry, **base}
    run = _service().store.get(base["run_id"]) if base["run_id"] else None
    if run is None:
        return res
    passages = {p.passage_id: p.text for d in run.documents for p in d.passages}
    statuses = Counter(v.status.value for v in run.verifications.values())
    quote_ok = [f for f in run.facts
                if f.passage_id in passages and norm(f.quote) in norm(passages[f.passage_id])]
    by_doc = Counter(f.publication_number for f in run.facts)
    res.update(
        error=run.error,
        objective=run.plan.objective if run.plan else "",
        documents=[{"id": d.publication_number, "title": d.title, "passages": len(d.passages),
                    "chars": sum(len(p.text) for p in d.passages), "facts": by_doc.get(d.publication_number, 0)}
                   for d in run.documents],
        documents_total=len(run.documents),
        documents_with_text=sum(1 for d in run.documents if d.passages),
        facts=len(run.facts),
        categories=dict(Counter(f.category.value for f in run.facts)),
        amendment_accepted=sum(1 for f in run.facts if f.category.value == "amendment"
                               and run.verifications[f.fact_id].status.value == "supported"),
        verification=dict(statuses),
        verifier_version=VERIFIER_VERSION,
        quote_in_cited_passage=len(quote_ok),
        quote_accuracy=round(len(quote_ok) / len(run.facts), 3) if run.facts else None,
        report_facts=len(run.report_fact_ids()),
        summary_sentences_dropped=run.synthesis.uncited_sentences_dropped if run.synthesis else None,
        themes=[t.theme for t in run.synthesis.themes] if run.synthesis else [],
        llm_calls=run.budget.llm_calls,
        warnings=run.warnings,
    )
    rng = random.Random(f"{entry['application']}-audit")
    sup = [f for f in run.facts if run.verifications[f.fact_id].status.value == "supported"]
    other = [f for f in run.facts if f not in sup]
    sample = rng.sample(sup, min(AUDIT_SUPPORTED, len(sup))) + rng.sample(other, min(AUDIT_OTHER, len(other)))
    res["audit_sample"] = [
        {"fact_id": f.fact_id, "publication_number": f.publication_number, "passage_id": f.passage_id,
         "verifier": run.verifications[f.fact_id].status.value, "category": f.category.value,
         "statement": f.statement, "quote": f.quote, "passage_text": passages.get(f.passage_id, "")[:2500]}
        for f in sample
    ]
    return res


def summarize() -> None:
    rows = [json.loads(p.read_text()) for p in sorted(RESULTS.glob("*.json"))]
    audit = {}
    ap = ROOT / "benchmarks" / "audit" / "grades.json"
    if ap.exists():
        audit = {g["fact_id"]: g for g in json.loads(ap.read_text())}
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"  # noqa: E731
    lines = ["# Prosecution-history test results", "",
             "Generated by `benchmarks/prosecution_test.py`. One row per application.", "",
             "| Application | Status | Time (s) | Documents read / listed | Facts | Supported | Partial | Unsupported | Quote found in cited passage | Model calls |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    tot = Counter()
    cats = Counter()
    for r in rows:
        v = r.get("verification", {})
        bad = v.get("unsupported", 0) + v.get("invalid_citation", 0)
        lines.append(
            f"| {r['application']} | {r['status']} | {r['wall_s']:.0f} | "
            f"{r.get('documents_with_text', 0)}/{r.get('documents_total', 0)} | {r.get('facts', 0)} | "
            f"{v.get('supported', 0)} | {v.get('partial', 0)} | {bad} | "
            f"{r.get('quote_in_cited_passage', 0)}/{r.get('facts', 0)} | {r.get('llm_calls', 0)} |")
        for k in ("facts", "quote_in_cited_passage", "documents_total", "documents_with_text"):
            tot[k] += r.get(k, 0) or 0
        tot["supported"] += v.get("supported", 0)
        tot["partial"] += v.get("partial", 0)
        tot["bad"] += bad
        tot["wall"] += r["wall_s"]
        cats.update(r.get("categories", {}))
    rate = tot["quote_in_cited_passage"] / tot["facts"] if tot["facts"] else 0
    lines += ["", "## Totals", "",
              f"- Applications: {len(rows)}; file-wrapper documents with text: {tot['documents_with_text']} of "
              f"{tot['documents_total']} listed (the rest are offered as PDF only and were not read)",
              f"- Facts extracted: {tot['facts']}; verifier supported {tot['supported']} "
              f"({pct(tot['supported'], tot['facts'])}), partial {tot['partial']}, unsupported/invalid {tot['bad']} "
              f"({pct(tot['bad'], tot['facts'])})",
              f"- Independent quote check: {tot['quote_in_cited_passage']}/{tot['facts']} quotes occur in the passage "
              f"they cite ({pct(tot['quote_in_cited_passage'], tot['facts'])}); pass mark set in advance "
              f"{PASS_MARK:.0%}: **{'PASS' if rate >= PASS_MARK else 'FAIL'}**",
              "- Facts by category: " + ", ".join(f"{k} {n}" for k, n in cats.most_common()),
              f"- Time: {tot['wall'] / 60:.1f} min in total"]
    first = [json.loads(p.read_text()) for p in sorted((BENCH / "first_pass").glob("[0-9]*.json"))]
    if first:
        f = Counter()
        for r in first:
            v = r.get("verification_v1", r["verification"])
            f["facts"] += r["facts"]
            f["sup"] += v.get("supported", 0)
            f["q"] += r["quote_in_cited_passage"]
            f["amend"] += r.get("categories", {}).get("amendment", 0)
        lines += ["", "## Compared with the first pass", "",
                  "The first pass read claim amendments as USPTO marks them, letter by letter, and repeated nested "
                  "claim text. The parser now joins those marks into the wording that was added or deleted and "
                  "writes it, with the claim number, as a note the model can quote.", "",
                  "| | First pass | This pass |", "|---|---|---|",
                  f"| Facts extracted | {f['facts']} | {tot['facts']} |",
                  f"| Accepted by the verifier | {f['sup']} ({pct(f['sup'], f['facts'])}) | "
                  f"{tot['supported']} ({pct(tot['supported'], tot['facts'])}) |",
                  f"| Quotes found in cited passage | {f['q']}/{f['facts']} | "
                  f"{tot['quote_in_cited_passage']}/{tot['facts']} |",
                  f"| Amendment facts | {f['amend']} | {cats.get('amendment', 0)} |",
                  "", "First-pass files and their audit grades: `first_pass/`.",
                  "", "The verifier counts are from version 3, which ignores quotation-mark style when matching a "
                  "quote (`../VERIFIER-V3.md`). The run itself was scored by version 2, which accepted 65 (82.3%): "
                  "3 quotes differed from the document only by a straight apostrophe. The quote-found column was "
                  "measured before that change and still counts those 3 as not found."]
        inter = []
        for name, folder in (("with quotation marks around each piece", BENCH / "intermediate"),
                             ("without quotation marks, ending in a full stop", BENCH / "intermediate" / "run_b")):
            rs = [json.loads(p.read_text()) for p in sorted(folder.glob("[0-9]*.json"))]
            if rs:
                n = sum(r["facts"] for r in rs)
                a = sum(r["verification"].get("supported", 0) for r in rs)
                q = sum(r["quote_in_cited_passage"] for r in rs)
                inter.append(f"- Note written {name}: {n} facts, {a} accepted ({pct(a, n)}), {q}/{n} quotes found.")
        if inter:
            lines += ["", "This pass took three runs. The wording of the amendment note was changed twice because the "
                      "model miscopied it (a backslash before each quotation mark, then a dropped full stop), which "
                      "made the verifier reject the most important amendment of application 18519290. The table "
                      "above is the third run. The two earlier runs, kept in `intermediate/`:", ""] + inter
            lines += ["", "The note wording was adjusted on these same three applications, so this pass shows the "
                      "defect is fixed here. It is not a measurement on unseen applications."]
    ids = {s["fact_id"]: s for r in rows for s in r.get("audit_sample", [])}
    graded = {i: audit[i] for i in ids if i in audit}
    if graded:
        g = Counter(a["grade"] for a in graded.values())
        sup_g = Counter(a["grade"] for i, a in graded.items() if ids[i]["verifier"] == "supported")
        held_g = Counter(a["grade"] for i, a in graded.items() if ids[i]["verifier"] != "supported")
        n_sup = sum(sup_g.values())
        lines += ["", "## Independent audit of sampled facts", "",
                  "Graded blind (the grader did not see the verifier's verdict) by a second model, "
                  "claude-sonnet, from the passage text alone. Sample: up to 8 accepted and 2 held-back facts "
                  "per application, drawn with a fixed seed.", "",
                  f"- Facts graded: {len(graded)}; grades: {dict(g)}",
                  f"- Of facts the verifier marked supported: {sup_g.get('correct', 0)}/{n_sup} graded correct "
                  f"({pct(sup_g.get('correct', 0), n_sup)}), {sup_g.get('partly', 0)} partly, "
                  f"{sup_g.get('wrong', 0)} wrong",
                  f"- Of facts the verifier held back: {dict(held_g)}",
                  "- Grader instructions and every grade with its reason: `benchmarks/audit/`"]
    lines += ["", "## Method", "",
              "- Source: USPTO Open Data Portal, `patent/applications/{number}/documents`; Office actions, applicant "
              "remarks and claim sets offered as XML. Of each claim set, independent claims and claims that paper "
              "added, amended or cancelled are read.",
              "- Model: qwen/qwen3.5-9b (Q4_K_M) in LM Studio on one RTX 4090, 16k context, temperature 0.",
              "- Settings: " + ", ".join(f"{k}={v}" for k, v in ENV.items()),
              "- 'Quote found' re-checks every extracted quote against its cited passage with a separate normaliser "
              "(case, whitespace, dashes), independent of the pipeline's verifier.",
              "- Three applications are a smoke test, not a benchmark: they show whether the method transfers, "
              "not how often it is right across art units or rejection types."]
    (BENCH / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def summarize_unseen() -> None:
    rows = [json.loads(p.read_text()) for p in sorted(RESULTS.glob("*.json"))]
    apps = json.loads((BENCH / "applications_unseen.json").read_text())
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"  # noqa: E731
    lines = ["# Prosecution-history test on unseen applications", "",
             "Generated by `benchmarks/prosecution_test.py --set unseen`. Applications, rule and marks were fixed "
             "in `../SELECTION-UNSEEN.md` before any of them was fetched. Parser, prompt and verifier were not "
             "changed after the run started.", "",
             "| Art unit | Application | Status | Time (s) | Documents read / listed | Facts | Accepted | Partial | "
             "Unsupported | Quote found | Amendment facts accepted |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    tot, cats, by_tc = Counter(), Counter(), {}
    for r in rows:
        v = r.get("verification", {})
        bad = v.get("unsupported", 0) + v.get("invalid_citation", 0)
        am = r.get("amendment_accepted")
        lines.append(
            f"| {r.get('art_unit', '')} | {r['application']} | {r['status']} | {r['wall_s']:.0f} | "
            f"{r.get('documents_with_text', 0)}/{r.get('documents_total', 0)} | {r.get('facts', 0)} | "
            f"{v.get('supported', 0)} | {v.get('partial', 0)} | {bad} | "
            f"{r.get('quote_in_cited_passage', 0)}/{r.get('facts', 0)} | "
            f"{am if am is not None else ''}/{r.get('categories', {}).get('amendment', 0)} |")
        for k in ("facts", "quote_in_cited_passage", "documents_total", "documents_with_text", "amendment_accepted"):
            tot[k] += r.get(k, 0) or 0
        tot["supported"] += v.get("supported", 0)
        tot["partial"] += v.get("partial", 0)
        tot["bad"] += bad
        tot["wall"] += r["wall_s"]
        tot["done"] += r["status"] in ("awaiting_review", "approved")
        cats.update(r.get("categories", {}))
        tc = by_tc.setdefault(str(r.get("art_unit", ""))[:2] + "00", Counter())
        tc["facts"] += r.get("facts", 0) or 0
        tc["supported"] += v.get("supported", 0)
        tc["quote"] += r.get("quote_in_cited_passage", 0) or 0
        tc["apps"] += 1
    n = tot["facts"]
    q_ok = n and tot["quote_in_cited_passage"] / n >= UNSEEN_MARKS["quote"]
    a_ok = n and tot["supported"] / n >= UNSEEN_MARKS["accepted"]
    lines += ["", "## Totals and marks", "",
              f"- Applications run: {len(rows)} of {len(apps)} chosen; completed {tot['done']} of {len(rows)}: "
              f"**{'PASS' if rows and tot['done'] == len(apps) else 'FAIL'}** (mark: every application completes)",
              f"- File-wrapper documents with text: {tot['documents_with_text']} of {tot['documents_total']} listed "
              "(the rest are offered as PDF only and were not read)",
              f"- Facts extracted: {n}; by category: " + ", ".join(f"{k} {c}" for k, c in cats.most_common()),
              f"- Quote check: {tot['quote_in_cited_passage']}/{n} quotes occur in the passage they cite "
              f"({pct(tot['quote_in_cited_passage'], n)}); mark {UNSEEN_MARKS['quote']:.0%}: "
              f"**{'PASS' if q_ok else 'FAIL'}**",
              f"- Verifier accepts {tot['supported']} ({pct(tot['supported'], n)}), partial {tot['partial']}, "
              f"unsupported/invalid {tot['bad']}; mark {UNSEEN_MARKS['accepted']:.0%}: "
              f"**{'PASS' if a_ok else 'FAIL'}**",
              f"- Amendment facts accepted: {tot['amendment_accepted']} of {cats.get('amendment', 0)}",
              f"- Time: {tot['wall'] / 60:.1f} min in total",
              "", "## By technology center", "",
              "| Technology center | Applications | Facts | Accepted | Quote found |", "|---|---|---|---|---|"]
    for tc, c in sorted(by_tc.items()):
        lines.append(f"| {tc} | {c['apps']} | {c['facts']} | {c['supported']} ({pct(c['supported'], c['facts'])}) | "
                     f"{c['quote']} ({pct(c['quote'], c['facts'])}) |")
    gp = UNSEEN / "audit_grades.json"
    ids = {s["fact_id"]: s for r in rows for s in r.get("audit_sample", [])}
    if gp.exists():
        graded = {g["fact_id"]: g for g in json.loads(gp.read_text()) if g["fact_id"] in ids}
        sup_g = Counter(g["grade"] for i, g in graded.items() if ids[i]["verifier"] == "supported")
        held_g = Counter(g["grade"] for i, g in graded.items() if ids[i]["verifier"] != "supported")
        n_sup = sum(sup_g.values())
        w_ok = n_sup and sup_g.get("wrong", 0) / n_sup <= UNSEEN_MARKS["audit_wrong"]
        lines += ["", "## Independent audit of sampled facts", "",
                  "Graded blind (the grader did not see the verifier's verdict) by a second model, claude-sonnet, "
                  f"from the passage text alone. Sample: up to {AUDIT_SUPPORTED} accepted and {AUDIT_OTHER} held-back "
                  "fact per application, drawn with a fixed seed.", "",
                  f"- Facts graded: {len(graded)} of {len(ids)} sampled",
                  f"- Accepted by the verifier ({n_sup}): {sup_g.get('correct', 0)} correct, "
                  f"{sup_g.get('partly', 0)} partly, {sup_g.get('wrong', 0)} wrong"
                  + (f", {sup_g['unknown']} unknown" if sup_g.get("unknown") else "")
                  + f" ({pct(sup_g.get('wrong', 0), n_sup)} wrong); mark at most "
                  f"{UNSEEN_MARKS['audit_wrong']:.0%} wrong: **{'PASS' if w_ok else 'FAIL'}**",
                  f"- Held back by the verifier ({sum(held_g.values())}): {held_g.get('correct', 0)} correct, "
                  f"{held_g.get('partly', 0)} partly, {held_g.get('wrong', 0)} wrong",
                  "- Every grade with its reason: `audit_grades.json`; samples as the grader saw them: "
                  "`audit_samples.json`"]
    notes = UNSEEN / "NOTES.md"
    if notes.exists():
        lines += ["", notes.read_text().strip()]
    lines += ["", "## Method", "",
              "- Source: USPTO Open Data Portal file wrapper; Office actions, applicant remarks and claim sets "
              "offered as XML.",
              "- Model: qwen/qwen3.5-9b (Q4_K_M) in LM Studio on one RTX 4090, 16k context, temperature 0.",
              "- Settings: " + ", ".join(f"{k}={v}" for k, v in ENV.items()),
              "- 'Quote found' re-checks every quote against its cited passage with a separate normaliser (case, "
              "white space, dashes, quotation-mark style), independent of the pipeline's verifier.",
              "- The rule takes the most recently filed 2023 applications that are already patented, so these are "
              "fast grants: short files, often one rejection and one reply. Long, contested files are not covered."]
    (UNSEEN / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--summarize-only", action="store_true")
    ap.add_argument("--set", choices=("tuned", "unseen"), default="tuned")
    a = ap.parse_args()
    global RESULTS, AUDIT_SUPPORTED, AUDIT_OTHER
    apps_file = BENCH / "applications.json"
    if a.set == "unseen":
        RESULTS, AUDIT_SUPPORTED, AUDIT_OTHER = UNSEEN / "results", 4, 1
        apps_file = BENCH / "applications_unseen.json"
    RESULTS.mkdir(parents=True, exist_ok=True)
    if not a.summarize_only:
        for entry in json.loads(apps_file.read_text()):
            out = RESULTS / f"{entry['application']}.json"
            if out.exists():
                continue
            print(f"[{time.strftime('%H:%M:%S')}] {entry['application']} {entry['title']}", flush=True)
            res = measure(entry, run_one(entry["application"], a.timeout))
            out.write_text(json.dumps(res, indent=1, default=str))
            print(f"  -> {res['status']} {res['wall_s']}s facts={res.get('facts')} verif={res.get('verification')} "
                  f"quote_ok={res.get('quote_in_cited_passage')}", flush=True)
    summarize_unseen() if a.set == "unseen" else summarize()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
