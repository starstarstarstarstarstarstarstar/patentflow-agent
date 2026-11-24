"""Stream USPTO weekly full-text files into the art-search index: download -> CPC filter -> ingest -> delete.

    patentflow art-harvest --products APPXML,PTGRXML --from 2020-01-01 --to 2025-12-31

Resumable: a week is recorded in the `weeks` table in the same transaction as its documents, so a
killed run loses at most the weeks in flight and the next run skips everything already done.
Only one revision of each week is used (the highest `_rN`). Each download gets its own empty
directory under `<work>/dl/`, and the zip and directory are deleted as soon as the week is parsed.

Rate: ODP answers back-to-back API calls with 429, so download starts are spaced at least
`min_gap_s` apart; parsing runs in worker processes while the main process is the only writer.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

from patentflow.artsearch.extract import iter_file
from patentflow.artsearch.store import ArtStore, now

log = logging.getLogger(__name__)

_WEEK = re.compile(r"^(ip[ag])(\d{6})(?:_r(\d+))?\.zip$")


@dataclass
class WeekFile:
    product: str
    file_name: str
    week: str  # YYYY-MM-DD
    size: int
    uri: str | None


def pick_weekly_files(
    product: str, entries: list[dict], date_from: date, date_to: date
) -> list[WeekFile]:
    """Keep one file per week (highest revision), inside [date_from, date_to], oldest first."""
    best: dict[str, tuple[int, dict]] = {}
    for e in entries:
        m = _WEEK.match(e.get("fileName") or "")
        if not m:
            continue
        ymd = m.group(2)
        week = f"20{ymd[:2]}-{ymd[2:4]}-{ymd[4:]}"
        if not (date_from.isoformat() <= week <= date_to.isoformat()):
            continue
        rev = int(m.group(3) or 0)
        if week not in best or rev > best[week][0]:
            best[week] = (rev, e)
    return [
        WeekFile(product, e["fileName"], w, int(e.get("fileSize") or 0), e.get("fileDownloadURI"))
        for w, (_, e) in sorted(best.items())
    ]


def list_product(
    product: str, date_from: date, date_to: date, *, cache: Path, base_url: str, api_key: str
) -> list[dict]:
    """File listing for one product, cached on disk so a resume makes no listing call."""
    from patentflow.providers.pgpub_download import PgpubDownloader, _file_entries

    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.exists():
        return _file_entries(json.loads(cache.read_text()))
    d = PgpubDownloader(
        base_url=base_url, api_key=api_key, cache_dir=cache.parent / "dl", product=product
    )
    try:
        _, raw = d.list_files(date_from, date_to)
    finally:
        d.close()
    cache.write_text(json.dumps(raw))
    return _file_entries(raw)


def process_week(wf: WeekFile, work: str, base_url: str, api_key: str) -> dict:
    """Worker: download one week into its own directory, parse in-scope docs, delete the file."""
    from patentflow.providers.pgpub_download import PgpubDownloader

    started = now()
    ddir = Path(work) / "dl" / wf.file_name.removesuffix(".zip")
    if ddir.exists():
        shutil.rmtree(ddir)
    ddir.mkdir(parents=True)
    try:
        d = PgpubDownloader(base_url=base_url, api_key=api_key, cache_dir=ddir, product=wf.product)
        path = None
        for attempt in range(6):
            try:
                path = d.download(wf.file_name, uri=wf.uri)
                break
            except (httpx.HTTPStatusError, httpx.TransportError) as e:
                code = getattr(getattr(e, "response", None), "status_code", None)
                if code not in (None, 429, 500, 502, 503, 504) or attempt == 5:
                    raise
                time.sleep(20 * (attempt + 1))
        d.close()
        nbytes = path.stat().st_size
        docs, scanned = [], 0
        for one, doc in iter_file(path):
            scanned += one
            if doc is not None:
                docs.append(doc)
        return {"wf": wf, "docs": docs, "scanned": scanned, "bytes": nbytes, "started": started}
    finally:
        shutil.rmtree(ddir, ignore_errors=True)


def harvest(
    *,
    index: Path,
    work: Path,
    products: list[str],
    date_from: date,
    date_to: date,
    base_url: str,
    api_key: str,
    workers: int = 3,
    min_gap_s: float = 4.5,
    min_free_gb: float = 40.0,
    max_weeks: int | None = None,
) -> dict:
    store = ArtStore(index)
    done = store.done_weeks()
    queue: list[WeekFile] = []
    for prod in products:
        entries = list_product(
            prod,
            date_from,
            date_to,
            cache=work / f"listing_{prod}_{date_from}_{date_to}.json",
            base_url=base_url,
            api_key=api_key,
        )
        time.sleep(min_gap_s)
        queue += [
            w
            for w in pick_weekly_files(prod, entries, date_from, date_to)
            if w.file_name not in done
        ]
    if max_weeks is not None:
        queue = queue[:max_weeks]
    total = len(queue)
    log.info("harvest: %d week(s) to do, %d already done", total, len(done))
    print(f"[{now()}] {total} week(s) to do, {len(done)} already done", flush=True)

    ok = failed = 0
    last_start = 0.0
    inflight: dict[Future, WeekFile] = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        while queue or inflight:
            while queue and len(inflight) < workers:
                free_gb = shutil.disk_usage(work).free / 1e9
                if free_gb < min_free_gb:
                    print(f"[{now()}] STOP: only {free_gb:.0f} GB free", flush=True)
                    queue.clear()
                    break
                gap = min_gap_s - (time.monotonic() - last_start)
                if gap > 0:
                    time.sleep(gap)
                wf = queue.pop(0)
                store.mark_week(wf.file_name, wf.product, wf.week, "running")
                inflight[pool.submit(process_week, wf, str(work), base_url, api_key)] = wf
                last_start = time.monotonic()
            if not inflight:
                break
            finished, _ = wait(list(inflight), timeout=5, return_when=FIRST_COMPLETED)
            for fut in finished:
                wf = inflight.pop(fut)
                try:
                    r = fut.result()
                    store.add_week(
                        wf.file_name,
                        wf.product,
                        wf.week,
                        r["docs"],
                        r["scanned"],
                        r["bytes"],
                        r["started"],
                    )
                    ok += 1
                    print(
                        f"[{now()}] done {wf.file_name} ({ok + failed}/{total}): scanned "
                        f"{r['scanned']}, kept {len(r['docs'])}, {r['bytes'] / 1e6:.0f} MB",
                        flush=True,
                    )
                except Exception as e:  # failure is local to the week; it is retried next run
                    failed += 1
                    store.mark_week(wf.file_name, wf.product, wf.week, "failed", repr(e))
                    print(f"[{now()}] FAILED {wf.file_name}: {e!r}", flush=True)
    stats = store.stats()
    store.close()
    print(f"[{now()}] HARVEST_DONE ok={ok} failed={failed} {json.dumps(stats)}", flush=True)
    return {"ok": ok, "failed": failed, "stats": stats}


def default_work_dir() -> Path:
    from patentflow.config import REPO_ROOT

    return Path(os.environ.get("PATENTFLOW_ART_WORK", REPO_ROOT / "var/artsearch"))
