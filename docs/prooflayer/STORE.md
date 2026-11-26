# ProofLayer storage: SQLite and PostgreSQL behind one interface

Code: `src/prooflayer/store/`. Tests: `tests/test_prooflayer_store.py` (38: 16 run on both
back ends, 6 on one). Built in step 10 of the portfolio build, 2026-11-26.

## In plain words

A store keeps three things: documents (with their pages), chunks, and answers. It also keeps
two search indexes over the chunks: one by words, one by vectors. There are two stores that
behave the same from the outside:

| | `SqliteStore` | `PostgresStore` |
| --- | --- | --- |
| For | tests, local use, zero set-up | the web service |
| Is | one file (or memory) | a server; here the container `prooflayer-pg`, port 8632 |
| Keyword index | FTS5 table, ranked by BM25 | `tsvector` column + GIN index, ranked by `ts_rank` (NOT BM25) |
| Vectors | float32 bytes in a column; every search reads all of them (exact) | pgvector column `vector(384)` + HNSW index (approximate on large tables) |
| Tables made by | the store itself when it opens the file | Alembic migration `0001` |

```python
from prooflayer.store import SqliteStore
store = SqliteStore("var/prooflayer.sqlite3")        # or SqliteStore(":memory:")

from prooflayer.store.postgres import PostgresStore, upgrade
upgrade(url)                                          # run the migrations (safe to repeat)
store = PostgresStore(url)                            # postgresql+psycopg://user:password@host:port/db

store.save_document(document, chunks)                 # rows + keyword entries, one transaction
store.keyword_index.search("sintered pellet", top_k=5)
store.vector_index.add(chunks, vectors, collection="default")
store.vector_index.search(vector, top_k=5, where=SearchFilter(collection="default"))
```

Local PostgreSQL: `bash deploy/dev/pg.sh up` (also `down`, `status`, `url`, `destroy`).
Image `pgvector/pgvector:pg16` (PostgreSQL 16.16, pgvector 0.8.7 when this was written).
The container listens on 127.0.0.1 only; its user name and password are for local use.

## The tables

```
documents        one row per document (id, collection, title, file name, sha256, parser, ...)
  pages          one row per page: `text` (the ruler all offsets point into) + blocks and tables as JSON
  chunks         one row per chunk: `text`, the heading path as one line, the rest as JSON, a checksum
    chunk_vectors    one row per chunk that has a vector
answers          one row per stored answer, as JSON
  answer_sources     which chunks of which documents an answer shows
(SQLite only) chunk_fts    the FTS5 keyword index;   store_meta   layout version and vector length
(PostgreSQL only) chunks.search    the tsvector keyword index;   alembic_version
```

`pages`, `chunks` and `chunk_vectors` point at their parent with `ON DELETE CASCADE`: the
database removes them when the parent row goes.

Because the page text is a plain column, a citation can be checked with SQL alone:
`SELECT substr(text, char_start + 1, char_end - char_start) FROM pages WHERE ...`. A test
does exactly that for every span of every chunk, on both back ends, with accented letters,
a superscript and an emoji in the text (a database that counted bytes would fail it).

## The rules, each with a test

1. **One call, one transaction.** A save that fails half way leaves nothing behind
   (the test breaks the keyword step on purpose and counts the rows: all zero).
2. **The store refuses a chunk whose text is not at its spans**, and a chunk of another
   document. The check is `chunk_problems`, the same one the chunker's tests use.
3. **The same file twice makes no duplicates.** A document id is made from the collection
   and the sha256 of the file's bytes (`ids.document_id_for`), so the second save finds the
   first. Chunks whose checksum did not change are left alone, WITH their vectors, so
   nothing has to be embedded again. The document keeps the time it was first stored.
4. **Saving a document with other chunks replaces the old ones** together with their
   keyword entries, their vectors, and every stored answer that shows one of them.
5. **Deleting a document takes along** its pages, chunks, keyword entries, vectors and the
   answers that quote it, and nothing of any other document.
6. **The same file in two collections is two documents.** In the web service a collection
   will belong to one user; one user's upload must never replace another's row.
7. **A search query is plain words.** `query_words` keeps letters, digits and underscores
   and both back ends search for "any of these words". A question with quote marks,
   brackets or `AND` in it cannot be a syntax error or reach the database as an operator.
8. **Vectors are scaled to length 1 on the way in**; a wrong shape, a zero vector, a
   non-finite number, a chunk that is not stored and a wrong collection are refused.

