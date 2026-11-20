"""Download USPTO weekly pre-grant publication full-text files (PGPub, product APPXML).

Source: USPTO Open Data Portal bulk datasets API.
  GET {base}/datasets/products/{productIdentifier}?includeFiles=true&fileDataFromDate=...&fileDataToDate=...
  GET {base}/datasets/products/files/{productIdentifier}/{year}/{fileName}
Both need an ODP API key (header `X-API-KEY`, from env USPTO_ODP_API_KEY); since 2026-06-18 ODP access needs a USPTO.gov
account with MFA. Files are published weekly on Thursdays as ipaYYMMDD.zip. Per the data.gov catalog record
(metadata of 2025-09-30) they use the Red Book DTD us-patent-application-v46 (ST.36-based);
the parser also accepts ST.96 in case USPTO switches.

Run this on a machine that can reach api.uspto.gov. If you download files by hand from
https://data.uspto.gov/bulkdata/datasets/appdt instead, put them in the cache directory and
run `patentflow ingest-bulk`.

The JSON field names of the product listing are not fully documented; `_file_entries` accepts
the plausible spellings and `patentflow pgpub-list` prints the raw response so you can check.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

# Product short names in the ODP Bulk Data Directory (listing checked live 2026-11-20).
# APPXML is application full text without drawings: about 200 MB per weekly file, 169 GB for
# 2001 to today. APPDT is the same text with embedded TIFF drawings: several GB per week,
# about 4,300 GB in total. The pipeline only reads text, so APPXML is the default.
PRODUCT_PGPUB = "APPXML"
PRODUCT_PGPUB_WITH_IMAGES = "APPDT"
PRODUCT_GRANT = "PTGRXML"


class OdpKeyError(RuntimeError):
    """Raised on 401/403 from the Open Data Portal."""


KEY_HELP = (
    "The USPTO Open Data Portal refused the request (HTTP {status}). It needs a valid ODP API "
    "key in USPTO_ODP_API_KEY (or PATENTFLOW_USPTO_ODP_API_KEY). Get one at "
    "https://data.uspto.gov (Manage API Key) with a USPTO.gov account that has MFA set up. "
    "Keys for accounts missing the four extra profile fields were deactivated on 2026-10-08; "
    "complete the profile at account.uspto.gov and press Activate API Key."
)


def _file_entries(product_json: Any) -> list[dict]:
    """Find the list of file records in a product response, tolerating shape differences."""

    def walk(o: Any) -> Iterable[dict]:
        if isinstance(o, dict):
            if any(k in o for k in ("fileName", "file_name", "fileNameText")):
                yield o
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v)

    seen, out = set(), []
    for rec in walk(product_json):
        name = rec.get("fileName") or rec.get("file_name") or rec.get("fileNameText")
        if name and name not in seen:
            seen.add(name)
            out.append(
                {
                    "fileName": name,
                    "fileSize": rec.get("fileSize") or rec.get("fileSizeBytes"),
                    "fileDataFromDate": rec.get("fileDataFromDate"),
                    "fileDataToDate": rec.get("fileDataToDate"),
                    "fileDownloadURI": rec.get("fileDownloadURI") or rec.get("fileDownloadUrl"),
                }
            )
    return out


class PgpubDownloader:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        cache_dir: Path,
        product: str = PRODUCT_PGPUB,
        timeout_s: float = 120.0,
        transport: httpx.BaseTransport | None = None,
    ):
        if not api_key:
            raise OdpKeyError(KEY_HELP.format(status="no key set"))
        self.product = product
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.client = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"X-API-KEY": api_key, "User-Agent": "patentflow-agent/0.1"},
            timeout=timeout_s,
            follow_redirects=False,
            transport=transport,
        )
        self._transport = transport

    def list_files(self, date_from: date, date_to: date) -> tuple[list[dict], Any]:
        resp = self.client.get(
            f"datasets/products/{self.product.lower()}",
            params={
                "includeFiles": "true",
                "fileDataFromDate": date_from.isoformat(),
                "fileDataToDate": date_to.isoformat(),
            },
        )
        self._check(resp)
        raw = resp.json()
        return _file_entries(raw), raw

    @staticmethod
    def _check(resp: httpx.Response) -> None:
        if resp.status_code in (401, 403):
            raise OdpKeyError(KEY_HELP.format(status=resp.status_code))
        resp.raise_for_status()

    @staticmethod
    def file_path_for(product: str, file_name: str) -> str:
        """ipa241226.zip -> datasets/products/files/APPXML/2024/ipa241226.zip"""
        m = re.match(r"^ip[ag](\d{2})\d{4}", file_name)
        year = f"20{m.group(1)}" if m else None
        parts = ["datasets/products/files", product.upper()] + ([year] if year else [])
        return "/".join(parts + [file_name])

    def download(self, file_name: str, *, uri: str | None = None, overwrite: bool = False) -> Path:
        if "/" in file_name or "\\" in file_name or file_name.startswith("."):
            raise ValueError(f"refusing unsafe file name {file_name!r}")
        dest = self.cache_dir / file_name
        if dest.exists() and not overwrite:
            log.info("cached: %s", dest)
            return dest
        tmp = dest.with_suffix(dest.suffix + ".part")
        url = uri or self.file_path_for(self.product, file_name)
        if url.startswith("http"):
            host = httpx.URL(url).host
            if not (host == "uspto.gov" or host.endswith(".uspto.gov")):
                raise ValueError(f"refusing to send the API key to non-USPTO host {host!r}")
        with self.client.stream("GET", url, follow_redirects=False) as resp:
            if resp.status_code in (401, 403):
                raise OdpKeyError(KEY_HELP.format(status=resp.status_code))
            if resp.is_redirect:
                # Bulk files are often served from a CDN or a signed storage URL. Follow the
                # redirect WITHOUT the API key so the key never leaves USPTO hosts.
                target = resp.headers.get("location", "")
                self._fetch_unauthenticated(str(resp.url.join(target)), tmp)
            else:
                resp.raise_for_status()
                self._write(resp, tmp)
        tmp.replace(dest)
        log.info("downloaded %s (%d bytes)", dest, dest.stat().st_size)
        return dest

    @staticmethod
    def _write(resp: httpx.Response, tmp: Path) -> None:
        with tmp.open("wb") as fh:
            for chunk in resp.iter_bytes(1 << 20):
                fh.write(chunk)

    def _fetch_unauthenticated(self, url: str, tmp: Path) -> None:
        with (
            httpx.Client(
                timeout=self.client.timeout,
                follow_redirects=True,
                headers={"User-Agent": "patentflow-agent/0.1"},
                transport=self._transport,
            ) as plain,
            plain.stream("GET", url) as resp,
        ):
            resp.raise_for_status()
            self._write(resp, tmp)

    def fetch_range(self, date_from: date, date_to: date, max_files: int = 4) -> list[Path]:
        files, _ = self.list_files(date_from, date_to)
        files = [f for f in files if f["fileName"].lower().endswith((".zip", ".xml"))]
        files.sort(key=lambda f: f["fileName"], reverse=True)
        return [
            self.download(f["fileName"], uri=f.get("fileDownloadURI")) for f in files[:max_files]
        ]

    def close(self) -> None:
        self.client.close()
