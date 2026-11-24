"""OpenAlex helper for non-patent literature: a work's references and the works that cite it.

OpenAlex is free and needs no key. This client sends a generic User-Agent and NO email address or
other personal information (so it is not in the "polite pool"; requests are spaced instead).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

import httpx

BASE = "https://api.openalex.org"
USER_AGENT = "patentflow-agent/0.1 (local prior-art research tool)"
SELECT = "id,doi,title,publication_year,cited_by_count,primary_location,authorships"

_DOI = re.compile(r"(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)


def find_doi(text: str) -> str | None:
    m = _DOI.search(text or "")
    return m.group(1).rstrip(".,;)]") if m else None


def looks_like_doi(s: str) -> bool:
    s = s.strip().lower()
    return s.startswith(("10.", "doi:", "https://doi.org/", "http://doi.org/", "doi.org/"))


def clean_doi(s: str) -> str:
    s = s.strip()
    s = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^doi:\s*", "", s, flags=re.IGNORECASE)
    return s


@dataclass
class Work:
    openalex_id: str
    doi: str | None
    title: str
    year: int | None
    cited_by_count: int | None
    venue: str = ""
    first_author: str = ""

    def line(self) -> str:
        doi = self.doi.replace("https://doi.org/", "") if self.doi else "(no DOI)"
        who = f"{self.first_author}, " if self.first_author else ""
        venue = f" {self.venue}." if self.venue else ""
        return f"{self.year or '????'}  {doi:<40}  {who}{self.title}.{venue}"


def _work(j: dict) -> Work:
    loc = (j.get("primary_location") or {}).get("source") or {}
    auth = j.get("authorships") or []
    first = (auth[0].get("author") or {}).get("display_name", "") if auth else ""
    return Work(
        openalex_id=(j.get("id") or "").rsplit("/", 1)[-1],
        doi=j.get("doi"),
        title=j.get("title") or j.get("display_name") or "",
        year=j.get("publication_year"),
        cited_by_count=j.get("cited_by_count"),
        venue=loc.get("display_name") or "",
        first_author=first,
    )


class OpenAlex:
    def __init__(self, *, transport: httpx.BaseTransport | None = None, min_gap_s: float = 0.2):
        self.client = httpx.Client(
            base_url=BASE, headers={"User-Agent": USER_AGENT}, timeout=30, transport=transport
        )
        self.min_gap_s = min_gap_s
        self._last = 0.0

    def _get(self, path: str, params: dict | None = None) -> dict | None:
        for attempt in range(4):
            gap = self.min_gap_s - (time.monotonic() - self._last)
            if gap > 0:
                time.sleep(gap)
            self._last = time.monotonic()
            r = self.client.get(path, params=params)
            if r.status_code == 404:
                return None
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()
        return None

    def work(self, doi_or_title: str) -> tuple[Work, dict] | None:
        """Resolve a DOI exactly, or a title by OpenAlex search (best match)."""
        if looks_like_doi(doi_or_title) or find_doi(doi_or_title) == doi_or_title.strip():
            j = self._get(f"/works/doi:{clean_doi(doi_or_title)}")
        else:
            res = self._get("/works", {"search": doi_or_title, "per-page": 1})
            j = (res or {}).get("results", [None])[0] if res else None
        return (_work(j), j) if j else None

    def _batch(self, ids: list[str]) -> list[Work]:
        out: list[Work] = []
        for i in range(0, len(ids), 50):
            chunk = [x.rsplit("/", 1)[-1] for x in ids[i : i + 50]]
            res = self._get(
                "/works",
                {"filter": "openalex:" + "|".join(chunk), "per-page": 50, "select": SELECT},
            )
            out += [_work(j) for j in (res or {}).get("results", [])]
        return out

    def references(self, raw: dict) -> list[Work]:
        works = self._batch(raw.get("referenced_works") or [])
        return sorted(works, key=lambda w: w.year or 0)

    def cited_by(self, openalex_id: str, limit: int = 50) -> tuple[int, list[Work]]:
        res = self._get(
            "/works",
            {
                "filter": f"cites:{openalex_id}",
                "per-page": min(limit, 200),
                "sort": "cited_by_count:desc",
                "select": SELECT,
            },
        )
        if not res:
            return 0, []
        return res.get("meta", {}).get("count", 0), [_work(j) for j in res.get("results", [])]

    def close(self) -> None:
        self.client.close()
