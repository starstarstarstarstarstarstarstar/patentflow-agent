"""Storage: documents, chunks, answers and the two search indexes, in SQLite or PostgreSQL.

    from prooflayer.store import SqliteStore
    store = SqliteStore("var/prooflayer.sqlite3")
    store.save_document(document, chunks)             # rows + keyword entries, one transaction
    store.keyword_index.search("sintered pellet", top_k=5)
    store.vector_index.add(chunks, vectors, collection="default")

`PostgresStore` is imported from `prooflayer.store.postgres` (it needs Alembic and a database
driver, which a program that only uses SQLite should not have to load).
What is stored where, and what was measured: `docs/prooflayer/STORE.md`.
"""

from __future__ import annotations

from prooflayer.store.base import SqlStore, StoreKeywordIndex, StoreVectorIndex, query_words
from prooflayer.store.schema import DEFAULT_VECTOR_DIMENSION, STORE_SCHEMA_VERSION
from prooflayer.store.sqlite import SqliteStore

__all__ = [
    "DEFAULT_VECTOR_DIMENSION",
    "STORE_SCHEMA_VERSION",
    "SqlStore",
    "SqliteStore",
    "StoreKeywordIndex",
    "StoreVectorIndex",
    "query_words",
]
