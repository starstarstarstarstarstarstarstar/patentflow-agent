"""Stage 7: report export (Markdown, HTML, CSV, JSON).

Reports contain only facts that passed verification and were not excluded in review. Every
finding cites [F#] numbers that resolve to a publication, passage id and verbatim quote.
"""

from __future__ import annotations

import csv
import html
import io
import json
from typing import Any

from patentflow.pipeline.review import review_counts
from patentflow.pipeline.synthesis import validate_sentences
from patentflow.schemas import ResearchRun, RunStatus, SupportStatus

DISCLAIMER = (
    "This is a technical research summary generated with software assistance. It is not a "
    "patentability, validity, infringement or freedom-to-operate opinion and is not legal advice."
)


def _withheld_union(stored, now):
    """Sentences withheld when the run was synthesized, plus any withheld now; each once."""
    out, seen = [], set()
    for w in [*stored, *now]:
        if (w.theme, w.text) not in seen:
            seen.add((w.theme, w.text))
            out.append(w)
    return out


def build_report(run: ResearchRun) -> dict[str, Any]:
    allowed = run.report_fact_ids()
    quotes = {fid: run.fact(fid).quote for fid in allowed}
    ref_no = {fid: i + 1 for i, fid in enumerate(allowed)}
    docs = {d.publication_number: d for d in run.documents}
    syn = run.synthesis
    plan = run.plan

    def cite(ids: list[str]) -> str:
        nums = sorted({ref_no[i] for i in ids if i in ref_no})
        return "".join(f"[F{n}]" for n in nums)

    pub_of = {fid: run.fact(fid).publication_number for fid in allowed}
    exec_sents, themes, dropped, withheld = [], [], 0, []
    if syn:
        for s in syn.executive_summary:
            if not s.fact_ids:
                exec_sents.append({"text": s.text, "cite": ""})
            else:
                kept = [i for i in s.fact_ids if i in ref_no]
                if kept:
                    exec_sents.append({"text": s.text, "cite": cite(kept)})
        for t in syn.themes:
            ids = [i for i in t.fact_ids if i in ref_no]
            if not ids:
                continue
            sents, d, held = validate_sentences(t.summary, quotes, names=pub_of, theme=t.theme)
            dropped += d
            withheld += held
            themes.append(
                {
                    "theme": t.theme,
                    "publications": t.publication_numbers,
                    "summary": [{"text": s.text, "cite": cite(s.fact_ids)} for s in sents],
                    "facts": [
                        {
                            "ref": f"F{ref_no[i]}",
                            "fact_id": i,
                            "statement": run.effective_statement(i),
                            "publication_number": run.fact(i).publication_number,
                        }
                        for i in ids
                    ],
                }
            )

    citations = []
    for fid in allowed:
        f = run.fact(fid)
        d = docs.get(f.publication_number)
        v = run.verifications[fid]
        citations.append(
            {
                "ref": f"F{ref_no[fid]}",
                "fact_id": fid,
                "publication_number": f.publication_number,
                "title": d.title if d else "",
                "passage_id": f.passage_id,
                "category": f.category.value,
                "statement": run.effective_statement(fid),
                "quote": f.quote,
                "source_url": d.source_url if d else None,
                "status": v.status.value,
                "warnings": v.warnings,
                "review": (run.reviews[fid].decision.value if fid in run.reviews else "pending"),
            }
        )

    flagged = []
    for f in run.facts:
        v = run.verifications.get(f.fact_id)
        if v and v.status != SupportStatus.supported:
            failed = [
                c.name + (f" ({c.detail})" if c.detail else "") for c in v.checks if not c.passed
            ]
            flagged.append(
                {
                    "fact_id": f.fact_id,
                    "publication_number": f.publication_number,
                    "statement": run.effective_statement(f.fact_id),
                    "status": v.status.value,
                    "failed_checks": failed,
                }
            )

    statuses: dict[str, int] = {}
    for v in run.verifications.values():
        statuses[v.status.value] = statuses.get(v.status.value, 0) + 1

    prosecution = run.kind == "prosecution"
    limitations = [
        "Coverage is limited to the Office actions, applicant remarks and claim sets that USPTO "
        "offers as text for this application. Documents offered as PDF only (often notices of "
        "allowance and examiner reference lists) were not read, and unchanged dependent claims "
        "are left out."
        if prosecution
        else "Coverage is limited to what the configured provider returned for this plan; it "
        "is not an exhaustive landscape.",
        "Facts are extracted per passage. Statements are checked against quotes "
        "deterministically (quote match, numbers, units, terms); meaning-level errors can "
        "still pass and need human review.",
        DISCLAIMER,
    ]
    if run.is_offline_fixture:
        limitations.insert(
            0,
            "OFFLINE FIXTURE: documents come from a stored corpus of real "
            "public documents with short excerpts, not from a live search.",
        )
    if run.llm_backend == "mock":
        limitations.insert(
            0, "Extraction used the deterministic mock model (rule-based), not a language model."
        )

    return {
        "kind": run.kind,
        "title": f"Prosecution history: US application {run.application_number}"
        if prosecution
        else f"Patent landscape research: {run.request.question[:90]}",
        "run_id": run.run_id,
        "approved": run.status == RunStatus.approved,
        "approved_at": run.approved_at.isoformat() if run.approved_at else None,
        "generated_at": run.updated_at.isoformat(),
        "objective": plan.objective if plan else run.request.question,
        "methodology": {
            "provider": run.provider,
            "offline_fixture": run.is_offline_fixture,
            "model": f"{run.llm_backend} / {run.llm_model}",
            "search_terms": plan.search_terms if plan else [],
            "required_terms": plan.required_terms if plan else [],
            "date_from": str(plan.date_from) if plan and plan.date_from else None,
            "date_to": str(plan.date_to) if plan and plan.date_to else None,
            "extraction_targets": plan.extraction_targets if plan else [],
            "planner_rationale": plan.rationale if plan else "",
        },
        "selection_criteria": (
            "Every Office action, applicant reply and claim set in this application's public "
            "file wrapper, in date order, fetched from the USPTO Open Data Portal. Of each claim "
            "set, independent claims and claims that paper added, amended or cancelled are read."
        )
        if prosecution
        else (
            "Keyword (BM25) match on any search term"
            + (
                f", requiring {', '.join(plan.required_terms)}"
                if plan and plan.required_terms
                else ""
            )
            + f"; up to {run.request.max_documents} documents; date filter "
            f"{run.request.date_from or 'none'} to {run.request.date_to or 'none'}."
        ),
        "executive_summary": exec_sents,
        "themes": themes,
        "documents": [
            {
                "publication_number": d.publication_number,
                "title": d.title,
                "publication_date": str(d.publication_date) if d.publication_date else None,
                "assignees": d.assignees,
                "inventors": d.inventors,
                "relevance": d.relevance,
                "source_url": d.source_url,
                "passages": len(d.passages),
                "is_fixture": d.is_fixture,
                "machine_translation": d.machine_translation,
            }
            for d in run.documents
        ],
        "comparison": syn.comparison_rows if syn else [],
        "citations": citations,
        "uncertainty": {
            "flagged_facts": flagged,
            "missing_information": syn.missing_information if syn else [],
            "conflicts": [c.model_dump(mode="json") for c in (syn.conflicts if syn else [])],
            "warnings": run.warnings,
        },
        "verification": {
            "extracted": len(run.facts),
            "by_status": statuses,
            "in_report": len(allowed),
            "summary_sentences_dropped": dropped + (syn.uncited_sentences_dropped if syn else 0),
            "summary_sentences_withheld": [
                {"theme": w.theme, "text": w.text, "cite": cite(w.fact_ids), "reasons": w.reasons}
                for w in _withheld_union(syn.withheld_sentences if syn else [], withheld)
            ],
        },
        "review": review_counts(run),
        "limitations": limitations,
    }


