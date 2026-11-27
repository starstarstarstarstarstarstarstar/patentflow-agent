"""SQLite FTS5 index over patent documents and passages (BM25 ranking).

Used for the offline corpus, for locally indexed USPTO bulk XML, and for ranking passages
inside a run. No embeddings: keyword BM25 is transparent and good enough for patent
vocabulary; an embedding re-ranker can be added behind `rank_passages` later.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from patentflow.schemas import Passage, PatentDocument, SearchQuery

_TOKEN = re.compile(r"[\w]+", re.UNICODE)


def fts_phrase(term: str) -> str | None:
    """Turn a user/model term into a safe FTS5 phrase (tokens only, no operators)."""
    toks = _TOKEN.findall(term.lower())
    if not toks:
        return None
    return '"' + " ".join(toks) + '"'


def build_match(any_terms: list[str], all_terms: list[str]) -> str | None:
    any_p = [p for p in (fts_phrase(t) for t in any_terms) if p]
    all_p = [p for p in (fts_phrase(t) for t in all_terms) if p]
    parts: list[str] = []
    if any_p:
        parts.append("(" + " OR ".join(any_p) + ")")
    parts.extend(all_p)
    return " AND ".join(parts) if parts else None


# The compact layout, for many weeks of bulk text. The full layout stores each document's text
# three times (the JSON, the document search table, the passage search table): about 3.1 GB for
# one weekly file. Compact stores the JSON once, keeps only the search index for documents
# (`content=''`) and has no passage table. An FTS5 table without content cannot give back the
# publication number, so its rows are matched to `documents` by a number we declare ourselves
# (`id INTEGER PRIMARY KEY`; SQLite may renumber an undeclared one).
_COMPACT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS documents (
      id INTEGER PRIMARY KEY,
      publication_number TEXT NOT NULL UNIQUE,
      doc_json TEXT NOT NULL
    );
    CREATE VIRTUAL TABLE IF NOT EXISTS doc_fts USING fts5(
      publication_number UNINDEXED, title, body,
      content = '', contentless_delete = 1,
      tokenize = 'porter unicode61 remove_diacritics 2'
    );
"""


