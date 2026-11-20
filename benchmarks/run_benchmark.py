"""Run the benchmark query set end to end and measure each run.

Usage (model must be served by an OpenAI-compatible server, e.g. LM Studio):
    python benchmarks/run_benchmark.py            # run every query without a result yet
    python benchmarks/run_benchmark.py --only Q01 # one query
    python benchmarks/run_benchmark.py --summarize-only

Each query runs as a separate `patentflow run` process. Results go to benchmarks/results/<id>.json;
benchmarks/RESULTS.md is rebuilt from all result files at the end. Resumable: finished queries
are skipped.

Metrics per query
- retrieval: documents returned, and how many carry a CPC code in the classes expected for
  the question (an objective relevance proxy that does not depend on the model)
- citation accuracy: an independent re-check that each fact's quote occurs in the passage it
  cites (own whitespace/case normaliser, not the pipeline's verifier)
- verifier outcome: supported / partial / unsupported / invalid_citation counts
- unsupported claims: facts the verifier refused, plus summary sentences dropped for bad citations
- time: wall-clock seconds for the whole run, plus per-stage durations
- audit sample: a fixed random sample of facts with their source passage, for a separate
  reviewer to grade by hand or with a second model (see benchmarks/audit/)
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
BENCH = ROOT / "benchmarks"
RESULTS = BENCH / "results"
ENV = {
    "PATENTFLOW_PROVIDER": "uspto_bulk_xml",
    "PATENTFLOW_LLM_BACKEND": "openai_compatible",
    "PATENTFLOW_MAX_DOCUMENTS": "10",
    "PATENTFLOW_PASSAGES_PER_DOCUMENT": "15",
    "PATENTFLOW_LLM_MAX_TOKENS": "6000",
}
AUDIT_SUPPORTED, AUDIT_OTHER = 3, 1


def norm(s: str) -> str:
    s = s.replace("—", "-").replace("–", "-").replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip().lower()


def run_query(q: dict, timeout: int) -> dict:
    env = {**os.environ, **ENV}
    t0 = time.time()
    try:
        p = subprocess.run(
            [str(ROOT / ".venv/bin/patentflow"), "run", q["question"], "--out", str(ROOT / "var/reports")],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout,
        )
        out, code = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out, code = (e.stdout or b"").decode() + (e.stderr or b"").decode(), "timeout"
    wall = round(time.time() - t0, 1)
    m = re.search(r"^run (run_[0-9a-f]+): (\w+)", out, re.MULTILINE)
    return {"run_id": m.group(1) if m else None, "status": m.group(2) if m else "no-run",
            "exit": code, "wall_s": wall, "log_tail": out[-1500:]}


def measure(q: dict, base: dict) -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from patentflow.cli import _service
    from patentflow.pipeline.verification import VERIFIER_VERSION

    res = {**q, **base}
    run = _service().store.get(base["run_id"]) if base["run_id"] else None
    if run is None:
        return res
    docs = run.documents
    expected = tuple(c.replace(" ", "") for c in q["cpc"])
    on_class = [d.publication_number for d in docs
                if any(c.replace(" ", "").startswith(expected) for c in d.cpc)]
    passages = {p.passage_id: p.text for d in docs for p in d.passages}
    statuses = Counter(v.status.value for v in run.verifications.values())
    quote_ok = [f.fact_id for f in run.facts
                if f.passage_id in passages and norm(f.quote) in norm(passages[f.passage_id])]
    stages = {}
    for e in run.events:
        if e.duration_ms is not None and e.status in ("succeeded", "failed"):
            stages[e.stage.value] = stages.get(e.stage.value, 0) + round(e.duration_ms / 1000, 1)
    res.update(
        error=run.error,
        documents=len(docs),
        documents_with_text=sum(1 for d in docs if d.passages),
        documents_on_class=len(on_class),
        retrieval_precision=round(len(on_class) / len(docs), 3) if docs else None,
        facts=len(run.facts),
        verification=dict(statuses),
        verifier_version=VERIFIER_VERSION,
        quote_in_cited_passage=len(quote_ok),
        quote_accuracy=round(len(quote_ok) / len(run.facts), 3) if run.facts else None,
        report_facts=len(run.report_fact_ids()),
        unsupported_claims=statuses.get("unsupported", 0) + statuses.get("invalid_citation", 0),
        partial_claims=statuses.get("partial", 0),
        summary_sentences_dropped=run.synthesis.uncited_sentences_dropped if run.synthesis else None,
        themes=[t.theme for t in run.synthesis.themes] if run.synthesis else [],
        llm_calls=run.budget.llm_calls,
        prompt_tokens=run.budget.prompt_tokens,
        completion_tokens=run.budget.completion_tokens,
        stage_seconds=stages,
    )
    rng = random.Random(f"{q['id']}-audit")
    sup = [f for f in run.facts if run.verifications.get(f.fact_id) and
           run.verifications[f.fact_id].status.value == "supported"]
    other = [f for f in run.facts if f not in sup]
    sample = rng.sample(sup, min(AUDIT_SUPPORTED, len(sup))) + rng.sample(other, min(AUDIT_OTHER, len(other)))
    res["audit_sample"] = [
        {"fact_id": f.fact_id, "publication_number": f.publication_number, "passage_id": f.passage_id,
         "verifier": run.verifications[f.fact_id].status.value if f.fact_id in run.verifications else None,
         "category": f.category.value, "statement": f.statement, "quote": f.quote,
         "passage_text": passages.get(f.passage_id, "")[:2500]}
        for f in sample
    ]
    return res


def summarize() -> None:
    rows = [json.loads(p.read_text()) for p in sorted(RESULTS.glob("Q*.json"))]
    audit = {}
    ap = BENCH / "audit" / "grades.json"
    if ap.exists():
        for g in json.loads(ap.read_text()):
            audit[g["fact_id"]] = g
    lines = ["# Benchmark results", "",
             "Generated by `benchmarks/run_benchmark.py`. One row per research query; see METHOD below.", "",
             "| ID | Technology | Status | Time (s) | Docs on-class / retrieved | Facts | Supported | Partial | Unsupported | Quote found in cited passage | Summary sentences dropped |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    tot = Counter()
    for r in rows:
        v = r.get("verification", {})
        lines.append(
            f"| {r['id']} | {r['tech']} | {r['status']} | {r['wall_s']:.0f} | "
            f"{r.get('documents_on_class', 0)}/{r.get('documents', 0)} | {r.get('facts', 0)} | "
            f"{v.get('supported', 0)} | {v.get('partial', 0)} | {r.get('unsupported_claims', 0)} | "
            f"{r.get('quote_in_cited_passage', 0)}/{r.get('facts', 0)} | {r.get('summary_sentences_dropped', '-')} |")
        ok = r["status"] not in ("failed", "no-run")
        tot["runs"] += 1
        tot["ok"] += ok
        tot["wall"] += r["wall_s"]
        if ok:
            tot["wall_ok"] += r["wall_s"]
        for k in ("documents", "documents_on_class", "facts", "quote_in_cited_passage", "unsupported_claims",
                  "partial_claims", "llm_calls"):
            tot[k] += r.get(k, 0) or 0
        tot["supported"] += v.get("supported", 0)
        tot["dropped"] += r.get("summary_sentences_dropped") or 0
        tot["with_on_class"] += bool(r.get("documents_on_class"))
    walls = sorted(r["wall_s"] for r in rows if r["status"] not in ("failed", "no-run"))
    med = walls[len(walls) // 2] if walls else 0
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"  # noqa: E731
    lines += ["", "## Totals", "",
              f"- Queries: {tot['runs']}; completed: {tot['ok']} ({pct(tot['ok'], tot['runs'])})",
              f"- Retrieval: {tot['documents_on_class']}/{tot['documents']} retrieved documents carry an expected CPC class "
              f"({pct(tot['documents_on_class'], tot['documents'])}); queries with at least one on-class document: "
              f"{tot['with_on_class']}/{tot['runs']}",
              f"- Facts extracted: {tot['facts']}; verifier supported {tot['supported']} ({pct(tot['supported'], tot['facts'])}), "
              f"partial {tot['partial_claims']}, unsupported/invalid {tot['unsupported_claims']} ({pct(tot['unsupported_claims'], tot['facts'])})",
              f"- Independent quote check: {tot['quote_in_cited_passage']}/{tot['facts']} quotes occur in the passage they cite "
              f"({pct(tot['quote_in_cited_passage'], tot['facts'])})",
              f"- Summary sentences dropped for missing/invalid citations: {tot['dropped']}",
              f"- Time: total {tot['wall'] / 60:.1f} min; median completed run {med:.0f} s; model calls {tot['llm_calls']}"]
    own = {s["fact_id"] for r in rows for s in r.get("audit_sample", [])}
    audit = {k: v for k, v in audit.items() if k in own}  # the file also holds prosecution grades
    if audit:
        g = Counter(a["grade"] for a in audit.values())
        sup_g = Counter(a["grade"] for a in audit.values() if a.get("verifier") == "supported")
        held_g = Counter(a["grade"] for a in audit.values() if a.get("verifier") != "supported")
        n_sup = sum(sup_g.values())
        lines += ["", "## Independent audit of sampled facts", "",
                  "Graded blind (the grader did not see the verifier's verdict) by a second model, "
                  "claude-sonnet, from the passage text alone. Sample: up to 3 accepted and 1 held-back fact "
                  "per question (by the version 1 verdict), drawn with a fixed seed. Counts below use the current "
                  "verdicts.", "",
                  f"- Facts graded: {len(audit)}; grades: {dict(g)}",
                  f"- Of facts the verifier marked supported: {sup_g.get('correct', 0)}/{n_sup} graded correct "
                  f"({pct(sup_g.get('correct', 0), n_sup)}), {sup_g.get('partly', 0)} partly, "
                  f"{sup_g.get('wrong', 0)} wrong",
                  f"- Of facts the verifier held back: {dict(held_g)}",
                  "- Grader instructions and every grade with its reason: `benchmarks/audit/`"]
    first = sorted((RESULTS / "first_pass").glob("Q*.json"))
    if first:
        lines += ["", "## Reruns", "",
                  f"{len(first)} of {len(rows)} queries failed on the first pass (2026-11-18) and were rerun on "
                  "2026-11-20 after a fix: a batch of passages the model cannot answer is now split in half and "
                  "retried instead of failing the run. Their first-pass results are kept in `results/first_pass/`.", ""]
        for fp in first:
            old_r = json.loads(fp.read_text())
            new_r = next((r for r in rows if r["id"] == old_r["id"]), {})
            nv = new_r.get("verification", {})
            lines.append(f"- {old_r['id']} first pass: {old_r['status']} after {old_r['wall_s']:.0f} s "
                         f"(`{(old_r.get('error') or '')[:110]}`). Rerun: {new_r.get('status')}, "
                         f"{new_r.get('facts', 0)} facts, {nv.get('supported', 0)} supported.")
        lines += ["", "Every other row is from the first pass and was not rerun."]
    v1 = Counter()
    for r in rows:
        for k, n in r.get("verification_v1", {}).items():
            v1[k] += n
    if v1:
        lines += ["", "## Verifier version", "",
                  f"The table and totals use verifier version {rows[0].get('verifier_version', 2)}, applied to the "
                  "stored facts without calling the model again. Version 1, which the runs were first scored with, "
                  f"accepted {v1.get('supported', 0)} facts ({pct(v1.get('supported', 0), tot['facts'])}), with "
                  f"{v1.get('partial', 0)} partial and "
                  f"{v1.get('unsupported', 0) + v1.get('invalid_citation', 0)} unsupported. What changed, and a blind "
                  "audit of the newly accepted facts: [VERIFIER-V2.md](VERIFIER-V2.md). Version 3 only ignores "
                  "quotation-mark style when matching a quote and changed no verdict in these runs: "
                  "[VERIFIER-V3.md](VERIFIER-V3.md)."]
    lines += ["", "## Method", "",
              "- Corpus: USPTO pre-grant publication full text, weekly file ipa241226 (2024-12-26), all 8,116 applications indexed.",
              "- Model: qwen/qwen3.5-9b (Q4_K_M) in LM Studio on one RTX 4090, 16k context, temperature 0.",
              "- Settings: " + ", ".join(f"{k}={v}" for k, v in ENV.items()),
              "- 'On-class' = the document has at least one CPC code starting with a prefix listed for that query in "
              "`benchmarks/queries.json`. It is a relevance proxy: it misses relevant documents classed elsewhere.",
              "- 'Quote found' re-checks every extracted quote against its cited passage with a separate normaliser "
              "(case, whitespace, dashes), independent of the pipeline's verifier."]
    (BENCH / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[: 6 + len(rows)] + lines[6 + len(rows):]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--summarize-only", action="store_true")
    a = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    if not a.summarize_only:
        queries = json.loads((BENCH / "queries.json").read_text())
        for q in queries:
            out = RESULTS / f"{q['id']}.json"
            if (a.only and q["id"] not in a.only) or (not a.only and out.exists()):
                continue
            print(f"[{time.strftime('%H:%M:%S')}] {q['id']} {q['question']}", flush=True)
            base = run_query(q, a.timeout)
            res = measure(q, base)
            out.write_text(json.dumps(res, indent=1, default=str))
            print(f"  -> {res['status']} {res['wall_s']}s facts={res.get('facts')} "
                  f"verif={res.get('verification')} on_class={res.get('documents_on_class')}/{res.get('documents')}",
                  flush=True)
    summarize()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
