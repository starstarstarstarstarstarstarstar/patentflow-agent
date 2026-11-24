# Art search: a local full-text prior-art index with citation trails

`patentflow art-search` finds the paragraphs of US patent documents that match a claim phrase and
prints each hit with a pinpoint (`[0023]`, `claim 3`, `Abstract`). `patentflow cites` lists the
references on the face of a patent, the indexed documents that cite it, or (for a journal article)
its references and citing works from OpenAlex.

## What is indexed

Scope (CPC, any inventive or additional code on the document):

- whole subclasses C01B (incl. C01B 3, 32, 39), C01G, C02F, C25B
- main groups B01D 61, 67, 69, 71 and B01J 20, 21, 23, 29, 35, 37

Sources, from the USPTO ODP bulk products, one weekly file at a time:

| product | what | weeks | scanned | kept (in scope) |
|---|---|---|---|---|
@@TABLE@@

Index on disk: @@DISK@@. Downloads are deleted after each week; the zips are never kept.

## Use

```bash
patentflow art-search "MXene layer vacuum filtered onto a porous support at 0.5 MPa" --before 2023-08-29 -k 20
patentflow art-search "zeolite membrane CO2 CH4" --cpc B01D71 --cpc B01D67 --mode fts --full
patentflow cites "US 2019/0344222"            # backward: references of it (or of its grant)
patentflow cites "US 2019/0344222" --forward  # indexed documents that cite it
patentflow cites 10.1016/j.seppur.2020.117604 # OpenAlex references of an article
patentflow cites 10.1016/j.seppur.2020.117604 --forward   # OpenAlex citing works
patentflow art-stats
```

- `--before` is strictly before the publication date (use the effective filing date of the
  application under examination). `--after` is on or after.
- `--cpc` takes a prefix: `C02F`, `B01D69`, `B01D69/12`. Repeat for OR.
- `--mode`: `fts` (BM25 over paragraphs, porter stemming), `vector` (bge-small-en-v1.5
  embeddings), `hybrid` (reciprocal-rank fusion of the two document rankings). The default is
  hybrid when the vector index exists, else fts.
- Results are grouped per document (best two paragraphs each, `--full` prints them whole).
- `--json` for machine output.

OpenAlex calls send a generic User-Agent and no email address or other personal data.

## How it is built, and how to resume

```bash
# 1. Harvest (detached, resumable: weeks marked done in the index are skipped; failed weeks retried)
var/artsearch/harvest_launch.sh   # wraps: patentflow art-harvest --products APPXML,PTGRXML --from 2020-01-01 --to 2026-11-24 --workers 3
#    log var/artsearch/harvest.log, pid var/artsearch/harvest.pid, ends with HARVEST_DONE
# 2. Embed paragraphs on the GPU (system python3 with torch + transformers; incremental)
python3 -P src/patentflow/artsearch/embed_bulk.py --index var/artsearch/art.sqlite3 --out var/artsearch/vec
# 3. Build the vector index (needs `pip install -e .[artsearch]`)
patentflow art-vectors
```

`var/artsearch/post_harvest.sh` runs steps 2 and 3 after the harvest PID exits (log `post.log`,
ends with `POST_DONE`). To add new weeks later, rerun step 1 with a later `--to`, then steps 2
and 3 (embedding only adds paragraphs above the last embedded id).

Each weekly zip is downloaded into its own directory under `var/artsearch/dl/`, streamed as
bytes, split at each XML declaration, filtered on CPC before and after parsing, and deleted.
The XML is parsed without DTDs or external entities; nothing in the downloads is executed. All
documents of a week and its `done` row commit in one transaction, so a crash loses at most the
weeks in flight. The harvester stops scheduling when free disk falls under 40 GB.

## Acceptance results

@@RESULTS@@

## Known gaps

- Coverage starts 2020-01-02. Anything published before 2020 is found only as a citation
  (e.g. Han US 2019/0344222 itself is not indexed; documents citing it are).
- Pre-grant publications carry no reference list in the USPTO XML. A publication's backward
  trail comes from its own grant, when that grant is in the index.
- Forward citations are within the index only (in-scope grants of 2020 onward). It is not a
  complete forward-citation search.
- Grant pinpoints are the XML paragraph numbers. Printed grants are cited by column and line,
  which the XML does not carry; the search output says so when a grant is listed.
- Unnumbered paragraphs (tables, some lists carry `num="0000"`) print as
  `(unnumbered, after [0041])`.
- Only US documents. Foreign art and non-patent literature are not in the full-text index
  (NPL is reachable through `cites` on a DOI).
- Vectors: bge-small-en-v1.5, the first 256 tokens of each paragraph; paragraphs under 40
  characters are not embedded (they are still in FTS). The vector index is approximate
  (IVF-PQ shortlist, exact re-scoring of the shortlist).
- Date and CPC filters on vector hits are applied after the vector shortlist, so a narrow filter
  in `vector` mode can return fewer than k documents; `fts` and `hybrid` are not affected for
  the FTS side.
- CPC scope is the codes printed on the document at publication; later reclassification is not
  reflected.