class CorpusIndex:
    def __init__(self, path: Path | str = ":memory:", *, compact: bool = False):
        """`compact` only matters for a new file; an existing file keeps its own layout."""
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        row = self.db.execute("SELECT sql FROM sqlite_master WHERE name = 'doc_fts'").fetchone()
        self.compact = compact if row is None else "contentless_delete" in row[0]
        if compact and not self.compact:
            raise ValueError(f"{path} already has the full layout; use a new file for compact")
        if self.compact:
            self.db.executescript(_COMPACT_SCHEMA)
            return
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
              publication_number TEXT PRIMARY KEY,
              doc_json TEXT NOT NULL
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS doc_fts USING fts5(
              publication_number UNINDEXED, title, body,
              tokenize = 'porter unicode61 remove_diacritics 2'
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS passage_fts USING fts5(
              passage_id UNINDEXED, publication_number UNINDEXED, section UNINDEXED, text,
              tokenize = 'porter unicode61 remove_diacritics 2'
            );
            """
        )

    # ------------------------------------------------------------------ writes
    def add(self, doc: PatentDocument) -> None:
        if self.compact:
            self._add_compact(doc)
            return
        pn = doc.publication_number
        cur = self.db.cursor()
        # FTS5 cannot index publication_number, so these DELETEs scan the whole table. Run them
        # only when the document is already present; otherwise a fresh ingest is quadratic
        # (8,116 documents took ~55 min before this check).
        exists = cur.execute(
            "SELECT 1 FROM documents WHERE publication_number = ?", (pn,)
        ).fetchone()
        if exists:
            cur.execute("DELETE FROM doc_fts WHERE publication_number = ?", (pn,))
            cur.execute("DELETE FROM passage_fts WHERE publication_number = ?", (pn,))
        cur.execute("INSERT OR REPLACE INTO documents VALUES (?, ?)", (pn, doc.model_dump_json()))
        body = " ".join(p.text for p in doc.passages)
        cur.execute("INSERT INTO doc_fts VALUES (?, ?, ?)", (pn, doc.title, body))
        cur.executemany(
            "INSERT INTO passage_fts VALUES (?, ?, ?, ?)",
            [(p.passage_id, pn, p.section, p.text) for p in doc.passages],
        )
        self.db.commit()

    def _add_compact(self, doc: PatentDocument) -> None:
        pn = doc.publication_number
        cur = self.db.cursor()
        old = cur.execute("SELECT id FROM documents WHERE publication_number = ?", (pn,)).fetchone()
        if old:
            cur.execute("DELETE FROM doc_fts WHERE rowid = ?", old)
            cur.execute("DELETE FROM documents WHERE id = ?", old)
        cur.execute(
            "INSERT INTO documents (publication_number, doc_json) VALUES (?, ?)",
            (pn, doc.model_dump_json()),
        )
        body = " ".join(p.text for p in doc.passages)
        cur.execute(
            "INSERT INTO doc_fts (rowid, publication_number, title, body) VALUES (?, ?, ?, ?)",
            (cur.lastrowid, pn, doc.title, body),
        )
        self.db.commit()

    def add_many(self, docs: list[PatentDocument]) -> int:
        for d in docs:
            self.add(d)
        return len(docs)

    # ------------------------------------------------------------------ reads
    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]

    def get(self, publication_number: str) -> PatentDocument | None:
        row = self.db.execute(
            "SELECT doc_json FROM documents WHERE publication_number = ?", (publication_number,)
        ).fetchone()
        return PatentDocument.model_validate_json(row[0]) if row else None

    def search(self, q: SearchQuery) -> list[PatentDocument]:
        match = build_match(q.any_terms, q.all_terms)
        if not match:
            return []
        on = (
            "d.id = doc_fts.rowid"
            if self.compact
            else "d.publication_number = doc_fts.publication_number"
        )
        rows = self.db.execute(
            f"""SELECT d.doc_json, bm25(doc_fts, 0.0, 3.0, 1.0) AS score
               FROM doc_fts JOIN documents d ON {on}
               WHERE doc_fts MATCH ? ORDER BY score LIMIT ?""",
            (match, max(q.limit * 5, 50)),
        ).fetchall()
        docs: list[tuple[PatentDocument, float]] = []
        for doc_json, score in rows:
            d = PatentDocument.model_validate_json(doc_json)
            if not _passes_filters(d, q):
                continue
            docs.append((d, -score))  # bm25: lower is better
        docs = docs[: q.limit]
        if docs:
            hi = max(s for _, s in docs)
            lo = min(s for _, s in docs)
            for d, s in docs:
                d.relevance = round(1.0 if hi == lo else 0.2 + 0.8 * (s - lo) / (hi - lo), 3)
        return [d for d, _ in docs]

    def rank_passages(self, publication_number: str, terms: list[str], limit: int) -> list[str]:
        """Passage ids of one document ordered by BM25 against the plan's terms."""
        match = build_match(terms, [])
        if not match:
            return []
        if self.compact:  # no passage table on disk: rank this one document in memory
            doc = self.get(publication_number)
            if doc is None:
                return []
            one = CorpusIndex()
            one.add(doc)
            return one.rank_passages(publication_number, terms, limit)
        rows = self.db.execute(
            """SELECT passage_id FROM passage_fts
               WHERE passage_fts MATCH ? AND publication_number = ?
               ORDER BY bm25(passage_fts) LIMIT ?""",
            (match, publication_number, limit),
        ).fetchall()
        return [r[0] for r in rows]


def _passes_filters(d: PatentDocument, q: SearchQuery) -> bool:
    when = d.publication_date or d.filing_date
    if q.date_from and (when is None or when < q.date_from):
        return False
    if q.date_to and (when is None or when > q.date_to):
        return False
    if q.assignee:
        needle = q.assignee.lower()
        if not any(needle in a.lower() for a in d.assignees):
            return False
    return True


def load_fixture_documents(path: Path) -> tuple[dict, list[PatentDocument]]:
    """Load the JSON fixture corpus. Passage ids are assigned deterministically."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    docs = []
    for d in raw["documents"]:
        pn = d["publication_number"]
        passages = [
            Passage(
                passage_id=f"{pn}:{i + 1:03d}",
                publication_number=pn,
                section=p["section"],
                text=p["text"],
                partial=p.get("partial", False),
            )
            for i, p in enumerate(d.get("passages", []))
        ]
        docs.append(
            PatentDocument(
                publication_number=pn,
                title=d["title"],
                publication_date=d.get("publication_date"),
                priority_date=d.get("priority_date"),
                filing_date=d.get("filing_date"),
                assignees=d.get("assignees", []),
                inventors=d.get("inventors", []),
                cpc=d.get("cpc", []),
                source_url=d.get("source_url"),
                provider="offline",
                is_fixture=True,
                retrieved_at=raw.get("retrieved_at"),
                machine_translation=d.get("machine_translation", False),
                notes=d.get("notes"),
                passages=passages,
            )
        )
    meta = {k: v for k, v in raw.items() if k != "documents"}
    return meta, docs
