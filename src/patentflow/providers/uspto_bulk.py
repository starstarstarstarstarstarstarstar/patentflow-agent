"""USPTO full-text bulk XML (Red Book ICE format) parser and local full-text provider.

The USPTO publishes weekly full-text files of pre-grant publications (APPXML, ipaYYMMDD.xml)
and grants (PTGRXML, ipgYYMMDD.xml). They are public-domain US government data. Download
them from the USPTO Open Data Portal (needs a USPTO.gov account) and run
`patentflow ingest-bulk <files>`; the documents are indexed in SQLite FTS5 with paragraph-level
passages, which gives the pipeline full abstract, claims and description text to cite.
"""

from __future__ import annotations

import html.entities
import io
import logging
import re
import zipfile
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from patentflow.providers.base import PatentProvider
from patentflow.providers.st96 import is_st96, parse_st96
from patentflow.retrieval.index import CorpusIndex
from patentflow.schemas import Passage, PatentDocument, SearchQuery, SearchResult

log = logging.getLogger(__name__)

_DOCTYPE = re.compile(r"<!DOCTYPE[^>\[]*(\[.*?\])?\s*>", re.DOTALL)
_WS = re.compile(r"\s+")


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return _WS.sub(" ", "".join(el.itertext())).strip()


def _date(s: str | None) -> date | None:
    if not s or len(s) != 8 or not s.isdigit():
        return None
    try:
        return datetime.strptime(s, "%Y%m%d").date()
    except ValueError:  # USPTO occasionally uses 00 for unknown day
        return None


def split_concatenated(xml_text: str) -> Iterator[str]:
    """Weekly files are many XML documents back to back, each with its own declaration."""
    for chunk in xml_text.split("<?xml "):
        chunk = chunk.strip()
        if not chunk:
            continue
        body = chunk.split("?>", 1)[1] if "?>" in chunk else chunk
        # Drop the DOCTYPE (and any internal subset) so no DTD or entity is ever loaded.
        yield _named_entities(_DOCTYPE.sub("", body, count=1).strip())


_XML_ENTITIES = {"amp", "lt", "gt", "quot", "apos"}
_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")


def _named_entities(xml: str) -> str:
    """Resolve DTD-defined named entities (&deg;, &lsquo; ...) without loading the DTD.

    Red Book files mostly use numeric references, but some documents use named entities
    declared in the external DTD. Without the DTD the XML parser rejects them, so they are
    replaced by their HTML5 character (or dropped if unknown) before parsing.
    """

    def sub(m: re.Match) -> str:
        name = m.group(1)
        if name in _XML_ENTITIES:
            return m.group(0)
        ch = html.entities.html5.get(name + ";")
        return ch if ch is not None else ""

    return _ENTITY.sub(sub, xml) if "&" in xml else xml


def _name(addressbook: ET.Element | None) -> str:
    if addressbook is None:
        return ""
    org = _text(addressbook.find("orgname"))
    if org:
        return org
    first, last = _text(addressbook.find("first-name")), _text(addressbook.find("last-name"))
    return " ".join(x for x in (first, last) if x)


def _publication_number(country: str, number: str, kind: str, is_grant: bool) -> str:
    if is_grant:
        number = number.lstrip("0") or number
    return f"{country}{number}{kind}"


