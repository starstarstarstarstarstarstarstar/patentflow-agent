"""Turn file-wrapper XML (USPTO ST.96 Office actions, applicant replies, claim sets) into
citable passages.

Each file-wrapper document becomes one `PatentDocument`, so the rest of the pipeline
(extraction, quote verification, reports) works on prosecution text exactly as it does on
patent text: a fact cites one passage of one document and must quote it verbatim.

Three root elements are handled (checked against live documents 2026-11-20):
- `OutgoingDocument`  Office actions: paragraphs (`P`), numbered items (`LI`), headings
- `IncomingDocument`  applicant remarks: OCR text in `P` and `Heading`
- `ClaimsDocument`    one `Claim` per claim, with `Ins`/`Del` marking amended text
"""

from __future__ import annotations

import re
from datetime import date
from xml.etree import ElementTree as ET

from patentflow.prosecution.fetch import WrapperDocument
from patentflow.schemas import Passage, PatentDocument

SECTION_BY_KIND = {
    "office_action": "office_action",
    "allowance": "office_action",
    "remarks": "applicant_remarks",
    "claims": "claims",
}
BLOCKS = {"P", "LI", "Heading", "TableRow"}
SKIP = {
    "DocumentMetadata",
    "BoundaryDataBag",
    "BoundaryData",
    "BoundaryDataReference",
    "SpannedBoundaryData",
    "FormParagraphNumber",
    "FormParagraphCategory",
    "RelatedFormParagraph",
    "Image",
}
MIN_BLOCK_CHARS = 25
REMARKS_PASSAGE_CHARS = 1500
_WS = re.compile(r"\s+")
CHANGED_STATUS = re.compile(r"amended|new|cancel|withdrawn", re.IGNORECASE)


def local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _clean(text: str) -> str:
    return _WS.sub(" ", text).strip()


def _inline_text(el: ET.Element, *, drop: frozenset[str] = frozenset()) -> str:
    """Text of `el` without the text of nested block elements, skipped elements or `drop` tags.

    Inline children are joined with no separator: OCR output splits words across elements
    ("Of" + "fi" + "ce"), and subscripts follow their base ("ZrO" + "2").
    """
    parts = [el.text or ""]
    for child in el:
        name = local(child.tag)
        if name and name not in SKIP and name not in BLOCKS and name not in drop:
            parts.append(_inline_text(child, drop=drop))
        elif name in BLOCKS:
            parts.append(" ")
        parts.append(child.tail or "")
    return "".join(parts)


def _blocks(el: ET.Element):
    """Yield (tag, text) for every block element in document order, innermost separately."""
    name = local(el.tag)
    if name in SKIP:
        return
    if name in BLOCKS:
        text = _clean(_inline_text(el))
        if text:
            yield name, text
    for child in el:
        yield from _blocks(child)


def _merge_ocr_blocks(blocks: list[tuple[str, str]]) -> list[str]:
    """Join the short OCR paragraphs of an applicant paper into passages of readable size.

    Scanned replies arrive one printed line or paragraph per element, often cut mid-sentence.
    A quote must sit inside one passage, so consecutive blocks are joined up to
    REMARKS_PASSAGE_CHARS. A heading always starts a new passage.
    """
    out: list[str] = []
    cur = ""
    for name, text in blocks:
        if cur and (name == "Heading" or len(cur) + len(text) > REMARKS_PASSAGE_CHARS):
            out.append(cur)
            cur = ""
        cur = f"{cur} {text}".strip()
    if cur:
        out.append(cur)
    return out


def _descendants(el: ET.Element, name: str):
    return [d for d in el.iter() if local(d.tag) == name]


