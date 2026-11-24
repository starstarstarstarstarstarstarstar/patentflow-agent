"""Claim-phrase search over the art index: FTS5 BM25, vectors, or both fused (reciprocal rank).

Ranking unit is the paragraph; results are grouped by document so each hit is one reference with
its best paragraph(s) and the printed paragraph number, ready to cite.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from patentflow.artsearch.store import ArtStore, Hit, _fts_token, cpc_like, fts_or, query_terms

RRF_K = 60


@dataclass
class DocResult:
    rank: int
    pub_no: str
    doc_type: str
    title: str
    pub_date: str | None
    score: float
    paras: list[Hit] = field(default_factory=list)
    ranks: dict[str, int] = field(default_factory=dict)  # method -> document rank in that list


def _filter_sql(cpc: list[str] | None, before: str | None, after: str | None) -> tuple[str, list]:
    sql, args = "", []
    if before:
        sql += " AND d.pub_date < ?"
        args.append(before)
    if after:
        sql += " AND d.pub_date >= ?"
        args.append(after)
    if cpc:
        ors = " OR ".join("c.code LIKE ?" for _ in cpc)
        sql += f" AND EXISTS (SELECT 1 FROM doc_cpc c WHERE c.doc_id = d.id AND ({ors}))"
        args += [cpc_like(x) for x in cpc]
    return sql, args


def fts_paragraphs(
    store: ArtStore, query: str, *, cpc=None, before=None, after=None, limit: int = 2000
) -> list[Hit]:
    match = fts_or(query_terms(query))
    if not match:
        return []
    fsql, fargs = _filter_sql(cpc, before, after)
    rows = store.db.execute(
        f"""SELECT p.id, d.id, d.pub_no, d.doc_type, d.title, d.pub_date, p.section, p.num, p.text,
                   bm25(para_fts) AS s
            FROM para_fts JOIN paras p ON p.id = para_fts.rowid JOIN docs d ON d.id = p.doc_id
            WHERE para_fts MATCH ? {fsql}
            ORDER BY s LIMIT ?""",
        [match, *fargs, limit],
    ).fetchall()
    hits = [
        Hit(
            doc_id=r[1],
            pub_no=r[2],
            doc_type=r[3],
            title=r[4],
            pub_date=r[5],
            para_id=r[0],
            section=r[6],
            num=r[7],
            text=r[8],
            score=-r[9],
            via=["fts"],
        )
        for r in rows
    ]
    return coverage_rerank(store, query_terms(query), hits)


def _term_matcher(term: str) -> re.Pattern:
    if re.fullmatch(r"[0-9.]+", term):
        return re.compile(r"(?<![0-9.])" + re.escape(term) + r"(?![0-9])")
    stem = term[:5] if len(term) > 5 else term
    return re.compile(r"\b" + re.escape(stem), re.IGNORECASE)


def coverage_rerank(store: ArtStore, terms: list[str], hits: list[Hit]) -> list[Hit]:
    """Reweight BM25 by how much of the query (IDF-weighted) a paragraph covers.

    An OR query lets a paragraph that repeats two common words ("porous membrane") outrank one
    that holds most of the claim's distinct terms. Coverage = sum of IDF of the query terms the
    paragraph contains / sum of IDF of all query terms; the score is BM25 x coverage^2.
    """
    if len(terms) < 2 or not hits:
        return hits
    n = store.db.execute("SELECT COUNT(*) FROM paras").fetchone()[0] or 1
    idf = {}
    for t in terms:
        df = store.db.execute(
            "SELECT COUNT(*) FROM para_fts WHERE para_fts MATCH ?", (_fts_token(t),)
        ).fetchone()[0]
        idf[t] = math.log(1 + n / (1 + df))
    total = sum(idf.values()) or 1.0
    pats = {t: _term_matcher(t) for t in terms}
    for h in hits:
        cov = sum(idf[t] for t, pat in pats.items() if pat.search(h.text)) / total
        h.score *= cov * cov
    hits.sort(key=lambda h: -h.score)
    return hits


def _cpc_ok(cpc_str: str, prefixes: list[str] | None) -> bool:
    if not prefixes:
        return True
    codes = cpc_str.split()
    for p in prefixes:
        like = cpc_like(p)
        pat = re.escape(like.rstrip("%")).replace("%", ".*")
        if any(re.match(pat, c) for c in codes):
            return True
    return False


def vector_paragraphs(
    store: ArtStore,
    vindex,
    encoder,
    query: str,
    *,
    cpc=None,
    before=None,
    after=None,
    limit: int = 2000,
) -> list[Hit]:
    q = encoder.encode([query])[0]
    cands = vindex.search(q, k=limit)
    rows = store.para_rows([pid for pid, _ in cands])
    out = []
    for pid, sim in cands:
        r = rows.get(pid)
        if r is None:  # paragraph replaced by a later revision of its week
            continue
        doc_id, pub_no, doc_type, title, pub_date, section, num, text, cpc_str = r
        if before and not (pub_date and pub_date < before):
            continue
        if after and not (pub_date and pub_date >= after):
            continue
        if not _cpc_ok(cpc_str or "", cpc):
            continue
        out.append(
            Hit(doc_id, pub_no, doc_type, title, pub_date, pid, section, num, text, sim, ["vec"])
        )
    return out


def group_by_doc(hits: list[Hit], per_doc: int = 2) -> list[tuple[int, list[Hit]]]:
    """Ordered (doc_id, best paragraphs) in order of each document's best paragraph."""
    order: list[int] = []
    best: dict[int, list[Hit]] = {}
    for h in hits:
        if h.doc_id not in best:
            best[h.doc_id] = []
            order.append(h.doc_id)
        if len(best[h.doc_id]) < per_doc:
            best[h.doc_id].append(h)
    return [(d, best[d]) for d in order]


