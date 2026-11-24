"""Turn one weekly USPTO full-text file (APPXML ipa*.zip or PTGRXML ipg*.zip) into art-search records.

Streams the zip as bytes, splits it at each `<?xml` declaration, runs a cheap byte-level CPC
prefilter, and fully parses only documents that may be in scope. Parsing reuses the Red Book
parser in `providers.uspto_bulk` (no DTD or external entity is ever loaded) and adds what that
parser does not keep: printed paragraph numbers, application number, related publication, and the
references cited on the face of a grant.

The files are untrusted data. Nothing in them is executed; they are only read as XML text.
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from patentflow.artsearch.scope import any_in_scope, raw_maybe_in_scope
from patentflow.providers.uspto_bulk import _text, parse_redbook, split_concatenated

_DECL = b"<?xml"
_CHUNK = 1 << 24  # 16 MB


@dataclass
class Para:
    section: str  # abstract | description | claims
    num: str  # printed paragraph number ("0023"), claim number ("3"), or abstract index ("1")
    text: str


@dataclass
class Citation:
    kind: str  # patent | npl
    key: str  # normalized patent key (US10183879, US20190344222, EP1930293) or "" for NPL
    country: str = ""
    number: str = ""
    doc_kind: str = ""
    name: str = ""
    date: str = ""
    category: str = ""  # cited by examiner | cited by applicant | ...
    text: str = ""  # NPL string


@dataclass
class ArtDoc:
    pub_no: str  # US20240123456A1 / US11999999B2
    key: str  # US20240123456 / US11999999 (kind dropped)
    doc_type: str  # app | grant
    title: str
    pub_date: str | None
    filing_date: str | None
    priority_date: str | None
    appl_no: str
    cpc: list[str]
    assignees: list[str]
    related_pub_keys: list[str] = field(default_factory=list)  # grant -> its earlier publication
    paras: list[Para] = field(default_factory=list)
    citations: list[Citation] = field(default_factory=list)


# ------------------------------------------------------------------ number normalization

_NONALNUM = re.compile(r"[^A-Z0-9]")


def patent_key(country: str, number: str) -> str:
    """Normalize a cited or indexed number to COUNTRY+NUMBER with no kind code.

    US pre-grant publications are 4-digit year + 7 digits (2019/0344222 -> US20190344222);
    US patents lose leading zeros (US 010183879 -> US10183879, D0634567 -> USD634567).
    """
    c = _NONALNUM.sub("", (country or "").upper())
    n = _NONALNUM.sub("", (number or "").upper())
    if c == "US":
        m = re.fullmatch(r"(19|20)(\d{2})(\d{5,7})", n)
        if m and len(n) >= 10:
            return f"US{m.group(1)}{m.group(2)}{int(m.group(3)):07d}"
        m = re.fullmatch(r"(RE|PP|D|H|T)?0*(\d+)", n)
        if m:
            return f"US{m.group(1) or ''}{m.group(2)}"
    return c + n


_KIND_TAIL = re.compile(r"(A1|A2|A9|B1|B2|B3|E|E1|S|S1|P2|P3|H1)$")


def parse_user_number(s: str) -> str:
    """User input -> key. 'US 2019/0344222 A1' -> US20190344222; '10,183,879' -> US10183879."""
    t = s.strip().upper().replace(",", "")
    m = re.match(r"^([A-Z]{2})?\s*(.*)$", t)
    country = (m.group(1) if m else None) or "US"
    rest = m.group(2) if m else t
    rest = re.sub(r"\s+", "", rest)
    m = re.fullmatch(r"((?:19|20)\d{2})/?(\d{5,7})([A-Z]\d?)?", rest)
    if country == "US" and m:
        return f"US{m.group(1)}{int(m.group(2)):07d}"
    rest = _KIND_TAIL.sub("", _NONALNUM.sub("", rest))
    return patent_key(country, rest)


# ------------------------------------------------------------------ streaming split


def iter_raw_documents(path: Path) -> Iterator[bytes]:
    """Yield each XML document of a weekly zip/xml as bytes, reading 16 MB at a time."""
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if name.lower().endswith(".xml"):
                    with zf.open(name) as fh:
                        yield from _split_stream(fh)
    else:
        with path.open("rb") as fh:
            yield from _split_stream(fh)


def _split_stream(fh) -> Iterator[bytes]:
    buf = b""
    while True:
        chunk = fh.read(_CHUNK)
        if not chunk:
            break
        buf += chunk
        start = 0
        while True:
            nxt = buf.find(_DECL, start + 1)
            if nxt < 0:
                break
            if nxt > start:
                yield buf[start:nxt]
            start = nxt
        buf = buf[start:]
    if buf.strip():
        yield buf


# ------------------------------------------------------------------ parsing


def _num_of(p: ET.Element, fallback: int) -> str:
    n = p.get("num")
    return n if n else str(fallback)


def parse_raw(raw: bytes, source: str = "") -> ArtDoc | None:
    """Parse one raw document. Returns None when unparseable, not a utility doc, or out of scope."""
    if not raw_maybe_in_scope(raw):
        return None
    text = raw.decode("utf-8", errors="replace")
    chunks = list(split_concatenated(text))
    if not chunks:
        return None
    try:
        root = ET.fromstring(chunks[0])
    except ET.ParseError:
        return None
    return doc_from_root(root, source)


def doc_from_root(
    root: ET.Element, source: str = "", *, require_scope: bool = True
) -> ArtDoc | None:
    base = parse_redbook(root, source)
    if base is None:
        return None
    if require_scope and not any_in_scope(base.cpc):
        return None
    is_grant = root.tag == "us-patent-grant"
    bib = root.find(
        "us-bibliographic-data-grant" if is_grant else "us-bibliographic-data-application"
    )
    pub = bib.find("publication-reference/document-id")
    appl = bib.find("application-reference/document-id")
    key = patent_key(_text(pub.find("country")) or "US", _text(pub.find("doc-number")))

    paras: list[Para] = []
    for i, p in enumerate(root.findall("abstract//p")):
        t = _text(p)
        if t:
            paras.append(Para("abstract", str(i + 1), t))
    prev = ""
    for i, p in enumerate(root.findall("description//p")):
        t = _text(p)
        num = _num_of(p, i + 1)
        if num.strip("0") == "":
            # Tables and some lists carry num="0000": no printed number of their own. Record the
            # printed paragraph they follow ("~0041") so the pinpoint stays honest.
            num = f"~{prev}" if prev else "~"
        else:
            prev = num
        if t:
            paras.append(Para("description", num, t))
    for i, c in enumerate(root.findall("claims/claim")):
        t = _text(c)
        if t:
            paras.append(Para("claims", (c.get("num") or "").lstrip("0") or str(i + 1), t))

    related: list[str] = []
    for d in bib.findall("us-related-documents/related-publication/document-id"):
        related.append(patent_key(_text(d.find("country")) or "US", _text(d.find("doc-number"))))

    cits: list[Citation] = []
    refs = bib.find("us-references-cited")
    if refs is None:
        refs = bib.find("references-cited")
    if refs is not None:
        for c in refs:
            cat = _text(c.find("category"))
            pc = c.find("patcit")
            if pc is not None:
                d = pc.find("document-id")
                if d is None:
                    continue
                country = _text(d.find("country"))
                number = _text(d.find("doc-number"))
                cits.append(
                    Citation(
                        kind="patent",
                        key=patent_key(country, number),
                        country=country,
                        number=number,
                        doc_kind=_text(d.find("kind")),
                        name=_text(d.find("name")),
                        date=_text(d.find("date")),
                        category=cat,
                    )
                )
                continue
            npl = c.find("nplcit")
            if npl is not None:
                t = _text(npl.find("othercit")) or _text(npl)
                if t:
                    cits.append(Citation(kind="npl", key="", category=cat, text=t))

    def iso(d) -> str | None:
        return d.isoformat() if d else None

    return ArtDoc(
        pub_no=base.publication_number,
        key=key,
        doc_type="grant" if is_grant else "app",
        title=base.title,
        pub_date=iso(base.publication_date),
        filing_date=iso(base.filing_date),
        priority_date=iso(base.priority_date),
        appl_no=_text(appl.find("doc-number")) if appl is not None else "",
        cpc=base.cpc,
        assignees=base.assignees,
        related_pub_keys=related,
        paras=paras,
        citations=cits,
    )


def iter_file(path: Path) -> Iterator[tuple[int, ArtDoc | None]]:
    """(1, doc-or-None) per raw document; the 1 lets callers count documents scanned."""
    src = Path(path).name
    for raw in iter_raw_documents(path):
        yield 1, parse_raw(raw, src)
