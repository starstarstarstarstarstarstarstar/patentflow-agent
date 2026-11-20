"""PatentFlow Agent - Streamlit UI.

Talks only to the FastAPI backend (PATENTFLOW_API_URL, default http://127.0.0.1:8000).

    patentflow serve          # terminal 1
    patentflow ui             # terminal 2, then open http://localhost:8501
"""

from __future__ import annotations

import os
import time
from collections import Counter

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st

API = os.environ.get("PATENTFLOW_API_URL", "http://127.0.0.1:8000").rstrip("/")
STATUS_COLORS = {
    "supported": "#2e7d32",
    "partial": "#f9a825",
    "unsupported": "#c62828",
    "invalid_citation": "#6a1b9a",
}
DONE = {"awaiting_review", "approved", "failed"}

st.set_page_config(page_title="PatentFlow Agent", layout="wide")


def api(method: str, path: str, **kw):
    try:
        r = httpx.request(method, f"{API}{path}", timeout=kw.pop("timeout", 30), **kw)
    except httpx.HTTPError as e:
        st.error(
            f"Cannot reach the PatentFlow API at {API}: {e}. Start it with `patentflow serve`."
        )
        st.stop()
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:300]
        st.error(f"API error {r.status_code}: {detail}")
        return None
    return r


def load_run(run_id: str) -> dict | None:
    r = api("GET", f"/runs/{run_id}")
    return r.json() if r else None


# ------------------------------------------------------------------ sidebar
st.sidebar.title("PatentFlow Agent")
st.sidebar.caption("Evidence-backed patent landscape research. Not legal advice.")
health = api("GET", "/health")
if health:
    h = health.json()
    st.sidebar.write(
        f"API {h['version']} - provider `{h['provider']}`, model "
        f"`{h['llm_backend']}` / `{h['llm_model']}`"
    )

runs_resp = api("GET", "/runs", params={"limit": 50})
runs = runs_resp.json() if runs_resp else []
labels = {
    r["run_id"]: f"{r['created_at'][:16]} - {r['question'][:50]} ({r['status']})" for r in runs
}
current = st.session_state.get("run_id")
options = list(labels)
if current and current not in options:
    options.insert(0, current)
if options:
    picked = st.sidebar.selectbox(
        "Run",
        options,
        index=options.index(current) if current in options else 0,
        format_func=lambda k: labels.get(k, k),
    )
    st.session_state["run_id"] = picked

tabs = st.tabs(["Research", "Results", "Analysis", "Verification & review", "Report & export"])

# ------------------------------------------------------------------ research
with tabs[0]:
    st.header("New research question")
    prov_resp = api("GET", "/providers")
    providers = prov_resp.json() if prov_resp else {}
    with st.form("new_run"):
        question = st.text_area(
            "Question",
            "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?",
            height=90,
        )
        c1, c2, c3 = st.columns(3)
        provider_names = [k for k, v in providers.items() if v.get("available")] or ["offline"]
        provider = c1.selectbox("Data source", provider_names)
        backend = c2.selectbox(
            "Model backend",
            ["mock", "openai_compatible"],
            help="mock is deterministic and offline; openai_compatible uses "
            "LM Studio or any OpenAI-compatible server",
        )
        model = c3.text_input("Model id (optional)", "")
        c4, c5, c6 = st.columns(3)
        max_docs = c4.number_input("Max documents", 1, 100, 15)
        date_from = c5.date_input("Published from", value=None)
        date_to = c6.date_input("Published to", value=None)
        submitted = st.form_submit_button("Run research")
    if provider in providers:
        desc = providers[provider]
        if desc.get("is_offline_fixture"):
            st.warning(
                "The offline data source is a small fixture of real patent excerpts. "
                "It is for demonstration, not a live search."
            )
        if not desc.get("provides_text", True):
            st.info(
                "This data source returns metadata only; facts need full text from the "
                "bulk XML index."
            )
    if submitted:
        body = {
            "question": question,
            "max_documents": int(max_docs),
            "provider": provider,
            "llm_backend": backend,
            "llm_model": model or None,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
        }
        r = api("POST", "/runs", json=body)
        if r:
            run_id = r.json()["run_id"]
            st.session_state["run_id"] = run_id
            bar = st.progress(0.0, text="planning")
            order = ["planning", "retrieving", "extracting", "verifying", "synthesizing"]
            for _ in range(1800):
                run = load_run(run_id)
                if not run:
                    break
                s = run["status"]
                bar.progress((order.index(s) + 1) / (len(order) + 1) if s in order else 1.0, text=s)
                if s in DONE:
                    break
                time.sleep(1)
            if run and run["status"] == "failed":
                st.error(
                    f"Run failed: {run.get('error')}. You can resume it from the "
                    "Results tab after fixing the cause."
                )
            else:
                st.success("Done. Review the facts before approving the report.")
            st.rerun()

