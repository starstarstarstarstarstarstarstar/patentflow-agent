"""Citation trails: backward (references on the face of a grant) and forward (who in the corpus cites it).

Only granted patents carry a reference list in the USPTO XML (<us-references-cited>); pre-grant
publications do not. So a publication's backward trail comes from its own grant, found through
the grant's <related-publication> or the shared application number, when that grant is indexed.
Forward citations are limited to the indexed corpus (in-scope grants of the harvested weeks).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from patentflow.artsearch.extract import parse_user_number
from patentflow.artsearch.openalex import find_doi
from patentflow.artsearch.store import ArtStore


@dataclass
class Trail:
    query_key: str
    family: list[tuple[str, str, str | None, str]] = field(
        default_factory=list
    )  # pub_no,type,date,title
    backward_patents: list[dict] = field(default_factory=list)
    backward_npl: list[dict] = field(default_factory=list)
    forward: list[dict] = field(default_factory=list)
    family_keys: list[str] = field(default_factory=list)


def family(store: ArtStore, key: str) -> tuple[list[int], set[str]]:
    q = store.db.execute
    ids = {r[0] for r in q("SELECT id FROM docs WHERE key = ?", (key,))}
    ids |= {r[0] for r in q("SELECT doc_id FROM related WHERE pub_key = ?", (key,))}
    appls = {r[0] for i in ids for r in q("SELECT appl_no FROM docs WHERE id = ?", (i,)) if r[0]}
    for a in appls:
        ids |= {r[0] for r in q("SELECT id FROM docs WHERE appl_no = ?", (a,))}
    keys = {key} | {r[0] for i in ids for r in q("SELECT key FROM docs WHERE id = ?", (i,))}
    keys |= {r[0] for i in ids for r in q("SELECT pub_key FROM related WHERE doc_id = ?", (i,))}
    return sorted(ids), keys


def trail(store: ArtStore, number: str) -> Trail:
    key = parse_user_number(number)
    ids, keys = family(store, key)
    t = Trail(query_key=key, family_keys=sorted(keys))
    q = store.db.execute
    for i in ids:
        r = q("SELECT pub_no, doc_type, pub_date, title FROM docs WHERE id = ?", (i,)).fetchone()
        t.family.append(r)
        for kind, ck, country, num, dk, name, date, cat, text in q(
            "SELECT kind, cited_key, country, number, doc_kind, name, date, category, text"
            " FROM cites WHERE doc_id = ? ORDER BY rowid",
            (i,),
        ):
            if kind == "patent":
                hit = q("SELECT pub_no FROM docs WHERE key = ? LIMIT 1", (ck,)).fetchone()
                t.backward_patents.append(
                    {
                        "key": ck,
                        "number": f"{country} {num} {dk}".strip(),
                        "name": name,
                        "date": date,
                        "category": cat,
                        "in_index": hit[0] if hit else None,
                        "from": r[0],
                    }
                )
            else:
                t.backward_npl.append(
                    {"text": text, "category": cat, "doi": find_doi(text), "from": r[0]}
                )
    if keys:
        marks = ",".join("?" * len(keys))
        own = set(ids)
        for doc_id, pub_no, date, title, cat, ck in q(
            f"SELECT d.id, d.pub_no, d.pub_date, d.title, c.category, c.cited_key FROM cites c"
            f" JOIN docs d ON d.id = c.doc_id WHERE c.cited_key IN ({marks})"
            f" ORDER BY d.pub_date, d.pub_no",
            sorted(keys),
        ):
            if doc_id in own:
                continue
            t.forward.append(
                {"pub_no": pub_no, "date": date, "title": title, "category": cat, "cited_as": ck}
            )
    return t


def format_trail(t: Trail, *, forward: bool) -> str:
    out = [f"query {t.query_key}"]
    if t.family:
        out.append("in index: " + "; ".join(f"{p} ({ty}, {d})" for p, ty, d, _ in t.family))
        out.append(f"title: {t.family[0][3]}")
    else:
        out.append("not in the index (outside the harvested weeks or the CPC scope)")
    if forward:
        out.append(
            f"\nFORWARD: {len(t.forward)} indexed document(s) cite {', '.join(t.family_keys)}"
        )
        for f in t.forward:
            out.append(f"  {f['date']}  {f['pub_no']:<16} [{f['category']}]  {f['title']}")
        return "\n".join(out)
    if not t.backward_patents and not t.backward_npl:
        if any(ty == "grant" for _, ty, _, _ in t.family):
            out.append("\nBACKWARD: the grant lists no references")
        else:
            out.append(
                "\nBACKWARD: none on file. Pre-grant publications carry no reference list; "
                "only an indexed grant of the same application would."
            )
    else:
        out.append(
            f"\nBACKWARD: {len(t.backward_patents)} patent document(s), "
            f"{len(t.backward_npl)} non-patent"
        )
        for c in t.backward_patents:
            tag = f"  [in index: {c['in_index']}]" if c["in_index"] else ""
            out.append(
                f"  {c['number']:<22} {c['name'] or '':<24} {(c['date'] or '')[:6]}  "
                f"[{c['category']}]{tag}"
            )
        for c in t.backward_npl:
            doi = f"  doi:{c['doi']}" if c["doi"] else ""
            out.append(f"  NPL [{c['category']}] {c['text'][:220]}{doi}")
    out.append(f"\nforward citations in the index: {len(t.forward)} (use --forward to list)")
    return "\n".join(out)
