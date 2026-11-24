"""SQLite store for the art-search index: documents, paragraphs (FTS5), CPC codes, citations, weeks.

One paragraph per row with its printed number, so every hit is pinpoint-ready ([0023], claim 3).
Paragraph text is stored once; `para_fts` is an external-content FTS5 index over it, kept in
sync by triggers. Citations are stored as normalized keys so backward and forward lookups are
plain indexed equality queries.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from patentflow.artsearch.extract import ArtDoc
from patentflow.artsearch.scope import split_cpc

SCHEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS docs (
  id INTEGER PRIMARY KEY,
  pub_no TEXT NOT NULL UNIQUE,
  key TEXT NOT NULL,
  doc_type TEXT NOT NULL,
  title TEXT,
  pub_date TEXT,
  filing_date TEXT,
  priority_date TEXT,
  appl_no TEXT,
  cpc TEXT,
  assignees TEXT,
  source TEXT
);
CREATE INDEX IF NOT EXISTS docs_key ON docs(key);
CREATE INDEX IF NOT EXISTS docs_appl ON docs(appl_no);
CREATE INDEX IF NOT EXISTS docs_date ON docs(pub_date);
CREATE TABLE IF NOT EXISTS doc_cpc (doc_id INTEGER NOT NULL, code TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS doc_cpc_doc ON doc_cpc(doc_id, code);
CREATE INDEX IF NOT EXISTS doc_cpc_code ON doc_cpc(code);
CREATE TABLE IF NOT EXISTS related (doc_id INTEGER NOT NULL, pub_key TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS related_doc ON related(doc_id);
CREATE INDEX IF NOT EXISTS related_key ON related(pub_key);
CREATE TABLE IF NOT EXISTS paras (
  id INTEGER PRIMARY KEY,
  doc_id INTEGER NOT NULL,
  section TEXT NOT NULL,
  num TEXT NOT NULL,
  text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS paras_doc ON paras(doc_id);
CREATE VIRTUAL TABLE IF NOT EXISTS para_fts USING fts5(
  text, content='paras', content_rowid='id',
  tokenize = 'porter unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS paras_ai AFTER INSERT ON paras BEGIN
  INSERT INTO para_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS paras_ad AFTER DELETE ON paras BEGIN
  INSERT INTO para_fts(para_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TABLE IF NOT EXISTS cites (
  doc_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  cited_key TEXT,
  country TEXT, number TEXT, doc_kind TEXT, name TEXT, date TEXT, category TEXT, text TEXT
);
CREATE INDEX IF NOT EXISTS cites_doc ON cites(doc_id);
CREATE INDEX IF NOT EXISTS cites_key ON cites(cited_key);
CREATE TABLE IF NOT EXISTS weeks (
  file_name TEXT PRIMARY KEY,
  product TEXT, week TEXT, status TEXT,
  scanned INTEGER, kept INTEGER, bytes INTEGER,
  started TEXT, finished TEXT, error TEXT
);
"""


