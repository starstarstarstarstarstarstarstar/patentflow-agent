"""Download the 11 weeks of docs/evalbench/GATE-V2.md section 3 and build the round 3 index (gate 2 pool).

A copy of `benchmarks/retrieval_round3/build_index.py` with other weeks and another index file.

    USPTO_ODP_API_KEY=... .venv/bin/python benchmarks/retrieval_round3/build_index.py download
    .venv/bin/python benchmarks/retrieval_round3/build_index.py ingest [week ...]

`download` needs the key; `ingest` does not. Both can be run again: a file already on disk is
not fetched again, and a week already marked "ok" in the manifest is skipped. A week that fails
is recorded and the others carry on. It is never swapped for a different week.
"""

from __future__ import annotations

import json
import logging
import sys
import time
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
INDEX = ROOT / "var/bulk_index_r3.sqlite3"
FIRST_WEEK = None  # round 3 has no week already on disk
ADDED = ["ipa250206", "ipa250213", "ipa250220", "ipa250227", "ipa250306", "ipa250313",
         "ipa250320", "ipa250327", "ipa250403", "ipa250410", "ipa250417"]  # fmt: skip
DISK_STOP_BYTES = 25 * 10**9  # 11 zips (~2 GB) plus an index like round 2's (~12 GB)


def zip_path(week: str) -> Path:
    return ROOT / ("data/raw" if week == FIRST_WEEK else "data/uspto_bulk") / f"{week}.zip"


def used_bytes() -> int:
    files = [zip_path(w) for w in ADDED] + list(INDEX.parent.glob(INDEX.name + "*"))
    return sum(f.stat().st_size for f in files if f.exists())


def load(name: str) -> dict:
    path = HERE / name
    return json.loads(path.read_text()) if path.exists() else {}


def save(name: str, data: dict) -> None:
    (HERE / name).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


def download() -> int:
    from patentflow.config import get_settings
    from patentflow.providers.pgpub_download import PgpubDownloader

    s = get_settings()
    key = s.uspto_odp_api_key.get_secret_value() if s.uspto_odp_api_key else ""
    client = PgpubDownloader(base_url=s.uspto_odp_base_url, api_key=key, cache_dir=s.bulk_xml_dir)
    listing, _ = client.list_files(date(2025, 2, 1), date(2025, 4, 20))
    sizes = {f["fileName"]: int(f["fileSize"]) for f in listing if f.get("fileSize")}
    out, failed = load("downloads.json"), 0
    for week in ADDED:
        name = f"{week}.zip"
        for attempt in range(1, 6):
            try:
                time.sleep(5)  # the portal answers 429 to back-to-back calls
                path = client.download(name)
                size = path.stat().st_size
                if name in sizes and size != sizes[name]:
                    path.unlink()
                    raise ValueError(f"size {size} differs from the listing's {sizes[name]}")
                with zipfile.ZipFile(path) as zf:
                    if zf.testzip() is not None:
                        raise ValueError("zip checksum failed")
                out[week] = {"status": "ok", "bytes": size, "listed_bytes": sizes.get(name)}
                break
            except Exception as e:  # recorded, never fatal for the other weeks
                print(f"{week} attempt {attempt} failed: {type(e).__name__}", flush=True)
                out[week] = {"status": "failed", "error": type(e).__name__}
                time.sleep(30 * attempt)
        failed += out[week]["status"] != "ok"
        save("downloads.json", out)
        print(f"{week} {out[week]}", flush=True)
    print(f"DOWNLOAD_DONE failed={failed}", flush=True)
    return 1 if failed else 0


class SkipCounter(logging.Handler):
    """Counts the parser's "skipping unparseable document" warnings."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: Counter[str] = Counter()

    def emit(self, record: logging.LogRecord) -> None:
        if "unparseable" in record.getMessage():
            self.seen["unparseable"] += 1


def ingest(weeks: list[str]) -> int:
    from patentflow.providers.uspto_bulk import UsptoBulkXmlProvider

    skips = SkipCounter()
    logging.getLogger("patentflow.providers.uspto_bulk").addHandler(skips)
    provider = UsptoBulkXmlProvider(INDEX, compact=True)
    out, failed = load("ingest.json"), 0
    for week in weeks:
        if out.get(week, {}).get("status") == "ok":
            print(f"{week} already ingested", flush=True)
            continue
        if used_bytes() > DISK_STOP_BYTES:
            print(f"DISK_STOP before {week}: {used_bytes()} bytes", flush=True)
            return 2
        before, skips.seen, start = provider.index.count(), Counter(), time.time()
        try:
            parsed = provider.ingest([zip_path(week)])
            out[week] = {"status": "ok", "parsed": parsed}
        except Exception as e:
            out[week] = {"status": "failed", "error": f"{type(e).__name__}: {e}"[:300]}
            failed += 1
        out[week].update(
            new_documents=provider.index.count() - before,
            unparseable=skips.seen["unparseable"],
            seconds=round(time.time() - start),
            index_bytes_after=INDEX.stat().st_size,
        )
        save("ingest.json", out)
        print(f"{week} {out[week]}", flush=True)
    print(f"INGEST_DONE failed={failed} documents={provider.index.count()}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["download"]:
        raise SystemExit(download())
    if sys.argv[1:2] == ["ingest"]:
        raise SystemExit(ingest(sys.argv[2:] or ADDED))
    raise SystemExit(__doc__)