run_id = st.session_state.get("run_id")
run = load_run(run_id) if run_id else None

# ------------------------------------------------------------------ results
with tabs[1]:
    if not run:
        st.info("Start a run on the Research tab.")
    else:
        st.header(run["request"]["question"])
        st.write(
            f"Status **{run['status']}**, provider `{run['provider']}`, model "
            f"`{run['llm_backend']}` / `{run['llm_model']}`"
        )
        if run.get("error"):
            st.error(run["error"])
            if st.button("Resume run"):
                api("POST", f"/runs/{run_id}/resume", timeout=600)
                st.rerun()
        warnings = run["warnings"]
        if len(warnings) <= 2:
            for w in warnings:
                st.warning(w)
        else:  # a long list must not push the documents off the screen
            with st.expander(f"{len(warnings)} warnings (relevance checks, dropped facts)"):
                for w in warnings:
                    st.warning(w)
        b = run["budget"]
        c = st.columns(4)
        c[0].metric("Documents", len(run["documents"]))
        c[1].metric("Facts", len(run["facts"]))
        c[2].metric("Model calls", b["llm_calls"])
        c[3].metric("Steps", b["steps"])
        rows = [
            {
                "publication": d["publication_number"],
                "title": d["title"],
                "published": d.get("publication_date"),
                "assignees": ", ".join(d["assignees"]),
                "passages": len(d["passages"]),
                "relevance": d.get("relevance"),
                "source": d.get("source_url"),
            }
            for d in run["documents"]
        ]
        if rows:
            st.dataframe(
                pd.DataFrame(rows),
                width="stretch",
                hide_index=True,
                column_config={"source": st.column_config.LinkColumn("source")},
            )
        with st.expander("Plan"):
            st.json(run.get("plan") or {})
        with st.expander("Stage log"):
            ev = api("GET", f"/runs/{run_id}/events")
            if ev:
                st.dataframe(pd.DataFrame(ev.json()), width="stretch", hide_index=True)

# ------------------------------------------------------------------ analysis
with tabs[2]:
    if not run or not run["documents"]:
        st.info("No documents yet.")
    else:
        docs = run["documents"]
        years = Counter((d.get("publication_date") or "")[:4] or "unknown" for d in docs)
        assignees = Counter(a for d in docs for a in (d["assignees"] or ["(none listed)"]))
        cats = Counter(f["category"] for f in run["facts"])
        stats = Counter(v["status"] for v in run["verifications"].values())
        c1, c2 = st.columns(2)
        c1.plotly_chart(
            px.bar(
                x=list(years),
                y=list(years.values()),
                labels={"x": "Publication year", "y": "Documents"},
                title="Documents by publication year",
            ).update_xaxes(type="category"),  # years are labels, not a number line
            width="stretch",
        )
        top = assignees.most_common(12)
        c2.plotly_chart(
            px.bar(
                x=[n for _, n in top],
                y=[a for a, _ in top],
                orientation="h",
                labels={"x": "Documents", "y": ""},
                title="Assignees (as listed)",
            ),
            width="stretch",
        )
        c3, c4 = st.columns(2)
        c3.plotly_chart(
            px.bar(
                x=list(cats),
                y=list(cats.values()),
                labels={"x": "Category", "y": "Facts"},
                title="Extracted facts by category",
            ),
            width="stretch",
        )
        c4.plotly_chart(
            px.pie(
                names=list(stats),
                values=list(stats.values()),
                color=list(stats),
                color_discrete_map=STATUS_COLORS,
                title="Verification status",
            ),
            width="stretch",
        )
        syn = run.get("synthesis") or {}
        if syn.get("comparison_rows"):
            st.subheader("Comparison")
            st.dataframe(pd.DataFrame(syn["comparison_rows"]), width="stretch", hide_index=True)
        st.caption("Counts describe the retrieved set only, not the whole patent landscape.")

