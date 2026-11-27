"""Command line interface.

patentflow run "What anode materials ... sodium-ion?" --out var/reports
patentflow prosecution 19049395 --out var/reports   # one application's examination record
patentflow review RUN_ID                       # list facts awaiting review
patentflow review RUN_ID F_abc123 exclude --note "background art"
patentflow approve RUN_ID
patentflow export RUN_ID --out var/reports
patentflow serve | ui | eval | providers | models
patentflow pgpub-list --from 2026-10-01 --to 2026-10-31
patentflow pgpub-download --from 2026-10-01 --to 2026-10-31 --max-files 1
patentflow ingest-bulk var/bulk/ipa261029.zip --keep "sodium|Na-ion"
patentflow inspect-bulk var/bulk/ipa261029.zip --limit 3
patentflow art-harvest --from 2020-01-01 --to 2025-12-31     # build the art-search index
patentflow art-search "MXene membrane vacuum filtered" --cpc C02F --before 2023-08-29 -k 20
patentflow cites "US 2019/0344222" [--forward]             # citation trail (patent or DOI)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

from patentflow.config import get_settings
from patentflow.logging_setup import setup_logging
from patentflow.reports.render import EXPORTERS
from patentflow.schemas import ResearchRequest, ReviewDecision, RunStatus


def _service():
    from patentflow.service import PatentFlowService

    return PatentFlowService(get_settings())


def _write_exports(run, out: Path, formats: list[str]) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for fmt in formats:
        if fmt not in EXPORTERS:
            raise SystemExit(f"unknown format {fmt!r}; choose from {', '.join(EXPORTERS)}")
        _, fn = EXPORTERS[fmt]
        ext = fmt.split(".")[-1]
        suffix = "_documents" if fmt == "documents.csv" else ""
        p = out / f"patentflow_{run.run_id}{suffix}.{ext}"
        p.write_text(fn(run), encoding="utf-8")
        paths.append(p)
    return paths


def cmd_run(a: argparse.Namespace) -> int:
    s = _service()
    req = ResearchRequest(
        question=a.question,
        max_documents=a.max_documents,
        date_from=a.date_from,
        date_to=a.date_to,
        provider=a.provider,
        llm_backend=a.llm,
        llm_model=a.model,
    )
    run = s.research(req)
    print(f"run {run.run_id}: {run.status.value}")
    for w in run.warnings[:12]:
        print(f"  warning: {w}")
    if run.status == RunStatus.failed:
        print(f"  error: {run.error}", file=sys.stderr)
        return 2
    counts: dict[str, int] = {}
    for v in run.verifications.values():
        counts[v.status.value] = counts.get(v.status.value, 0) + 1
    print(f"  documents: {len(run.documents)}  facts: {len(run.facts)}  verification: {counts}")
    print(f"  model calls: {run.budget.llm_calls}  steps: {run.budget.steps}")
    if a.out:
        for p in _write_exports(run, Path(a.out), a.formats.split(",")):
            print(f"  wrote {p}")
    print("Report is a DRAFT until reviewed: patentflow review", run.run_id)
    return 0


def cmd_prosecution(a: argparse.Namespace) -> int:
    from patentflow.prosecution.run import run_prosecution
    from patentflow.providers.http import ProviderError

    s = _service()
    try:
        run = run_prosecution(
            s.settings, s.store, s.llm(a.llm, a.model), a.application_number, question=a.question
        )
    except (ProviderError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"run {run.run_id}: {run.status.value}")
    for w in run.warnings[:12]:
        print(f"  warning: {w}")
    if run.status == RunStatus.failed:
        print(f"  error: {run.error}", file=sys.stderr)
        return 2
    counts: dict[str, int] = {}
    for v in run.verifications.values():
        counts[v.status.value] = counts.get(v.status.value, 0) + 1
    with_text = sum(1 for d in run.documents if d.passages)
    print(
        f"  file-wrapper documents: {len(run.documents)} ({with_text} with text)  "
        f"facts: {len(run.facts)}  verification: {counts}"
    )
    print(f"  model calls: {run.budget.llm_calls}")
    if a.out:
        for p in _write_exports(run, Path(a.out), a.formats.split(",")):
            print(f"  wrote {p}")
    print("Report is a DRAFT until reviewed: patentflow review", run.run_id)
    return 0


def cmd_resume(a: argparse.Namespace) -> int:
    run = _service().execute(a.run_id)
    print(f"run {run.run_id}: {run.status.value}" + (f" ({run.error})" if run.error else ""))
    return 0 if run.status != RunStatus.failed else 2


def cmd_review(a: argparse.Namespace) -> int:
    s = _service()
    run = s.store.get(a.run_id)
    if run is None:
        raise SystemExit(f"run {a.run_id} not found")
    if not a.fact_id:
        for f in run.facts:
            v = run.verifications.get(f.fact_id)
            r = run.reviews.get(f.fact_id)
            status = v.status.value if v else "?"
            decision = r.decision.value if r else "pending"
            print(
                f"{f.fact_id}  {status:<17} {decision:<9} {f.publication_number:<16} "
                f"{run.effective_statement(f.fact_id)[:80]}"
            )
            if a.verbose:
                print(f"    quote: {f.quote[:200]!r}")
                for c in v.checks if v else []:
                    print(f"    {'ok ' if c.passed else 'BAD'} {c.name}: {c.detail}")
        return 0
    if not a.decision:
        raise SystemExit("give a decision: accepted, excluded or edited")
    run = s.review(a.run_id, a.fact_id, ReviewDecision(a.decision), a.statement, a.note)
    v = run.verifications[a.fact_id]
    print(
        f"{a.fact_id}: {a.decision}; verification {v.status.value}; "
        f"in report: {a.fact_id in run.report_fact_ids()}"
    )
    return 0


def cmd_approve(a: argparse.Namespace) -> int:
    run = _service().approve(a.run_id, require_all_reviewed=a.require_all_reviewed)
    print(f"run {run.run_id}: {run.status.value} at {run.approved_at}")
    if a.out:
        for p in _write_exports(run, Path(a.out), a.formats.split(",")):
            print(f"  wrote {p}")
    return 0


def cmd_export(a: argparse.Namespace) -> int:
    run = _service().store.get(a.run_id)
    if run is None:
        raise SystemExit(f"run {a.run_id} not found")
    for p in _write_exports(run, Path(a.out), a.formats.split(",")):
        print(f"wrote {p}")
    return 0


def cmd_runs(a: argparse.Namespace) -> int:
    for r in _service().store.list(a.limit):
        print(f"{r['run_id']}  {r['status']:<15} {r['created_at'][:19]}  {r['question'][:70]}")
    return 0


def cmd_providers(a: argparse.Namespace) -> int:
    from patentflow.providers import PROVIDERS, ProviderError

    s = _service()
    for name in PROVIDERS:
        try:
            print(name, json.dumps(s.provider(name).describe(), default=str))
        except ProviderError as e:
            print(name, "unavailable:", e)
    return 0


def cmd_models(a: argparse.Namespace) -> int:
    from patentflow.llm.openai_compat import OpenAICompatibleClient

    c = _service().llm("openai_compatible")
    assert isinstance(c, OpenAICompatibleClient)
    try:
        for m in c.list_models():
            print(m)
    except Exception as e:  # noqa: BLE001
        print(f"cannot reach {get_settings().llm_base_url}: {e}", file=sys.stderr)
        return 2
    return 0


def cmd_serve(a: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("patentflow.api.main:app", host=a.host, port=a.port, reload=a.reload)
    return 0


def cmd_ui(a: argparse.Namespace) -> int:
    app = Path(__file__).resolve().parents[2] / "ui" / "streamlit_app.py"
    return subprocess.call(
        [sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(a.port)]
    )


def cmd_eval(a: argparse.Namespace) -> int:
    from patentflow.evaluation.metrics import main as eval_main

    return eval_main(
        ["--dataset", a.dataset]
        + (["--json"] if a.json else [])
        + (["--min-precision", str(a.min_precision)] if a.min_precision else [])
    )


def _downloader():
    from patentflow.providers.pgpub_download import OdpKeyError, PgpubDownloader

    s = get_settings()
    key = s.uspto_odp_api_key.get_secret_value() if s.uspto_odp_api_key else ""
    try:
        return PgpubDownloader(
            base_url=s.uspto_odp_base_url,
            api_key=key,
            cache_dir=s.bulk_xml_dir,
            product=s.pgpub_product,
        )
    except OdpKeyError as e:
        raise SystemExit(str(e)) from e


def cmd_pgpub_list(a: argparse.Namespace) -> int:
    from patentflow.providers.pgpub_download import OdpKeyError

    d = _downloader()
    try:
        files, _ = d.list_files(a.date_from, a.date_to)
    except OdpKeyError as e:
        raise SystemExit(str(e)) from e
    for f in files:
        print(f"{f['fileName']}  {f.get('fileSize') or '?'} bytes  {f.get('fileDate') or ''}")
    print(f"{len(files)} file(s)")
    return 0


def cmd_pgpub_download(a: argparse.Namespace) -> int:
    from patentflow.providers.pgpub_download import OdpKeyError

    d = _downloader()
    try:
        if a.file:
            paths = [d.download(a.file)]
        else:
            paths = d.fetch_range(a.date_from, a.date_to, a.max_files)
    except OdpKeyError as e:
        raise SystemExit(str(e)) from e
    for p in paths:
        print(f"saved {p}")
    if a.ingest and paths:
        from patentflow.providers.uspto_bulk import UsptoBulkXmlProvider

        n = UsptoBulkXmlProvider(get_settings().bulk_index_path).ingest(paths, keep=a.keep)
        print(f"indexed {n} document(s) into {get_settings().bulk_index_path}")
    return 0


def cmd_ingest_bulk(a: argparse.Namespace) -> int:
    from patentflow.providers.uspto_bulk import UsptoBulkXmlProvider

    index = Path(a.index) if a.index else get_settings().bulk_index_path
    provider = UsptoBulkXmlProvider(index, compact=a.compact)
    n = provider.ingest([Path(p) for p in a.paths], keep=a.keep)
    print(f"indexed {n} document(s) into {index}")
    return 0


def cmd_inspect_bulk(a: argparse.Namespace) -> int:
    from patentflow.providers.uspto_bulk import iter_bulk_file

    for i, doc in enumerate(iter_bulk_file(Path(a.path))):
        if i >= a.limit:
            break
        sections: dict[str, int] = {}
        for p in doc.passages:
            sections[p.section] = sections.get(p.section, 0) + 1
        print(f"{doc.publication_number}  {doc.publication_date}  {doc.title[:70]}")
        print(f"    assignees={doc.assignees[:3]} cpc={doc.cpc[:4]} passages={sections}")
    return 0


def _odp_key() -> str:
    s = get_settings()
    return s.uspto_odp_api_key.get_secret_value() if s.uspto_odp_api_key else ""


def cmd_art_harvest(a: argparse.Namespace) -> int:
    from patentflow.artsearch.harvest import default_work_dir, harvest

    key = _odp_key()
    if not key:
        raise SystemExit("set USPTO_ODP_API_KEY")
    work = Path(a.work) if a.work else default_work_dir()
    harvest(
        index=Path(a.index) if a.index else work / "art.sqlite3",
        work=work,
        products=[x.strip().upper() for x in a.products.split(",") if x.strip()],
        date_from=a.date_from,
        date_to=a.date_to,
        base_url=get_settings().uspto_odp_base_url,
        api_key=key,
        workers=a.workers,
        max_weeks=a.max_weeks,
        min_free_gb=a.min_free_gb,
    )
    return 0


def _art_paths(a: argparse.Namespace) -> tuple[Path, Path]:
    from patentflow.artsearch.harvest import default_work_dir

    work = Path(getattr(a, "work", None) or default_work_dir())
    index = Path(a.index) if getattr(a, "index", None) else work / "art.sqlite3"
    return index, work / "vec"


def cmd_art_search(a: argparse.Namespace) -> int:
    from patentflow.artsearch.search import art_search, format_results
    from patentflow.artsearch.store import ArtStore

    index, vec = _art_paths(a)
    if not index.exists():
        raise SystemExit(f"no art index at {index}: run `patentflow art-harvest` first")
    store = ArtStore(index, readonly=True)
    cpc = [c for x in (a.cpc or []) for c in x.split(",") if c.strip()]
    mode = a.mode
    if mode == "hybrid_if_built":
        from patentflow.artsearch.vectors import VectorIndex

        mode = "hybrid" if VectorIndex.available(vec) else "fts"
    try:
        res = art_search(
            store,
            a.query,
            mode=mode,
            cpc=cpc or None,
            before=a.before.isoformat() if a.before else None,
            after=a.after.isoformat() if a.after else None,
            k=a.k,
            vec_dir=vec,
        )
    except RuntimeError as e:
        raise SystemExit(str(e)) from e
    if a.json:
        print(
            json.dumps(
                [
                    {
                        "rank": r.rank,
                        "pub_no": r.pub_no,
                        "type": r.doc_type,
                        "date": r.pub_date,
                        "title": r.title,
                        "ranks": r.ranks,
                        "paragraphs": [
                            {"pinpoint": p.pinpoint, "text": p.text, "via": p.via} for p in r.paras
                        ],
                    }
                    for r in res
                ],
                indent=1,
            )
        )
    else:
        print(format_results(res, a.query, full=a.full) if res else "no hits")
    return 0


def cmd_cites(a: argparse.Namespace) -> int:
    from patentflow.artsearch.openalex import OpenAlex, looks_like_doi

    target = a.target.strip()
    if looks_like_doi(target) or a.title:
        oa = OpenAlex()
        try:
            got = oa.work(target)
            if not got:
                raise SystemExit(f"OpenAlex has no work for {target!r}")
            w, raw = got
            print(f"{w.line()}\nOpenAlex {w.openalex_id}, cited by {w.cited_by_count}")
            if a.forward:
                n, works = oa.cited_by(w.openalex_id, limit=a.limit)
                print(f"\nCITED BY: {n} work(s); top {len(works)} by citation count")
                for x in works:
                    print("  " + x.line())
            else:
                refs = oa.references(raw)
                print(f"\nREFERENCES: {len(refs)} work(s) with OpenAlex records")
                for x in refs:
                    print("  " + x.line())
        finally:
            oa.close()
        return 0

    from patentflow.artsearch.cites import format_trail, trail
    from patentflow.artsearch.store import ArtStore

    index, _ = _art_paths(a)
    if not index.exists():
        raise SystemExit(f"no art index at {index}: run `patentflow art-harvest` first")
    print(format_trail(trail(ArtStore(index, readonly=True), target), forward=a.forward))
    return 0


def cmd_art_vectors(a: argparse.Namespace) -> int:
    from patentflow.artsearch.vectors import build_index

    _, vec = _art_paths(a)
    meta = build_index(vec)
    print(f"built {vec / 'ivfpq.faiss'}: {meta['total']} vectors, nlist {meta['nlist']}")
    return 0


def cmd_art_stats(a: argparse.Namespace) -> int:
    from patentflow.artsearch.store import ArtStore

    index, vec = _art_paths(a)
    st = ArtStore(index, readonly=True).stats()
    st["index_bytes"] = sum(f.stat().st_size for f in index.parent.glob(index.name + "*"))
    st["vector_bytes"] = sum(f.stat().st_size for f in vec.glob("*")) if vec.exists() else 0
    print(json.dumps(st, indent=1))
    return 0


def _date(s: str) -> date:
    return date.fromisoformat(s)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="patentflow",
        description="PatentFlow Agent. "
        "Evidence-backed patent landscape research. Not legal advice.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run a research question end to end (stops at review)")
    r.add_argument("question")
    r.add_argument("--provider", help="offline | uspto_bulk_xml | uspto_odp")
    r.add_argument("--llm", help="mock | openai_compatible")
    r.add_argument("--model", help="model id on the OpenAI-compatible server")
    r.add_argument("--max-documents", type=int, default=15)
    r.add_argument("--date-from", type=_date)
    r.add_argument("--date-to", type=_date)
    r.add_argument("--out", help="directory to write draft exports to")
    r.add_argument("--formats", default="md,html,json,csv,documents.csv")
    r.set_defaults(fn=cmd_run)

    pr = sub.add_parser(
        "prosecution",
        help="read one application's examination record (rejections, replies, amendments)",
    )
    pr.add_argument("application_number", help="US application number, e.g. 19049395")
    pr.add_argument("--question", help="what to look for (a default covers the whole record)")
    pr.add_argument("--llm", help="mock | openai_compatible")
    pr.add_argument("--model", help="model id on the OpenAI-compatible server")
    pr.add_argument("--out", help="directory to write draft exports to")
    pr.add_argument("--formats", default="md,html,json,csv,documents.csv")
    pr.set_defaults(fn=cmd_prosecution)

    x = sub.add_parser("resume", help="resume a failed or interrupted run")
    x.add_argument("run_id")
    x.set_defaults(fn=cmd_resume)

    v = sub.add_parser("review", help="list facts, or record a review decision for one")
    v.add_argument("run_id")
    v.add_argument("fact_id", nargs="?")
    v.add_argument(
        "decision",
        nargs="?",
        choices=[d.value for d in ReviewDecision if d != ReviewDecision.pending],
    )
    v.add_argument("--statement", help="edited statement (with decision 'edited')")
    v.add_argument("--note")
    v.add_argument("-v", "--verbose", action="store_true")
    v.set_defaults(fn=cmd_review)

    ap = sub.add_parser("approve", help="approve a reviewed run so its report is final")
    ap.add_argument("run_id")
    ap.add_argument("--require-all-reviewed", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--formats", default="md,html,json,csv,documents.csv")
    ap.set_defaults(fn=cmd_approve)

    e = sub.add_parser("export", help="write a run's report files")
    e.add_argument("run_id")
    e.add_argument("--out", default="var/reports")
    e.add_argument("--formats", default="md,html,json,csv,documents.csv")
    e.set_defaults(fn=cmd_export)

    ls = sub.add_parser("runs", help="list recent runs")
    ls.add_argument("--limit", type=int, default=20)
    ls.set_defaults(fn=cmd_runs)

    sub.add_parser("providers", help="show provider status").set_defaults(fn=cmd_providers)
    sub.add_parser("models", help="list models on the local model server").set_defaults(
        fn=cmd_models
    )

    sv = sub.add_parser("serve", help="start the FastAPI backend")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--reload", action="store_true")
    sv.set_defaults(fn=cmd_serve)

    ui = sub.add_parser("ui", help="start the Streamlit UI (needs the API running)")
    ui.add_argument("--port", type=int, default=8501)
    ui.set_defaults(fn=cmd_ui)

    ev = sub.add_parser("eval", help="score the verifier on the labelled evaluation set")
    ev.add_argument("--dataset", default="eval/verification_set.jsonl")
    ev.add_argument("--json", action="store_true")
    ev.add_argument("--min-precision", type=float)
    ev.set_defaults(fn=cmd_eval)

    pl = sub.add_parser("pgpub-list", help="list weekly PGPub bulk files on USPTO ODP")
    pl.add_argument("--from", dest="date_from", type=_date, required=True)
    pl.add_argument("--to", dest="date_to", type=_date, required=True)
    pl.set_defaults(fn=cmd_pgpub_list)

    pd = sub.add_parser("pgpub-download", help="download weekly PGPub bulk files")
    pd.add_argument("--from", dest="date_from", type=_date)
    pd.add_argument("--to", dest="date_to", type=_date)
    pd.add_argument("--file", help="one file name, e.g. ipa261029.zip")
    pd.add_argument("--max-files", type=int, default=1)
    pd.add_argument("--ingest", action="store_true", help="index after downloading")
    pd.add_argument("--keep", help="only index documents whose text matches this regex")
    pd.set_defaults(fn=cmd_pgpub_download)

    ib = sub.add_parser("ingest-bulk", help="parse and index local bulk XML/ZIP files")
    ib.add_argument("paths", nargs="+")
    ib.add_argument("--keep", help="only index documents whose text matches this regex")
    ib.add_argument("--index", help="index path (default from settings)")
    ib.add_argument(
        "--compact",
        action="store_true",
        help="new index only: smaller file, same search results (for many weeks)",
    )
    ib.set_defaults(fn=cmd_ingest_bulk)

    ins = sub.add_parser("inspect-bulk", help="print the first parsed documents of a bulk file")
    ins.add_argument("path")
    ins.add_argument("--limit", type=int, default=5)
    ins.set_defaults(fn=cmd_inspect_bulk)

    ah = sub.add_parser(
        "art-harvest",
        help="download weekly USPTO full text, keep the art unit's CPC classes, index, delete",
    )
    ah.add_argument("--products", default="APPXML,PTGRXML")
    ah.add_argument("--from", dest="date_from", type=_date, default=date(2020, 1, 1))
    ah.add_argument("--to", dest="date_to", type=_date, default=date(2025, 12, 31))
    ah.add_argument("--workers", type=int, default=3)
    ah.add_argument("--max-weeks", type=int)
    ah.add_argument("--min-free-gb", type=float, default=40.0)
    ah.add_argument("--work", help="work dir (default var/artsearch)")
    ah.add_argument("--index", help="index path (default <work>/art.sqlite3)")
    ah.set_defaults(fn=cmd_art_harvest)

    asr = sub.add_parser("art-search", help="search the art index by claim phrase (pinpoint hits)")
    asr.add_argument("query")
    asr.add_argument(
        "--cpc", action="append", help="CPC prefix filter, e.g. C02F or B01D69 (repeatable)"
    )
    asr.add_argument("--before", type=_date, help="publication date strictly before (YYYY-MM-DD)")
    asr.add_argument("--after", type=_date, help="publication date on or after")
    asr.add_argument("-k", type=int, default=20)
    asr.add_argument("--mode", choices=["fts", "hybrid", "vector"], default="hybrid_if_built")
    asr.add_argument("--full", action="store_true", help="print whole paragraphs")
    asr.add_argument("--json", action="store_true")
    asr.add_argument("--index")
    asr.add_argument("--work")
    asr.set_defaults(fn=cmd_art_search)

    ci = sub.add_parser(
        "cites", help="citation trail of a patent (index) or a DOI/title (OpenAlex)"
    )
    ci.add_argument(
        "target", help="US 2019/0344222, US10183879B2, 10.1016/..., or a title with --title"
    )
    ci.add_argument("--forward", action="store_true", help="who cites it, instead of what it cites")
    ci.add_argument("--title", action="store_true", help="treat target as an article title")
    ci.add_argument("--limit", type=int, default=50)
    ci.add_argument("--index")
    ci.add_argument("--work")
    ci.set_defaults(fn=cmd_cites)

    av = sub.add_parser("art-vectors", help="build the vector index over the embedded paragraphs")
    av.add_argument("--work")
    av.set_defaults(fn=cmd_art_vectors)

    ast = sub.add_parser("art-stats", help="what the art index holds")
    ast.add_argument("--index")
    ast.add_argument("--work")
    ast.set_defaults(fn=cmd_art_stats)
    return p


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    a = build_parser().parse_args(argv)
    if a.cmd == "pgpub-download" and not a.file and not (a.date_from and a.date_to):
        raise SystemExit("give --file, or both --from and --to")
    return a.fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())
