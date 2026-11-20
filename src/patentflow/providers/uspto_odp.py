"""USPTO Open Data Portal (ODP) patent application search: live bibliographic metadata.

Endpoint: GET {base}/patent/applications/search with `q`, `rangeFilters`, `offset`, `limit`,
header `X-API-KEY`. ODP search returns file-wrapper metadata (title, dates, applicants,
inventors, publication number), not abstracts or paragraphs. When a local PGPub bulk index is
configured, matching publications are enriched with their full-text passages from it, so
facts can still be cited at paragraph level.

Verification status: checked against live responses on 2026-11-20 (search, field names and
enrichment from the bulk index). The search covers file-wrapper metadata only (title,
applicant, examiner, art unit, status, dates), not the text of the application, so topic
recall depends on the title. Use the bulk full-text index for topic searches.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from patentflow.providers.base import PatentProvider
from patentflow.providers.http import JsonHttpClient, ProviderError
from patentflow.retrieval.index import CorpusIndex
from patentflow.schemas import PatentDocument, SearchQuery, SearchResult


def _lucene_term(t: str) -> str:
    t = t.replace('"', " ").strip()
    return f'"{t}"' if " " in t or "-" in t else t


def build_odp_query(q: SearchQuery) -> str:
    any_part = " OR ".join(_lucene_term(t) for t in q.any_terms)
    parts = []
    if any_part:
        parts.append(f"applicationMetaData.inventionTitle:({any_part})")
    for t in q.all_terms:
        parts.append(f"applicationMetaData.inventionTitle:{_lucene_term(t)}")
    if q.assignee:
        parts.append(f"applicationMetaData.firstApplicantName:{_lucene_term(q.assignee)}")
    return " AND ".join(parts)


def _get(d: dict, *keys: str) -> Any:
    for k in keys:
        if d.get(k) not in (None, "", []):
            return d[k]
    return None


def _to_date(s: Any) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def parse_odp_record(rec: dict) -> PatentDocument | None:
    meta = rec.get("applicationMetaData") or {}
    pub_no = _get(meta, "earliestPublicationNumber")
    patent_no = _get(meta, "patentNumber")
    appl_no = _get(rec, "applicationNumberText")
    if patent_no:
        pn = f"US{patent_no}"
    elif pub_no:
        pn = str(pub_no) if str(pub_no).startswith("US") else f"US{pub_no}"
    elif appl_no:
        pn = f"USAPP{appl_no}"
    else:
        return None
    inventors = [
        _get(i, "inventorNameText")
        or " ".join(x for x in (i.get("firstName"), i.get("lastName")) if x)
        for i in meta.get("inventorBag", []) or []
    ]
    applicants = [_get(a, "applicantNameText") for a in meta.get("applicantBag", []) or []]
    if not any(applicants) and meta.get("firstApplicantName"):
        applicants = [meta["firstApplicantName"]]
    return PatentDocument(
        publication_number=pn,
        title=_get(meta, "inventionTitle") or "(untitled)",
        publication_date=_to_date(_get(meta, "earliestPublicationDate", "grantDate")),
        filing_date=_to_date(_get(meta, "filingDate", "effectiveFilingDate")),
        assignees=[a for a in applicants if a],
        inventors=[i for i in inventors if i],
        cpc=[c for c in meta.get("cpcClassificationBag", []) or [] if isinstance(c, str)],
        source_url=None,
        provider="uspto_odp",
        notes=f"ODP application {appl_no}" if appl_no else None,
    )


class UsptoOdpProvider(PatentProvider):
    name = "uspto_odp"
    provides_text = False

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        timeout_s: float = 30.0,
        max_retries: int = 3,
        requests_per_minute: int = 30,
        cache_dir: Path | None = None,
        bulk_index: CorpusIndex | None = None,
        transport=None,
        sleep=None,
    ):
        if not api_key:
            raise ProviderError(
                "USPTO ODP needs an API key (PATENTFLOW_USPTO_ODP_API_KEY). "
                "Get one at data.uspto.gov with a USPTO.gov account."
            )
        kwargs = {"sleep": sleep} if sleep else {}
        self.http = JsonHttpClient(
            base_url=base_url,
            headers={"X-API-KEY": api_key},
            timeout_s=timeout_s,
            max_retries=max_retries,
            requests_per_minute=requests_per_minute,
            cache_dir=cache_dir,
            transport=transport,
            **kwargs,
        )
        self.bulk_index = bulk_index
        if bulk_index is not None and bulk_index.count():
            self.provides_text = True

    def search(self, query: SearchQuery) -> SearchResult:
        params: dict[str, Any] = {"q": build_odp_query(query), "offset": 0, "limit": query.limit}
        if query.date_from or query.date_to:
            lo = (query.date_from or date(1976, 1, 1)).isoformat()
            hi = (query.date_to or date.today()).isoformat()
            params["rangeFilters"] = f"applicationMetaData.filingDate {lo}:{hi}"
        data = self.http.request_json("GET", "patent/applications/search", params=params)
        records = data.get("patentFileWrapperDataBag") or []
        docs, warnings = [], []
        for rec in records:
            d = parse_odp_record(rec)
            if d is None:
                continue
            if self.bulk_index is not None and (full := self.bulk_index.get(d.publication_number)):
                d.passages = full.passages
                d.cpc = d.cpc or full.cpc
            docs.append(d)
        no_text = sum(1 for d in docs if not d.passages)
        if no_text:
            warnings.append(
                f"{no_text} ODP result(s) have metadata only (no text to cite). "
                "Ingest the matching PGPub weekly files to add full text."
            )
        for i, d in enumerate(docs):
            d.relevance = round(1.0 - i / max(1, len(docs)), 3)
        return SearchResult(
            provider=self.name,
            query=query,
            documents=docs,
            total_hits=data.get("count"),
            warnings=warnings,
        )

    def get_document(self, publication_number: str) -> PatentDocument | None:
        if self.bulk_index is not None:
            return self.bulk_index.get(publication_number)
        return None

    def close(self) -> None:
        self.http.close()


class RetiredPatentsViewProvider(PatentProvider):
    """PatentsView PatentSearch API. Retired: paused 2026-03-20 during the move to ODP, and
    search.patentsview.org no longer resolves. Kept so a stale config fails loudly."""

    name = "patentsview"

    def __init__(self, *_, **__):
        raise ProviderError(
            "PatentsView's PatentSearch API is retired (moved into the USPTO Open Data Portal "
            "in 2026). Use provider 'uspto_bulk_xml' (PGPub full text) or 'uspto_odp'."
        )

    def search(self, query: SearchQuery) -> SearchResult:  # pragma: no cover
        raise NotImplementedError

    def get_document(self, publication_number: str):  # pragma: no cover
        raise NotImplementedError