# ------------------------------------------------------------------ markdown


def _md_escape(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def to_markdown(run: ResearchRun) -> str:
    r = build_report(run)
    m = r["methodology"]
    out: list[str] = [f"# {r['title']}", ""]
    if not r["approved"]:
        out += ["> **DRAFT: not approved by a human reviewer.**", ""]
    else:
        out += [f"> Approved by reviewer at {r['approved_at']}.", ""]
    out += [
        f"Run `{r['run_id']}`, generated {r['generated_at']}.",
        "",
        "## 1. Research objective",
        "",
        r["objective"],
        "",
        "## 2. Search methodology",
        "",
        f"- Provider: `{m['provider']}`" + (" (OFFLINE FIXTURE)" if m["offline_fixture"] else ""),
        f"- Model: `{m['model']}`",
        f"- Search terms: {', '.join(m['search_terms'])}",
        f"- Required terms: {', '.join(m['required_terms']) or 'none'}",
        f"- Extraction targets: {', '.join(m['extraction_targets'])}",
        f"- Planner rationale: {m['planner_rationale']}",
        "",
        "## 3. Document selection criteria",
        "",
        r["selection_criteria"],
        "",
        "## 4. Research findings",
        "",
        "### Executive summary",
        "",
    ]
    out += [f"- {s['text']} {s['cite']}".rstrip() for s in r["executive_summary"]]
    for t in r["themes"]:
        out += ["", f"### {t['theme']}", ""]
        out += [f"{s['text']} {s['cite']}".rstrip() for s in t["summary"]]
        out += [""] + [
            f"- {f['statement']} ({f['publication_number']}) [{f['ref']}]" for f in t["facts"]
        ]
    if r["kind"] == "prosecution":
        facts_by_doc = {row["publication_number"]: row for row in r["comparison"]}
        out += [
            "",
            "## 5. File-wrapper documents read",
            "",
            "| Document | What it is | Date | Passages read |",
            "|---|---|---|---|",
        ]
        for d in r["documents"]:
            out.append(
                f"| {d['publication_number']} | {_md_escape(d['title'])} | "
                f"{d['publication_date'] or 'n/a'} | {d['passages'] or 'PDF only, not read'} |"
            )
        out += [
            "",
            "## 6. Verified facts per document",
            "",
            "| Document | Headings | Verified facts |",
            "|---|---|---|",
        ]
        for d in r["documents"]:
            row = facts_by_doc.get(d["publication_number"], {})
            out.append(
                f"| {d['publication_number']} | {_md_escape(', '.join(row.get('themes', [])))} | "
                f"{row.get('verified_facts', 0)} |"
            )
    else:
        out += [
            "",
            "## 5. Patent publications analysed",
            "",
            "| Publication | Title | Date | Assignee | Relevance | Passages |",
            "|---|---|---|---|---|---|",
        ]
        for d in r["documents"]:
            out.append(
                f"| {d['publication_number']} | {_md_escape(d['title'])} | "
                f"{d['publication_date'] or 'n/a'} | {_md_escape('; '.join(d['assignees']))} | "
                f"{d['relevance'] if d['relevance'] is not None else ''} | {d['passages']} |"
            )
        out += [
            "",
            "## 6. Source-backed technical comparison",
            "",
            "| Publication | Themes | Materials | Conditions | Performance | Verified facts |",
            "|---|---|---|---|---|---|",
        ]
        for row in r["comparison"]:
            out.append(
                f"| {row['publication_number']} | {_md_escape(', '.join(row['themes']))} | "
                f"{_md_escape('; '.join(row['materials'] + row['compositions']))} | "
                f"{_md_escape('; '.join(row['conditions']))} | "
                f"{_md_escape('; '.join(row['performance']))} | {row['verified_facts']} |"
            )
    out += ["", "## 7. Citations", ""]
    for c in r["citations"]:
        src = f" <{c['source_url']}>" if c["source_url"] else ""
        out.append(
            f"- **[{c['ref']}]** {c['publication_number']}, passage `{c['passage_id']}`"
            f'{src}: "{c["quote"]}" (review: {c["review"]})'
        )
    u = r["uncertainty"]
    out += ["", "## 8. Uncertainty flags", ""]
    out += [f"- Warning: {w}" for w in u["warnings"]]
    out += [f"- Missing: {x}" for x in u["missing_information"]]
    out += [
        f"- Possible conflict in {c['publication_number']}: {c['detail']}" for c in u["conflicts"]
    ]
    if u["flagged_facts"]:
        out += ["", "Statements excluded because verification did not support them:", ""]
        out += [
            f"- `{x['status']}` {x['publication_number']}: {x['statement']} "
            f"({'; '.join(x['failed_checks'])})"
            for x in u["flagged_facts"]
        ]
    v = r["verification"]
    out += [
        "",
        "## 9. Verification results",
        "",
        f"- Extracted statements: {v['extracted']}",
        "- By status: " + ", ".join(f"{k} {n}" for k, n in sorted(v["by_status"].items())),
        f"- Included in this report: {v['in_report']}",
        f"- Summary sentences dropped for missing or invalid citations: "
        f"{v['summary_sentences_dropped']}",
        f"- Summary sentences withheld because a cited quote does not say it: "
        f"{len(v['summary_sentences_withheld'])}",
    ]
    for w in v["summary_sentences_withheld"]:
        out.append(
            f"  - WITHHELD ({_md_escape(w['theme'])}): {_md_escape(w['text'])} {w['cite']}"
            f" — {_md_escape('; '.join(w['reasons']))}"
        )
    out += [
        "",
        "## 10. Limitations and human-review status",
        "",
    ]
    out += [f"- {x}" for x in r["limitations"]]
    rv = r["review"]
    out += [
        f"- Review: {rv['accepted']} accepted, {rv['edited']} edited, {rv['excluded']} "
        f"excluded, {rv['pending']} not individually reviewed. Status: "
        f"{'APPROVED' if r['approved'] else 'DRAFT'}.",
        "",
    ]
    return "\n".join(out)


# ------------------------------------------------------------------ html

_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;max-width:980px;margin:2rem auto;
padding:0 1rem;color:#1d2433;line-height:1.5}h1{font-size:1.6rem}h2{border-bottom:1px solid
#dde3ec;padding-bottom:.3rem;margin-top:2rem}table{border-collapse:collapse;width:100%;
font-size:.9rem}th,td{border:1px solid #dde3ec;padding:.35rem .5rem;text-align:left;
vertical-align:top}th{background:#f3f6fa}.draft{background:#fff4e5;border:1px solid #f0b46a;
padding:.6rem}.ok{background:#eaf7ee;border:1px solid #8cc9a0;padding:.6rem}.ref{font-weight:600;
color:#2457c5}.quote{font-family:ui-monospace,monospace;font-size:.85rem;background:#f7f8fa}
.flag{color:#a33}
"""


def to_html(run: ResearchRun) -> str:
    r = build_report(run)
    e = html.escape
    m = r["methodology"]
    parts = [
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{e(r['title'])}"
        f"</title><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<style>{_CSS}</style></head><body><h1>{e(r['title'])}</h1>"
    ]
    parts.append(
        f"<p class='ok'>Approved at {e(r['approved_at'])}</p>"
        if r["approved"]
        else "<p class='draft'><b>DRAFT</b>: not approved by a human reviewer.</p>"
    )
    parts.append(f"<p>Run <code>{e(r['run_id'])}</code>. {e(DISCLAIMER)}</p>")
    parts.append(f"<h2>1. Research objective</h2><p>{e(r['objective'])}</p>")
    parts.append(
        "<h2>2. Search methodology</h2><ul>"
        f"<li>Provider: <code>{e(m['provider'])}</code>"
        f"{' (OFFLINE FIXTURE)' if m['offline_fixture'] else ''}</li>"
        f"<li>Model: <code>{e(m['model'])}</code></li>"
        f"<li>Search terms: {e(', '.join(m['search_terms']))}</li>"
        f"<li>Required terms: {e(', '.join(m['required_terms']) or 'none')}</li></ul>"
    )
    parts.append(f"<h2>3. Document selection criteria</h2><p>{e(r['selection_criteria'])}</p>")
    parts.append(
        "<h2>4. Research findings</h2><ul>"
        + "".join(
            f"<li>{e(s['text'])} <span class='ref'>{e(s['cite'])}</span></li>"
            for s in r["executive_summary"]
        )
        + "</ul>"
    )
    for t in r["themes"]:
        parts.append(f"<h3>{e(t['theme'])}</h3>")
        parts += [
            f"<p>{e(s['text'])} <span class='ref'>{e(s['cite'])}</span></p>" for s in t["summary"]
        ]
        parts.append(
            "<ul>"
            + "".join(
                f"<li>{e(f['statement'])} ({e(f['publication_number'])}) "
                f"<a class='ref' href='#{e(f['ref'])}'>[{e(f['ref'])}]</a></li>"
                for f in t["facts"]
            )
            + "</ul>"
        )
    prosecution = r["kind"] == "prosecution"
    parts.append(
        "<h2>5. File-wrapper documents read</h2><table><tr><th>Document</th>"
        "<th>What it is</th><th>Date</th><th>Applicant</th><th>Passages read</th></tr>"
        if prosecution
        else "<h2>5. Patent publications analysed</h2><table><tr><th>Publication</th>"
        "<th>Title</th><th>Date</th><th>Assignee</th><th>Relevance</th></tr>"
    )
    for d in r["documents"]:
        link = (
            f"<a href='{e(d['source_url'])}'>{e(d['publication_number'])}</a>"
            if d["source_url"]
            else e(d["publication_number"])
        )
        parts.append(
            f"<tr><td>{link}</td><td>{e(d['title'])}</td>"
            f"<td>{e(d['publication_date'] or 'n/a')}</td>"
            f"<td>{e('; '.join(d['assignees']))}</td><td>"
            + (
                str(d["passages"] or "PDF only, not read")
                if prosecution
                else str(d["relevance"] or "")
            )
            + "</td></tr>"
        )
    parts.append(
        "</table><h2>6. Verified facts per document</h2><table><tr>"
        "<th>Document</th><th>Headings</th><th>Verified facts</th></tr>"
        if prosecution
        else "</table><h2>6. Source-backed technical comparison</h2><table><tr>"
        "<th>Publication</th><th>Themes</th><th>Materials</th><th>Conditions</th>"
        "<th>Performance</th></tr>"
    )
    for row in r["comparison"]:
        if prosecution:
            parts.append(
                f"<tr><td>{e(row['publication_number'])}</td>"
                f"<td>{e(', '.join(row['themes']))}</td><td>{row['verified_facts']}</td></tr>"
            )
            continue
        parts.append(
            f"<tr><td>{e(row['publication_number'])}</td>"
            f"<td>{e(', '.join(row['themes']))}</td>"
            f"<td>{e('; '.join(row['materials'] + row['compositions']))}</td>"
            f"<td>{e('; '.join(row['conditions']))}</td>"
            f"<td>{e('; '.join(row['performance']))}</td></tr>"
        )
    parts.append("</table><h2>7. Citations</h2><ol>")
    for c in r["citations"]:
        parts.append(
            f"<li id='{e(c['ref'])}'><span class='ref'>[{e(c['ref'])}]</span> "
            f"{e(c['publication_number'])}, passage <code>{e(c['passage_id'])}</code>: "
            f"<span class='quote'>&ldquo;{e(c['quote'])}&rdquo;</span></li>"
        )
    u = r["uncertainty"]
    parts.append(
        "</ol><h2>8. Uncertainty flags</h2><ul>"
        + "".join(f"<li>{e(w)}</li>" for w in u["warnings"] + u["missing_information"])
        + "".join(f"<li>Possible conflict: {e(c['detail'])}</li>" for c in u["conflicts"])
        + "".join(
            f"<li class='flag'>{e(x['status'])}: {e(x['publication_number'])}: "
            f"{e(x['statement'])}</li>"
            for x in u["flagged_facts"]
        )
        + "</ul>"
    )
    v = r["verification"]
    parts.append(
        f"<h2>9. Verification results</h2><p>{v['extracted']} extracted; "
        + e(", ".join(f"{k} {n}" for k, n in sorted(v["by_status"].items())))
        + f"; {v['in_report']} in report.</p>"
        + f"<p>Summary sentences withheld because a cited quote does not say it: "
        f"{len(v['summary_sentences_withheld'])}</p>"
        + (
            '<ul class="withheld">'
            + "".join(
                f"<li><strong>WITHHELD</strong> ({e(w['theme'])}): <del>{e(w['text'])}</del> "
                f"{e(w['cite'])} — {e('; '.join(w['reasons']))}</li>"
                for w in v["summary_sentences_withheld"]
            )
            + "</ul>"
            if v["summary_sentences_withheld"]
            else ""
        )
    )
    rv = r["review"]
    parts.append(
        "<h2>10. Limitations and human-review status</h2><ul>"
        + "".join(f"<li>{e(x)}</li>" for x in r["limitations"])
        + f"<li>Review: {rv['accepted']} accepted, {rv['edited']} edited, "
        f"{rv['excluded']} excluded, {rv['pending']} not individually reviewed.</li>"
        "</ul></body></html>"
    )
    return "".join(parts)


# ------------------------------------------------------------------ csv / json


def facts_csv(run: ResearchRun) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "fact_id",
            "publication_number",
            "passage_id",
            "category",
            "statement",
            "quote",
            "status",
            "review",
            "in_report",
            "warnings",
        ]
    )
    allowed = set(run.report_fact_ids())
    for f in run.facts:
        v = run.verifications.get(f.fact_id)
        r = run.reviews.get(f.fact_id)
        w.writerow(
            [
                f.fact_id,
                f.publication_number,
                f.passage_id,
                f.category.value,
                run.effective_statement(f.fact_id),
                f.quote,
                v.status.value if v else "",
                r.decision.value if r else "pending",
                f.fact_id in allowed,
                " | ".join(v.warnings) if v else "",
            ]
        )
    return buf.getvalue()


def documents_csv(run: ResearchRun) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "publication_number",
            "title",
            "publication_date",
            "assignees",
            "inventors",
            "relevance",
            "passages",
            "source_url",
            "is_fixture",
        ]
    )
    for d in run.documents:
        w.writerow(
            [
                d.publication_number,
                d.title,
                d.publication_date or "",
                "; ".join(d.assignees),
                "; ".join(d.inventors),
                d.relevance,
                len(d.passages),
                d.source_url or "",
                d.is_fixture,
            ]
        )
    return buf.getvalue()


def to_json(run: ResearchRun) -> str:
    return json.dumps(build_report(run), indent=2, ensure_ascii=False, default=str)


EXPORTERS = {
    "md": ("text/markdown", to_markdown),
    "html": ("text/html", to_html),
    "json": ("application/json", to_json),
    "csv": ("text/csv", facts_csv),
    "documents.csv": ("text/csv", documents_csv),
}
