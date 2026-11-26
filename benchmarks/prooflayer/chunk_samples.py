"""Chunk and store the sample PDFs, and count what happened. No quality figure comes out of this.

    bash deploy/dev/pg.sh up
    .venv/bin/python -I benchmarks/prooflayer/chunk_samples.py data/samples/*/*.pdf

For each file: parse, chunk with the default settings, save into a new SQLite file and into a
throw-away PostgreSQL database (`prooflayer_bench`, dropped at the end), and then check, on
what the DATABASE gives back:

- does every chunk read back from the stored document at its spans (the promise of step 10);
- does saving the same file a second time leave every row count unchanged;
- storage round trips "by construction": a phrase copied out of a chunk must find that chunk
  by keyword search, and a chunk's own vector must find that chunk by vector search.

The last two say that what was stored can be found again. They say NOTHING about how good
retrieval is for a real question: the query was cut out of the answer. The vectors are random
numbers, not embeddings (no embedding model is wired in before step 11).

Without PostgreSQL the script still runs and says that half was not run.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import numpy as np
import sqlalchemy as sa

from prooflayer.chunk import StructureChunker, coverage, skipped_blocks
from prooflayer.ingest import PdfParser
from prooflayer.models import ChunkKind, chunk_problems
from prooflayer.store import SqliteStore, query_words

OUT = Path(__file__).resolve().parents[2] / "var" / "prooflayer" / "chunk"
# The local container of `deploy/dev/pg.sh`; its password is for that container only.
ADMIN_URL = os.environ.get(
    "PROOFLAYER_TEST_PG_URL", "postgresql+psycopg://prooflayer:prooflayer@127.0.0.1:8632/prooflayer"
)
BENCH_DATABASE = "prooflayer_bench"


def postgres_store():
    """A store on a freshly made database, or (None, reason) when PostgreSQL is not there."""
    from prooflayer.store.postgres import PostgresStore, upgrade

    admin = sa.create_engine(
        ADMIN_URL, isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 3}
    )
    try:
        with admin.connect() as conn:
            conn.execute(sa.text(f"DROP DATABASE IF EXISTS {BENCH_DATABASE} WITH (FORCE)"))
            conn.execute(sa.text(f"CREATE DATABASE {BENCH_DATABASE}"))
    except sa.exc.OperationalError as error:
        return None, str(error.orig).strip().splitlines()[0]
    finally:
        admin.dispose()
    url = sa.make_url(ADMIN_URL).set(database=BENCH_DATABASE).render_as_string(hide_password=False)
    upgrade(url)
    return PostgresStore(url), ""


def drop_bench_database() -> None:
    admin = sa.create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f"DROP DATABASE IF EXISTS {BENCH_DATABASE} WITH (FORCE)"))
    admin.dispose()


def check_store(store, document, chunks, vectors) -> dict:
    """Save twice, read back, and run the two round trips. Returns counts, never a verdict."""
    started = time.perf_counter()
    store.save_document(document, chunks)
    save_seconds = time.perf_counter() - started
    store.vector_index.add(chunks, vectors, collection=document.collection)
    first = store.counts()
    store.save_document(document, chunks)
    second = store.counts()

    stored_document = store.get_document(document.document_id)
    stored_chunks = store.chunks_of(document.document_id)
    problems = [p for c in stored_chunks for p in chunk_problems(c, stored_document)]

    # Keyword round trip: 8 words in a row from the middle of each text chunk long enough.
    tried = found_top1 = found_top5 = 0
    for chunk in stored_chunks:
        words = chunk.text.split()
        if chunk.kind is not ChunkKind.text or len(words) < 24:
            continue
        phrase = " ".join(words[len(words) // 2 : len(words) // 2 + 8])
        if len(query_words(phrase)) < 5:
            continue  # mostly numbers or symbols: not a fair query
        tried += 1
        hits = [h.chunk_id for h in store.keyword_index.search(phrase, top_k=5)]
        found_top1 += hits[:1] == [chunk.chunk_id]
        found_top5 += chunk.chunk_id in hits

    own_vector_first = 0
    for chunk, vector in zip(chunks, vectors):
        hits = store.vector_index.search(vector, top_k=1)
        own_vector_first += bool(hits) and hits[0].chunk_id == chunk.chunk_id

    return {
        "save_seconds": round(save_seconds, 3),
        "rows_after_first_save": first,
        "rows_unchanged_by_second_save": first == second,
        "chunks_read_back": len(stored_chunks),
        "chunk_problems_on_stored": len(problems),
        "document_equal_after_round_trip": stored_document == document,
        "keyword_round_trip": {"tried": tried, "top1": found_top1, "top5": found_top5},
        "vector_round_trip": {"tried": len(chunks), "own_vector_first": own_vector_first},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("pdfs", nargs="+", type=Path)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    chunker = StructureChunker()
    pg, pg_missing = postgres_store()
    if pg is None:
        print(f"PostgreSQL half NOT RUN: {pg_missing}", file=sys.stderr)
    rng = np.random.default_rng(10)
    results = []
    with tempfile.TemporaryDirectory() as folder:
        sqlite = SqliteStore(Path(folder) / "bench.sqlite3")
        for path in args.pdfs:
            data = path.read_bytes()
            started = time.perf_counter()
            document = PdfParser().parse(data, source_name=path.name, collection="samples")
            parse_seconds = time.perf_counter() - started
            started = time.perf_counter()
            chunks = chunker.chunk(document)
            chunk_seconds = time.perf_counter() - started
            sizes = [len(c.text) for c in chunks if c.kind is ChunkKind.text]
            vectors = rng.standard_normal((len(chunks), sqlite.dimension)).astype(np.float32)
            row = {
                "file": path.name,
                "pages": len(document.pages),
                "blocks": sum(len(p.blocks) for p in document.pages),
                "parse_seconds": round(parse_seconds, 2),
                "chunk_seconds": round(chunk_seconds, 3),
                "chunker": chunker.name,
                "chunks": len(chunks),
                "text_chunks": len(sizes),
                "table_chunks": len(chunks) - len(sizes),
                "oversize_table_chunks": sum(bool(c.metadata.get("oversize")) for c in chunks),
                "text_chunk_chars": {
                    "min": min(sizes),
                    "median": int(statistics.median(sizes)),
                    "max": max(sizes),
                    "under_200": sum(s < 200 for s in sizes),
                },
                "chunk_problems": sum(len(chunk_problems(c, document)) for c in chunks),
                "characters": coverage(document, chunks),
                "skipped_blocks": dict(Counter(s.reason for s in skipped_blocks(document))),
                "sqlite": check_store(sqlite, document, chunks, vectors),
                "postgres": check_store(pg, document, chunks, vectors) if pg else None,
            }
            results.append(row)
            print(json.dumps(row, indent=1))
        sqlite.close()
    if pg is not None:
        pg.close()
        drop_bench_database()
    target = OUT / "chunk_samples.json"
    target.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(
        f"written: {target.relative_to(Path.cwd()) if target.is_relative_to(Path.cwd()) else target}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