def art_search(
    store: ArtStore,
    query: str,
    *,
    mode: str = "fts",
    cpc: list[str] | None = None,
    before: str | None = None,
    after: str | None = None,
    k: int = 20,
    vec_dir: Path | None = None,
    vindex=None,
    encoder=None,
) -> list[DocResult]:
    lists: dict[str, list[tuple[int, list[Hit]]]] = {}
    if mode in ("fts", "hybrid"):
        lists["fts"] = group_by_doc(
            fts_paragraphs(store, query, cpc=cpc, before=before, after=after)
        )
    if mode in ("vector", "hybrid"):
        if vindex is None:
            from patentflow.artsearch.vectors import QueryEncoder, VectorIndex

            if vec_dir is None or not VectorIndex.available(vec_dir):
                raise RuntimeError(
                    "no vector index: run the GPU embedding and `patentflow art-vectors` first"
                )
            vindex = VectorIndex(vec_dir)
            encoder = encoder or QueryEncoder()
        lists["vec"] = group_by_doc(
            vector_paragraphs(store, vindex, encoder, query, cpc=cpc, before=before, after=after)
        )

    fused: dict[int, DocResult] = {}
    for method, docs in lists.items():
        for rank, (doc_id, hits) in enumerate(docs, start=1):
            h0 = hits[0]
            r = fused.get(doc_id)
            if r is None:
                r = fused[doc_id] = DocResult(0, h0.pub_no, h0.doc_type, h0.title, h0.pub_date, 0.0)
            r.score += 1.0 / (RRF_K + rank)
            r.ranks[method] = rank
            for h in hits:
                if all(h.para_id != p.para_id for p in r.paras):
                    r.paras.append(h)
                else:
                    for p in r.paras:
                        if p.para_id == h.para_id and method not in p.via:
                            p.via.append(method)
    ranked = sorted(fused.values(), key=lambda r: -r.score)[:k]
    for i, r in enumerate(ranked, start=1):
        r.rank = i
        # paragraph shown first = the one ranked best by the method that ranked this doc best
        best_method = min(r.ranks, key=r.ranks.get)
        r.paras.sort(key=lambda p: (best_method not in p.via, -len(p.via)))
        r.paras = r.paras[:2]
    return ranked


# ------------------------------------------------------------------ display

_WORD = re.compile(r"[A-Za-z0-9]+")


def snippet(text: str, query: str, width: int = 320) -> str:
    """A window of the paragraph around the densest cluster of query words (prefix match)."""
    if len(text) <= width:
        return text
    stems = {t[:5] for t in query_terms(query) if len(t) > 2}
    pos = [m.start() for m in _WORD.finditer(text) if m.group().lower()[:5] in stems]
    if not pos:
        return text[:width].rstrip() + " …"
    best, best_n = pos[0], 0
    for p in pos:
        n = sum(1 for q in pos if p <= q < p + width)
        if n > best_n:
            best, best_n = p, n
    start = max(0, best - width // 6)
    start = text.rfind(" ", 0, start) + 1 if start else 0
    end = min(len(text), start + width)
    return ("… " if start else "") + text[start:end].strip() + (" …" if end < len(text) else "")


def format_results(results: list[DocResult], query: str, *, full: bool = False) -> str:
    lines = []
    grants = False
    for r in results:
        grants |= r.doc_type == "grant"
        how = ", ".join(f"{m} #{n}" for m, n in sorted(r.ranks.items()))
        lines.append(
            f"{r.rank:>2}. {r.pub_no:<16} {r.pub_date or '?':<10}  {r.doc_type:<5}  {r.title}"
        )
        for p in r.paras:
            body = p.text if full else snippet(p.text, query)
            lines.append(f"    {p.pinpoint:<9} {body}")
        lines.append(f"    ({how})")
    if grants:
        lines.append(
            "Note: for granted patents the [nnnn] is the paragraph number in the USPTO XML. "
            "Printed grants are cited by column:line, which the XML does not carry."
        )
    return "\n".join(lines)