# ------------------------------------------------------------------ review
with tabs[3]:
    if not run or not run["facts"]:
        st.info("No facts yet.")
    else:
        editable = run["status"] == "awaiting_review"
        if not editable:
            st.info(f"Run is {run['status']}; reviews are locked.")
        filt = st.multiselect(
            "Show verification status", list(STATUS_COLORS), default=list(STATUS_COLORS)
        )
        reviews = run.get("reviews", {})
        docs = {d["publication_number"]: d for d in run["documents"]}
        for f in run["facts"]:
            v = run["verifications"].get(f["fact_id"], {})
            if v.get("status") not in filt:
                continue
            r = reviews.get(f["fact_id"], {})
            decision = r.get("decision", "pending")
            stmt = r.get("edited_statement") or f["statement"]
            head = f"[{v.get('status')}] [{decision}] {f['publication_number']}: {stmt[:90]}"
            with st.expander(head):
                st.markdown(f"**Statement:** {stmt}")
                st.markdown(f"**Quote:** “{f['quote']}”")
                d = docs.get(f["publication_number"], {})
                p = next(
                    (p for p in d.get("passages", []) if p["passage_id"] == f["passage_id"]), None
                )
                st.caption(
                    f"Passage {f['passage_id']} ({p['section'] if p else 'missing'})"
                    + (f" - {d.get('source_url')}" if d.get("source_url") else "")
                )
                if p:
                    st.text(p["text"][:1500])
                for chk in v.get("checks", []):
                    st.write(
                        ("✅ " if chk["passed"] else "❌ ") + f"{chk['name']}: {chk['detail']}"
                    )
                for w in v.get("warnings", []):
                    st.caption(f"⚠ {w}")
                if editable:
                    key = f["fact_id"]
                    new_stmt = st.text_input("Edited statement", stmt, key=f"e_{key}")
                    note = st.text_input("Note", r.get("note") or "", key=f"n_{key}")
                    b1, b2, b3 = st.columns(3)
                    for col, dec in ((b1, "accepted"), (b2, "excluded"), (b3, "edited")):
                        if col.button(dec.capitalize(), key=f"{dec}_{key}"):
                            res = api(
                                "POST",
                                f"/runs/{run_id}/facts/{key}/review",
                                json={
                                    "decision": dec,
                                    "note": note or None,
                                    "edited_statement": new_stmt if dec == "edited" else None,
                                },
                            )
                            if res:
                                out = res.json()
                                st.success(
                                    f"Saved. Re-verified as "
                                    f"{out['verification']['status']}; in report: "
                                    f"{out['in_report']}"
                                )
                                st.rerun()

# ------------------------------------------------------------------ report
with tabs[4]:
    if not run:
        st.info("No run selected.")
    else:
        if run["status"] == "awaiting_review":
            n_pending = sum(
                1
                for f in run["facts"]
                if run.get("reviews", {}).get(f["fact_id"], {}).get("decision", "pending")
                == "pending"
            )
            st.warning(f"Draft. {n_pending} fact(s) not yet reviewed.")
            strict = st.checkbox("Require every fact to be reviewed before approval")
            if st.button("Approve report"):
                if api(
                    "POST",
                    f"/runs/{run_id}/approve",
                    json={"require_all_reviewed": strict},
                    timeout=600,
                ):
                    st.rerun()
        md = api("GET", f"/runs/{run_id}/export/md")
        if md:
            st.markdown(md.text)
        st.subheader("Download")
        cols = st.columns(5)
        for col, fmt in zip(cols, ["md", "html", "json", "csv", "documents.csv"]):
            res = api("GET", f"/runs/{run_id}/export/{fmt}")
            if res:
                col.download_button(
                    fmt,
                    res.content,
                    file_name=f"patentflow_{run_id}.{fmt.replace('.csv', '')}"
                    + (".csv" if fmt == "documents.csv" else ""),
                    mime=res.headers.get("content-type", "text/plain"),
                )
