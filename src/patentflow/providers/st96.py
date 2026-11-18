"""WIPO ST.96 patent publication parser (namespace-agnostic).

USPTO bulk files have long used the ST.36-based "Red Book" DTDs (us-patent-application-v4.x).
USPTO is moving its XML products toward WIPO ST.96. This parser keys on ST.96 *local* element
names (InventionTitle, Abstract, Description, Claims, P, ClaimText, PublicationNumber, ...)
and ignores namespace prefixes, so it tolerates USPTO's own `uspat:` extension namespace.

Status: written against the ST.96 element vocabulary and tested on a hand-made ST.96-shaped
test file only. It has NOT yet been run against a real USPTO ST.96 bulk file; run
`patentflow inspect-bulk <file>` on a real weekly file to check coverage before relying on it.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from xml.etree import ElementTree as ET

from patentflow.schemas import Passage, PatentDocument

_WS = re.compile(r"\s+")

ROOTS = {
    "PatentPublication",
    "PatentApplicationPublication",
    "PatentGrant",
    "PatentGrantPublication",
    "PatentDocument",
}


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def is_st96(root: ET.Element) -> bool:
    ns = root.tag[1:].split("}")[0] if root.tag.startswith("{") else ""
    return local(root.tag) in ROOTS or "ST96" in ns or "uspto:patent" in ns


def _iter(el: ET.Element, name: str):
    return (e for e in el.iter() if local(e.tag) == name)


def _first(el: ET.Element | None, *names: str) -> ET.Element | None:
    if el is None:
        return None
    for n in names:
        found = next(_iter(el, n), None)
        if found is not None:
            return found
    return None


def _text(el: ET.Element | None) -> str:
    return _WS.sub(" ", "".join(el.itertext())).strip() if el is not None else ""


def _attr(el: ET.Element, name: str) -> str | None:
    for k, v in el.attrib.items():
        if local(k) == name:
            return v
    return None


def _date(s: str) -> date | None:
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _party_name(el: ET.Element) -> str:
    org = _text(_first(el, "OrganizationStandardName", "OrganizationName"))
    if org:
        return org
    first = _text(_first(el, "FirstName", "GivenName"))
    last = _text(_first(el, "LastName", "FamilyName"))
    if first or last:
        return " ".join(x for x in (first, last) if x)
    return _text(_first(el, "PersonFullName", "EntityName", "Name"))


def parse_st96(root: ET.Element, source: str = "") -> PatentDocument | None:
    pub = _first(
        root,
        "PublicationIdentification",
        "PatentPublicationIdentification",
        "PatentDocumentIdentification",
    )
    if pub is None:
        return None
    country = _text(_first(pub, "IPOfficeCode")) or "US"
    number = _text(_first(pub, "PublicationNumber", "PatentNumber", "DocumentNumber"))
    kind = _text(_first(pub, "PatentDocumentKindCode", "KindCode"))
    if not number:
        return None
    is_grant = kind.startswith("B")
    if is_grant:
        number = number.lstrip("0") or number
    pn = f"{country}{number}{kind}"

    appl = _first(root, "ApplicationIdentification")
    prio_dates = [
        _date(_text(d))
        for pc in _iter(root, "PriorityClaim")
        for d in pc.iter()
        if local(d.tag) in ("FilingDate", "PriorityClaimDate")
    ]

    def parties(name: str) -> list[str]:
        return [n for n in (_party_name(p) for p in _iter(root, name)) if n]

    assignees = parties("Assignee") or parties("Applicant")

    cpc: list[str] = []
    for c in _iter(root, "CPCClassification"):
        parts = [
            _text(_first(c, t))
            for t in ("CPCSection", "Class", "Subclass", "MainGroup", "Subgroup")
        ]
        if all(parts[:4]):
            cpc.append(f"{parts[0]}{parts[1]}{parts[2]}{parts[3]}/{parts[4] or '00'}")

    passages: list[Passage] = []

    def add(section: str, text: str, tag: str) -> None:
        if text:
            passages.append(
                Passage(passage_id=f"{pn}:{tag}", publication_number=pn, section=section, text=text)
            )

    abstract = _first(root, "Abstract")
    if abstract is not None:
        for i, p in enumerate(_iter(abstract, "P")):
            add("abstract", _text(p), f"abs{i + 1}")
    desc = _first(root, "Description")
    if desc is not None:
        for i, p in enumerate(_iter(desc, "P")):
            num = _attr(p, "pNumber") or _attr(p, "num") or f"{i + 1:04d}"
            add("description", _text(p), f"[{num}]")
    for i, c in enumerate(_iter(root, "Claim")):
        num = (_attr(c, "claimNumber") or _text(_first(c, "ClaimNumber")) or str(i + 1)).lstrip("0")
        body = " ".join(_text(t) for t in c if local(t.tag) == "ClaimText") or _text(c)
        add("claims", body, f"claim{num or i + 1}")

    pub_date = _date(_text(_first(pub, "PublicationDate", "GrantDate")))
    return PatentDocument(
        publication_number=pn,
        title=_text(_first(root, "InventionTitle")),
        publication_date=pub_date,
        filing_date=_date(_text(_first(appl, "FilingDate"))) if appl is not None else None,
        priority_date=min((d for d in prio_dates if d), default=None),
        assignees=list(dict.fromkeys(assignees)),
        inventors=parties("Inventor"),
        cpc=list(dict.fromkeys(cpc)),
        provider="uspto_bulk_xml",
        notes=f"Parsed (ST.96) from USPTO bulk file {source}" if source else "Parsed (ST.96)",
        passages=passages,
    )