def _claim_passages(root: ET.Element, pub: str) -> list[Passage]:
    out: list[Passage] = []
    used: dict[str, int] = {}
    for claim in _descendants(root, "Claim"):
        number = (
            _clean("".join(_descendants(claim, "ClaimNumber")[0].itertext()))
            if (_descendants(claim, "ClaimNumber"))
            else ""
        )
        status = _clean(
            " ".join("".join(s.itertext()) for s in _descendants(claim, "ClaimStatusCategory"))
        )
        texts = _descendants(claim, "ClaimText")
        body = _clean(" ".join(_inline_text(t, drop=frozenset({"Del"})) for t in texts))
        added = [_clean("".join(i.itertext())) for t in texts for i in _descendants(t, "Ins")]
        removed = [_clean("".join(d.itertext())) for t in texts for d in _descendants(t, "Del")]
        added, removed = [a for a in added if a], [r for r in removed if r]
        depends = any(_descendants(t, "ClaimReference") for t in texts)
        if len(body) < 8:
            continue
        # Keep what moves prosecution: independent claims and claims this paper changed.
        if depends and not (added or removed or CHANGED_STATUS.search(status)):
            continue
        if added:
            body += " [Text added by this amendment: " + "; ".join(f'"{a}"' for a in added) + "]"
        if removed:
            body += (
                " [Text deleted by this amendment: " + "; ".join(f'"{r}"' for r in removed) + "]"
            )
        key = number or str(len(out) + 1)
        used[key] = used.get(key, 0) + 1
        suffix = f"-{used[key]}" if used[key] > 1 else ""
        out.append(
            Passage(
                passage_id=f"{pub}:claim{key}{suffix}",
                publication_number=pub,
                section="claims",
                text=body,
            )
        )
    return out


def parse_wrapper_xml(xml: bytes, pub: str, kind: str) -> list[Passage]:
    root = ET.fromstring(xml)
    if local(root.tag) == "ClaimsDocument" or kind == "claims":
        return _claim_passages(root, pub)
    section = SECTION_BY_KIND.get(kind, "office_action")
    out: list[Passage] = []
    seen: set[str] = set()
    blocks = list(_blocks(root))
    texts = _merge_ocr_blocks(blocks) if section == "applicant_remarks" else [t for _, t in blocks]
    for text in texts:
        if len(text) < MIN_BLOCK_CHARS or text in seen:
            continue
        seen.add(text)
        out.append(
            Passage(
                passage_id=f"{pub}:p{len(out) + 1}",
                publication_number=pub,
                section=section,
                text=text,
            )
        )
    return out


def _iso(s: str) -> date | None:
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def to_documents(
    wrapper: list[WrapperDocument], *, title: str = "", applicants: list[str] | None = None
) -> list[PatentDocument]:
    """One PatentDocument per file-wrapper document, oldest first.

    The identifier is `APP<number>-<code>-<date>` (with `-2`, `-3` when one day holds several
    documents of the same code). Documents the API offers only as PDF come back with no
    passages, so a report can say that their text was not available to cite.
    """
    out: list[PatentDocument] = []
    counts: dict[str, int] = {}
    for w in wrapper:
        base = f"APP{w.application_number}-{w.code}-{w.official_date}"
        counts[base] = counts.get(base, 0) + 1
        pub = base if counts[base] == 1 else f"{base}-{counts[base]}"
        passages = parse_wrapper_xml(w.xml, pub, w.kind) if w.xml else []
        who = {"INCOMING": "filed by the applicant", "OUTGOING": "issued by the USPTO"}.get(
            w.direction, ""
        )
        out.append(
            PatentDocument(
                publication_number=pub,
                title=f"{w.description} ({w.official_date})" + (f", {who}" if who else ""),
                publication_date=_iso(w.official_date),
                assignees=list(applicants or []),
                provider="uspto_file_wrapper",
                source_url=f"https://data.uspto.gov/patent-file-wrapper/search/details/{w.application_number}/documents",
                notes=(f"Application {w.application_number}: {title}. " if title else "")
                + ("" if w.xml else "Offered as PDF only; no text to cite."),
                passages=passages,
            )
        )
    return out
