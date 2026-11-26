"""Which of PostgreSQL's built-in ranking functions finds a chunk from a phrase cut out of it?

    bash deploy/dev/pg.sh up
    .venv/bin/python -I benchmarks/prooflayer/pg_rank_variants.py data/samples/*/*.pdf

PostgreSQL has no BM25. It has `ts_rank` (how often the query words occur) and `ts_rank_cd`
(how close together they occur), each with a "normalization" number that says how the length
of the text is taken into account. This script stores the sample papers once and asks the
same questions under each variant, with SQLite's BM25 beside them as the reference.

WHAT THE NUMBERS ARE: storage round trips BY CONSTRUCTION. Each query is 8 words in a row
copied from the middle of a chunk, and the count is how often that chunk comes back first, or
in the first 5. Neighbouring chunks overlap by up to 150 characters, so a phrase can truly be
in two chunks. This is a way to choose between built-in functions and to notice a broken
index. It is NOT a retrieval quality figure: real questions do not quote their answer.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from prooflayer.chunk import StructureChunker
from prooflayer.ingest import PdfParser
from prooflayer.models import ChunkKind
from prooflayer.store import SqliteStore, query_words

# `python -I` (used because the PDFs are other people's files) leaves the script's own folder
# off the import path. Put it back, so the helpers in chunk_samples.py can be imported.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from chunk_samples import OUT, drop_bench_database, postgres_store  # noqa: E402

WEIGHTS = "'{0.1, 0.2, 1.0, 1.0}'"
VARIANTS = {
    "ts_rank_cd, normalization 1": f"ts_rank_cd({WEIGHTS}, c.search, q.query, 1)",
    "ts_rank_cd, normalization 0": f"ts_rank_cd({WEIGHTS}, c.search, q.query, 0)",
    "ts_rank, normalization 0": f"ts_rank({WEIGHTS}, c.search, q.query, 0)",
    "ts_rank, normalization 1": f"ts_rank({WEIGHTS}, c.search, q.query, 1)",
    "ts_rank, normalization 2": f"ts_rank({WEIGHTS}, c.search, q.query, 2)",
    "ts_rank, normalization 32": f"ts_rank({WEIGHTS}, c.search, q.query, 32)",
}


def queries(chunks) -> list[tuple[str, str]]:
    """(chunk id, phrase) for every text chunk long enough to cut a fair phrase from."""
    found = []
    for chunk in chunks:
        words = chunk.text.split()
        if chunk.kind is not ChunkKind.text or len(words) < 24:
            continue
        phrase = " ".join(words[len(words) // 2 : len(words) // 2 + 8])
        if len(query_words(phrase)) >= 5:
            found.append((chunk.chunk_id, phrase))
    return found


def score(store, asked) -> dict[str, int]:
    top1 = top5 = 0
    for chunk_id, phrase in asked:
        hits = [h.chunk_id for h in store.keyword_index.search(phrase, top_k=5)]
        top1 += hits[:1] == [chunk_id]
        top5 += chunk_id in hits
    return {"queries": len(asked), "first": top1, "in_first_5": top5}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("pdfs", nargs="+", type=Path)
    args = parser.parse_args()
    pg, missing = postgres_store()
    if pg is None:
        print(f"NOT RUN: PostgreSQL is not reachable ({missing})", file=sys.stderr)
        return 1
    chunker = StructureChunker()
    asked: list[tuple[str, str]] = []
    results: dict[str, dict[str, int]] = {}
    with tempfile.TemporaryDirectory() as folder:
        sqlite = SqliteStore(Path(folder) / "rank.sqlite3")
        for path in args.pdfs:
            document = PdfParser(tables=False).parse(
                path.read_bytes(), source_name=path.name, collection="samples"
            )
            chunks = chunker.chunk(document)
            for store in (sqlite, pg):
                store.save_document(document, chunks)
            asked += queries(chunks)
        results["SQLite FTS5 bm25 (reference)"] = score(sqlite, asked)
        sqlite.close()
    for name, sql in VARIANTS.items():
        type(pg).RANK_SQL = sql
        results[name] = score(pg, asked)
    pg.close()
    drop_bench_database()
    for name, counts in results.items():
        print(
            f"{name:32s} first {counts['first']:3d}  in first 5 {counts['in_first_5']:3d}  of {counts['queries']}"
        )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pg_rank_variants.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