## Why two index objects and not one class

The spec of step 07 expected one class to be the `Store`, the `KeywordIndex` and the
`VectorIndex`. That cannot be written: both index interfaces have a method called `add` and
one called `search`, with different arguments. So the store hands out `store.keyword_index`
and `store.vector_index`. They share the store's connection, and `save_document` writes the
keyword entries in the same transaction as the rows (`docs/DECISIONS.md` entry 14).

## What was measured, and what it is worth

All of it by `benchmarks/prooflayer/chunk_samples.py` and `pg_rank_variants.py` on the three
sample papers (214 chunks), 2026-11-26.

**Read-back (the promise of this step).** On both back ends, for all three papers: the
document read from the database equals the document that was saved; 214 of 214 stored chunks
read back from the stored document at their spans; a second save of the same file left every
row count unchanged.

**Round trips by construction.** These show that what was stored can be found again. They
are NOT retrieval quality: each query is 8 words copied out of the chunk it should find.
Neighbouring chunks overlap, so a phrase can truly be in two chunks.

| Check | SQLite | PostgreSQL |
| --- | --- | --- |
| a phrase from a chunk finds that chunk first | 188 of 203 | 180 of 203 |
| ... in the first 5 | 202 of 203 | 197 of 203 |
| a chunk's own vector finds that chunk first (random vectors, not embeddings) | 214 of 214 | 214 of 214 |
| seconds to save one paper (84, 95, 35 chunks) | 0.010, 0.021, 0.005 | 0.037, 0.049, 0.019 |

**Choosing PostgreSQL's ranking.** PostgreSQL has no BM25. Its built-in choices were tried
on the same phrases (tables switched off in this run, so 202 phrases):

| Ranking | finds the chunk first | in the first 5 |
| --- | --- | --- |
| SQLite FTS5 `bm25` (reference) | 190 | 201 |
| `ts_rank_cd`, normalization 1 (the first choice, replaced) | 98 | 160 |
| `ts_rank_cd`, normalization 0 | 93 | 155 |
| `ts_rank`, normalization 0 | 173 | 196 |
| **`ts_rank`, normalization 1 (taken)** | **180** | **197** |
| `ts_rank`, normalization 2 | 122 | 185 |
| `ts_rank`, normalization 32 | 173 | 196 |

The first choice, `ts_rank_cd`, found the right chunk first in under half the cases. It
rewards query words that stand close together anywhere, and with an "any of these words"
query two common words side by side beat six rare words spread out. `ts_rank` with
normalization 1 is the default now (`PostgresStore.RANK_SQL`). This was a choice between
built-in functions on three papers, tuned on phrases copied from the answer. Whether SQLite
or PostgreSQL retrieves better for real questions is open until the retrieval step runs
both through EvalBench.

## Limits (read before relying on it)

- **The two back ends do not rank alike.** Same hits, possibly another order. A result
  measured on SQLite is not a result for PostgreSQL.
- **SQLite vector search reads every vector on every search.** Exact, and fine for
  thousands of chunks. Not timed at scale: no figure exists for a large store.
- **HNSW is approximate.** On the 214 test vectors every search was exact; that says
  nothing about recall on a large table. The store asks pgvector to keep scanning until
  enough rows pass a filter (`hnsw.iterative_scan`, needs pgvector 0.8 or newer).
- **The vector length is fixed at 384** in migration `0001` (the embedding model of decision
  D4). Another model length needs a new migration and every vector worked out again. A
  SQLite file remembers its length and refuses to open with another.
- **SQLite has no migrations.** A file made by another layout version is refused with a
  message; the fix is a new file and a fresh ingest.
- **PostgreSQL text cannot hold the zero character.** A page whose text contains one fails
  to save there (SQLite takes it). No sample page had one; nothing strips it, because
  changing the page text would move every offset.
- **Deleting a document deletes the stored answers that quote it.** That is deliberate (an
  answer must not point at text that is gone) but it means there is no history of answers
  about deleted documents.
- **No access control here.** A collection is a label. The web service step adds users and
  checks them; this layer would hand any collection to any caller.
- **Concurrency was not tested.** One process, one call at a time. Two writers saving the
  same document at the same moment have not been tried.
- **`CREATE EXTENSION vector` needs a role that may create extensions.** The local
  container's role may. A managed database may want it created by an administrator first.
- **CI does not run the PostgreSQL half yet.** Without the container those tests skip with
  the reason printed. A skip is not a pass; the deployment step adds the service container.
