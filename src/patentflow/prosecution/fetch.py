"""Download the machine-readable documents of one application's file wrapper from USPTO ODP.

Endpoints (checked against live responses 2026-11-20):
  GET {base}/patent/applications/{applicationNumber}/documents
      -> {"documentBag": [{documentIdentifier, documentCode, documentCodeDescriptionText,
          officialDate, directionCategory, downloadOptionBag: [{mimeTypeIdentifier,
          downloadUrl, pageTotalQuantity}]}]}
  GET {downloadUrl}   (the "XML" option) -> a tar archive holding one XML file

Only public file-wrapper documents served by the official API are used. The key is sent to
*.uspto.gov hosts only. Requests are spaced out: ODP answers 429 to back-to-back calls.
Everything is cached on disk, so a second run of the same application makes no requests.
"""

from __future__ import annotations

import io
import json
import logging
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from patentflow.providers.http import ProviderAuthError, ProviderError, RateLimiter

log = logging.getLogger(__name__)

# Document codes that carry the substance of prosecution, and the kind of text they hold.
PROSECUTION_CODES: dict[str, str] = {
    "CTNF": "office_action",  # Non-Final Rejection
    "CTFR": "office_action",  # Final Rejection
    "CTAV": "office_action",  # Advisory Action
    "CTRS": "office_action",  # Restriction Requirement
    "NOA": "allowance",  # Notice of Allowance (reasons for allowance, when in XML)
    "REM": "remarks",  # Applicant Arguments/Remarks
    "CLM": "claims",  # Claims as filed or as amended
}
MAX_MEMBER_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class WrapperDocument:
    """One document of a file wrapper, with its XML text when the API offers one."""

    application_number: str
    document_id: str
    code: str
    description: str
    official_date: str  # ISO date, YYYY-MM-DD
    direction: str  # INCOMING (from applicant) | OUTGOING (from the Office) | INTERNAL
    kind: str  # value from PROSECUTION_CODES
    xml: bytes | None


def xml_from_archive(blob: bytes) -> bytes:
    """Return the single XML member of the tar archive ODP serves for an 'XML' download.

    Reads in memory and never writes members to disk, so a hostile member path cannot escape.
    """
    if blob.lstrip()[:1] == b"<":
        return blob  # already plain XML
    try:
        with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
            for member in tar:
                if not (member.isfile() and member.name.lower().endswith(".xml")):
                    continue
                if member.size > MAX_MEMBER_BYTES:
                    raise ProviderError(f"XML member too large ({member.size} bytes)")
                fh = tar.extractfile(member)
                if fh is not None:
                    return fh.read()
    except tarfile.TarError as e:
        raise ProviderError(f"unreadable document archive: {e}") from e
    raise ProviderError("document archive holds no XML file")


class FileWrapperClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        cache_dir: Path,
        requests_per_minute: int = 15,
        timeout_s: float = 60.0,
        max_retries: int = 3,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.base_url = base_url.rstrip("/") + "/"
        self.api_key = api_key
        self.limiter = RateLimiter(requests_per_minute)
        self.max_retries = max_retries
        self._sleep = sleep
        self.requests_made = 0
        self.client = httpx.Client(
            headers={"User-Agent": "patentflow-agent/0.1"},
            timeout=timeout_s,
            follow_redirects=False,
            transport=transport,
        )

    def _get(self, url: str) -> bytes:
        if not self.api_key:
            raise ProviderAuthError(
                "USPTO ODP needs an API key (USPTO_ODP_API_KEY); see docs/data-sources.md"
            )
        host = httpx.URL(url).host
        if not (host == "uspto.gov" or host.endswith(".uspto.gov")):
            raise ProviderError(f"refusing to send the API key to non-USPTO host {host!r}")
        last: ProviderError | None = None
        for attempt in range(self.max_retries + 1):
            self.limiter.wait()
            self.requests_made += 1
            try:
                resp = self.client.get(url, headers={"X-API-KEY": self.api_key})
            except httpx.TransportError as e:
                last = ProviderError(f"network error: {e.__class__.__name__}", retryable=True)
            else:
                if resp.status_code in (401, 403):
                    raise ProviderAuthError(
                        f"{resp.status_code} from {host}: check the API key",
                        status=resp.status_code,
                    )
                if resp.status_code == 404:
                    raise ProviderError("not found", status=404)
                if resp.status_code in (429, 500, 502, 503, 504):
                    last = ProviderError(
                        f"HTTP {resp.status_code}", status=resp.status_code, retryable=True
                    )
                elif resp.is_error:
                    raise ProviderError(f"HTTP {resp.status_code}", status=resp.status_code)
                elif resp.is_redirect:
                    # Documents are served from a second USPTO host through a signed link.
                    # Follow it without the key unless it stays on a USPTO host.
                    return self._follow(str(resp.url.join(resp.headers.get("location", ""))))
                else:
                    return resp.content
            if attempt < self.max_retries:
                self._sleep(min(5 * 2**attempt, 60))
        assert last is not None
        raise last

    def _follow(self, url: str) -> bytes:
        host = httpx.URL(url).host
        on_uspto = host == "uspto.gov" or host.endswith(".uspto.gov")
        headers = {"X-API-KEY": self.api_key} if on_uspto and self.api_key else {}
        resp = self.client.get(url, headers=headers, follow_redirects=True)
        if resp.is_error:
            raise ProviderError(
                f"HTTP {resp.status_code} from {host}",
                status=resp.status_code,
                retryable=resp.status_code in (429, 500, 502, 503, 504),
            )
        return resp.content

    def _cached(self, path: Path, url: str) -> bytes:
        if path.exists():
            return path.read_bytes()
        data = self._get(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)
        return data

    @staticmethod
    def clean_number(application_number: str) -> str:
        n = "".join(ch for ch in application_number if ch.isdigit())
        if not 6 <= len(n) <= 8:
            raise ValueError(f"not a US application number: {application_number!r}")
        return n

    def list_documents(self, application_number: str) -> list[dict]:
        n = self.clean_number(application_number)
        raw = self._cached(
            self.cache_dir / n / "documents.json",
            f"{self.base_url}patent/applications/{n}/documents",
        )
        return json.loads(raw).get("documentBag") or []

    def metadata(self, application_number: str) -> dict:
        n = self.clean_number(application_number)
        raw = self._cached(
            self.cache_dir / n / "meta-data.json",
            f"{self.base_url}patent/applications/{n}/meta-data",
        )
        bag = json.loads(raw).get("patentFileWrapperDataBag") or [{}]
        return bag[0].get("applicationMetaData") or {}

    def prosecution_documents(self, application_number: str) -> list[WrapperDocument]:
        """Prosecution documents in date order, oldest first, with XML where offered."""
        n = self.clean_number(application_number)
        out: list[WrapperDocument] = []
        for entry in self.list_documents(n):
            code = entry.get("documentCode") or ""
            if code not in PROSECUTION_CODES:
                continue
            doc_id = "".join(c for c in str(entry.get("documentIdentifier") or "") if c.isalnum())
            xml_url = next(
                (
                    o.get("downloadUrl")
                    for o in entry.get("downloadOptionBag") or []
                    if o.get("mimeTypeIdentifier") == "XML" and o.get("downloadUrl")
                ),
                None,
            )
            xml = None
            if xml_url and doc_id:
                blob = self._cached(self.cache_dir / n / f"{doc_id}.{code}.tar", xml_url)
                xml = xml_from_archive(blob)
            out.append(
                WrapperDocument(
                    application_number=n,
                    document_id=doc_id,
                    code=code,
                    description=entry.get("documentCodeDescriptionText") or code,
                    official_date=str(entry.get("officialDate") or "")[:10],
                    direction=entry.get("directionCategory") or "",
                    kind=PROSECUTION_CODES[code],
                    xml=xml,
                )
            )
        out.sort(key=lambda d: (d.official_date, d.document_id))
        return out

    def close(self) -> None:
        self.client.close()