@dataclass
class Hit:
    doc_id: int
    pub_no: str
    doc_type: str
    title: str
    pub_date: str | None
    para_id: int
    section: str
    num: str
    text: str
    score: float
    via: list[str] = field(default_factory=list)

    @property
    def pinpoint(self) -> str:
        if self.section == "claims":
            return f"claim {self.num}"
        if self.section == "abstract":
            return "Abstract"
        if self.num.startswith("~"):
            return f"(unnumbered, after [{self.num[1:]}])" if len(self.num) > 1 else "(unnumbered)"
        return f"[{self.num}]"


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ArtStore:
    def __init__(self, path: Path | str, *, readonly: bool = False):
        self.path = str(path)
        if readonly:
            self.db = sqlite3.connect(
                f"file:{self.path}?mode=ro", uri=True, check_same_thread=False
            )
        else:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=60)
            self.db.executescript(SCHEMA)
        self.db.execute("PRAGMA busy_timeout = 60000")

    def close(self) -> None:
        self.db.close()

    # ------------------------------------------------------------------ writes
    def _delete_doc(self, cur: sqlite3.Cursor, doc_id: int) -> None:
        cur.execute("DELETE FROM paras WHERE doc_id = ?", (doc_id,))
        for t in ("doc_cpc", "related", "cites"):
            cur.execute(f"DELETE FROM {t} WHERE doc_id = ?", (doc_id,))
        cur.execute("DELETE FROM docs WHERE id = ?", (doc_id,))

    def add_doc(self, d: ArtDoc, source: str = "", cur: sqlite3.Cursor | None = None) -> int:
        cur = cur or self.db.cursor()
        old = cur.execute("SELECT id FROM docs WHERE pub_no = ?", (d.pub_no,)).fetchone()
        if old:
            self._delete_doc(cur, old[0])
        cur.execute(
            "INSERT INTO docs (pub_no, key, doc_type, title, pub_date, filing_date, priority_date,"
            " appl_no, cpc, assignees, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                d.pub_no,
                d.key,
                d.doc_type,
                d.title,
                d.pub_date,
                d.filing_date,
                d.priority_date,
                d.appl_no,
                " ".join(d.cpc),
                json.dumps(d.assignees),
                source,
            ),
        )
        doc_id = cur.lastrowid
        cur.executemany(
            "INSERT INTO doc_cpc VALUES (?, ?)", [(doc_id, c.replace(" ", "")) for c in d.cpc]
        )
        cur.executemany(
            "INSERT INTO related VALUES (?, ?)", [(doc_id, k) for k in d.related_pub_keys]
        )
        cur.executemany(
            "INSERT INTO paras (doc_id, section, num, text) VALUES (?,?,?,?)",
            [(doc_id, p.section, p.num, p.text) for p in d.paras],
        )
        cur.executemany(
            "INSERT INTO cites VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    doc_id,
                    c.kind,
                    c.key or None,
                    c.country,
                    c.number,
                    c.doc_kind,
                    c.name,
                    c.date,
                    c.category,
                    c.text,
                )
                for c in d.citations
            ],
        )
        return doc_id

    def add_week(
        self,
        file_name: str,
        product: str,
        week: str,
        docs: list[ArtDoc],
        scanned: int,
        nbytes: int,
        started: str,
    ) -> None:
        """All documents of one weekly file and its `done` row commit in ONE transaction."""
        cur = self.db.cursor()
        cur.execute("BEGIN")
        try:
            for d in docs:
                self.add_doc(d, file_name, cur)
            cur.execute(
                "INSERT OR REPLACE INTO weeks VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    file_name,
                    product,
                    week,
                    "done",
                    scanned,
                    len(docs),
                    nbytes,
                    started,
                    now(),
                    None,
                ),
            )
            cur.execute("COMMIT")
        except BaseException:
            cur.execute("ROLLBACK")
            raise

    def mark_week(
        self, file_name: str, product: str, week: str, status: str, error: str = ""
    ) -> None:
        self.db.execute(
            "INSERT INTO weeks (file_name, product, week, status, started, error) VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(file_name) DO UPDATE SET status=excluded.status, error=excluded.error",
            (file_name, product, week, status, now(), error[:2000]),
        )
        self.db.commit()

    def done_weeks(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT file_name FROM weeks WHERE status = 'done'")}

    # ------------------------------------------------------------------ reads
    def stats(self) -> dict:
        q = self.db.execute
        out = {
            "documents": q("SELECT COUNT(*) FROM docs").fetchone()[0],
            "applications": q("SELECT COUNT(*) FROM docs WHERE doc_type='app'").fetchone()[0],
            "grants": q("SELECT COUNT(*) FROM docs WHERE doc_type='grant'").fetchone()[0],
            "paragraphs": q("SELECT MAX(id) FROM paras").fetchone()[0] or 0,
            "patent_citations": q("SELECT COUNT(*) FROM cites WHERE kind='patent'").fetchone()[0],
            "npl_citations": q("SELECT COUNT(*) FROM cites WHERE kind='npl'").fetchone()[0],
        }
        for prod, n, first, last, scanned in q(
            "SELECT product, COUNT(*), MIN(week), MAX(week), SUM(scanned) FROM weeks"
            " WHERE status='done' GROUP BY product"
        ):
            out[f"weeks_{prod}"] = {"files": n, "first": first, "last": last, "scanned": scanned}
        out["failed_weeks"] = [
            r[0] for r in q("SELECT file_name FROM weeks WHERE status = 'failed'")
        ]
        return out

    def doc_by_key(self, key: str) -> list[sqlite3.Row]:
        self.db.row_factory = sqlite3.Row
        try:
            return self.db.execute("SELECT * FROM docs WHERE key = ?", (key,)).fetchall()
        finally:
            self.db.row_factory = None

    def para_rows(self, ids: list[int]) -> dict[int, tuple]:
        """para id -> (doc_id, pub_no, doc_type, title, pub_date, section, num, text, cpc)."""
        out: dict[int, tuple] = {}
        for i in range(0, len(ids), 900):
            chunk = ids[i : i + 900]
            marks = ",".join("?" * len(chunk))
            for row in self.db.execute(
                f"SELECT p.id, d.id, d.pub_no, d.doc_type, d.title, d.pub_date, p.section, p.num,"
                f" p.text, d.cpc FROM paras p JOIN docs d ON d.id = p.doc_id WHERE p.id IN ({marks})",
                chunk,
            ):
                out[row[0]] = row[1:]
        return out


# ------------------------------------------------------------------ FTS query building

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "and",
        "or",
        "in",
        "on",
        "at",
        "to",
        "for",
        "by",
        "with",
        "from",
        "into",
        "onto",
        "as",
        "is",
        "are",
        "be",
        "been",
        "being",
        "that",
        "this",
        "these",
        "those",
        "which",
        "wherein",
        "whereby",
        "thereof",
        "therein",
        "said",
        "such",
        "comprising",
        "comprises",
        "comprise",
        "including",
        "includes",
        "include",
        "having",
        "has",
        "have",
        "it",
        "its",
        "at",
        "least",
        "one",
        "more",
        "than",
        "about",
        "approximately",
        "method",
        "process",
        "system",
        "apparatus",
        "device",
    ]
)
_TOK = re.compile(r"[A-Za-z0-9]+(?:\.[0-9]+)?")


def query_terms(text: str) -> list[str]:
    """Content words of a claim phrase, lower-case, de-duplicated, numbers kept ("0.5" -> "0 5")."""
    out: list[str] = []
    for t in _TOK.findall(text):
        t = t.lower()
        if t in STOPWORDS or (len(t) == 1 and not t.isdigit()):
            continue
        if t not in out:
            out.append(t)
    return out


def _fts_token(t: str) -> str:
    # FTS5 splits "0.5" into "0" and "5"; a quoted phrase keeps them adjacent.
    return '"' + " ".join(re.findall(r"[a-z0-9]+", t)) + '"'


def fts_or(terms: list[str]) -> str | None:
    toks = [_fts_token(t) for t in terms]
    return " OR ".join(toks) if toks else None


def fts_and(terms: list[str]) -> str | None:
    toks = [_fts_token(t) for t in terms]
    return " AND ".join(toks) if toks else None


def cpc_like(prefix: str) -> str:
    code = re.sub(r"\s+", "", prefix.upper())
    parts = split_cpc(code)
    if parts and parts[1] is not None and "/" not in code:
        # "B01D69" must not match B01D691/..: anchor the main group with the slash.
        return f"{parts[0]}{parts[1]}/%"
    return code + "%"