def parse_any(xml: str, source: str = "") -> PatentDocument | None:
    """Parse one document in either Red Book (ST.36-based, current) or ST.96 format."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        log.warning("skipping unparseable document in %s: %s", source, e)
        return None
    if is_st96(root):
        return parse_st96(root, source)
    return parse_redbook(root, source)


def parse_document(xml: str, source: str = "") -> PatentDocument | None:
    return parse_any(xml, source)


def parse_redbook(root: ET.Element, source: str = "") -> PatentDocument | None:
    """Parse a Red Book document (us-patent-application-v4x / us-patent-grant-v4x DTDs)."""
    if root.tag == "us-patent-grant":
        bib, is_grant = root.find("us-bibliographic-data-grant"), True
    elif root.tag == "us-patent-application":
        bib, is_grant = root.find("us-bibliographic-data-application"), False
    else:
        return None  # sequence listings, design-only wrappers, etc.
    if bib is None:
        return None
    pub = bib.find("publication-reference/document-id")
    if pub is None:
        return None
    pn = _publication_number(
        _text(pub.find("country")) or "US",
        _text(pub.find("doc-number")),
        _text(pub.find("kind")),
        is_grant,
    )
    appl = bib.find("application-reference/document-id")
    prio_dates = [_date(_text(d)) for d in bib.findall("priority-claims/priority-claim/date")]
    prio = min((d for d in prio_dates if d), default=None)

    parties = bib.find("us-parties") if bib.find("us-parties") is not None else bib.find("parties")
    inventors: list[str] = []
    applicants: list[str] = []
    if parties is not None:
        inventors = [_name(i.find("addressbook")) for i in parties.iter("inventor")]
        applicants = [_name(a.find("addressbook")) for a in parties.iter("us-applicant")]
    assignees = [
        _name(a.find("addressbook")) or _text(a.find("orgname")) for a in bib.iter("assignee")
    ]
    assignees = [a for a in assignees if a] or [a for a in applicants if a]

    cpc = []
    for c in bib.iter("classification-cpc"):
        parts = [
            _text(c.find(t)) for t in ("section", "class", "subclass", "main-group", "subgroup")
        ]
        if all(parts[:4]):
            cpc.append(f"{parts[0]}{parts[1]}{parts[2]}{parts[3]}/{parts[4] or '00'}")

    passages: list[Passage] = []

    def add(section: str, text: str, tag: str) -> None:
        if text:
            passages.append(
                Passage(passage_id=f"{pn}:{tag}", publication_number=pn, section=section, text=text)
            )

    for i, p in enumerate(root.findall("abstract//p")):
        add("abstract", _text(p), f"abs{i + 1}")
    for p in root.findall("description//p"):
        num = p.get("num") or p.get("id") or str(len(passages))
        add("description", _text(p), f"[{num}]")
    for c in root.findall("claims/claim"):
        add("claims", _text(c), f"claim{(c.get('num') or '').lstrip('0') or len(passages)}")

    return PatentDocument(
        publication_number=pn,
        title=_text(bib.find("invention-title")),
        publication_date=_date(_text(pub.find("date"))),
        filing_date=_date(_text(appl.find("date"))) if appl is not None else None,
        priority_date=prio,
        assignees=list(dict.fromkeys(assignees)),
        inventors=[i for i in inventors if i],
        cpc=list(dict.fromkeys(cpc)),
        source_url=None,
        provider="uspto_bulk_xml",
        notes=f"Parsed (Red Book) from USPTO bulk file {source}" if source else "Parsed (Red Book)",
        passages=passages,
    )


def _stream_documents(lines: Iterator[str]) -> Iterator[str]:
    """Yield one XML document at a time from a weekly file without loading it all.

    Weekly files are 1-4 GB unzipped; each document starts with its own `<?xml` line.
    """
    buf: list[str] = []
    for line in lines:
        if line.lstrip().startswith("<?xml") and buf:
            yield "".join(buf)
            buf = []
        buf.append(line)
    if buf:
        yield "".join(buf)


def _docs_from_lines(lines: Iterator[str], source: str) -> Iterator[PatentDocument]:
    for raw in _stream_documents(lines):
        for chunk in split_concatenated(raw):
            doc = parse_any(chunk, source)
            if doc is not None:
                yield doc


def _iter_zip(zf: zipfile.ZipFile, source: str, depth: int = 0) -> Iterator[PatentDocument]:
    """Weekly zips hold one big XML (APPXML) or per-document zips with XML + TIFFs (APPDT)."""
    for name in zf.namelist():
        low = name.lower()
        if low.endswith(".xml"):
            with zf.open(name) as fh:
                yield from _docs_from_lines(
                    io.TextIOWrapper(fh, encoding="utf-8"), f"{source}/{name}"
                )
        elif low.endswith(".zip") and depth < 2:
            with zf.open(name) as fh, zipfile.ZipFile(io.BytesIO(fh.read())) as inner:
                yield from _iter_zip(inner, f"{source}/{name}", depth + 1)


def iter_bulk_file(path: Path) -> Iterator[PatentDocument]:
    """Parse a weekly bulk file (.zip or .xml), streaming."""
    path = Path(path)
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as zf:
            yield from _iter_zip(zf, path.name)
    else:
        with path.open(encoding="utf-8") as fh:
            yield from _docs_from_lines(fh, path.name)


class UsptoBulkXmlProvider(PatentProvider):
    """Full-text search over locally indexed USPTO bulk XML. Live data, read from disk."""

    name = "uspto_bulk_xml"

    def __init__(self, index_path: Path | str, *, compact: bool = False):
        self.index = CorpusIndex(index_path, compact=compact)

    def ingest(self, paths: list[Path], keep: str | None = None) -> int:
        """Index documents. `keep` optionally restricts to docs whose text matches a regex."""
        pattern = re.compile(keep, re.IGNORECASE) if keep else None
        n = 0
        for p in paths:
            for doc in iter_bulk_file(Path(p)):
                if pattern and not pattern.search(
                    doc.title + " " + " ".join(x.text for x in doc.passages[:50])
                ):
                    continue
                self.index.add(doc)
                n += 1
        return n

    def search(self, query: SearchQuery) -> SearchResult:
        docs = self.index.search(query)
        warnings = []
        if self.index.count() == 0:
            warnings.append("The local bulk index is empty: run `patentflow ingest-bulk` first.")
        return SearchResult(
            provider=self.name, query=query, documents=docs, total_hits=len(docs), warnings=warnings
        )

    def get_document(self, publication_number: str) -> PatentDocument | None:
        return self.index.get(publication_number)

    def describe(self) -> dict:
        return {**super().describe(), "documents": self.index.count()}
