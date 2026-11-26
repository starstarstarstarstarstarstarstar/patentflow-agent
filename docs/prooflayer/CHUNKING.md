# ProofLayer chunking: how a document is cut, and what is left out

Code: `src/prooflayer/chunk/structure.py`. Tests: `tests/test_prooflayer_chunk.py` (33).
Built in step 10 of the portfolio build, 2026-11-26.

## What a chunk is, in plain words

A search index and a model both want pieces of a few hundred words, not a whole document.
A chunk is one such piece. The rule that makes ProofLayer different from "split the text
every 1000 characters" is this:

**Every character of a chunk is a character of a page, and the chunk says which ones.**

A chunk holds a list of spans. A span is a page number and two character offsets into that
page's text. The chunk's text is exactly the text at its spans, joined by a line break.
Nothing is added (no heading in front, no "..." between pieces). So when a model quotes six
words from a chunk, the engine can point at those six words on the page.

The check is one function, `models.chunk_problems(chunk, document)`: it cuts the spans out
of the document and compares. An empty list means the chunk is sound. The store runs the
same check before it saves anything.

## How `StructureChunker` cuts

```
StructureChunker(max_chars=1200, overlap_chars=150)      name: structure/1:1200:150
```

1. **Headings are context, not text.** A heading block is not copied into any chunk. It is
   remembered, and each chunk carries the headings above it in `heading_path`, outermost
   first. A heading of the same or a higher level closes the ones below it. The code that
   builds the text to embed (step 11) may join `heading_path` and `text`; the chunk itself
   never does. The keyword index stores the heading path as its own searchable column.
2. **Paragraphs under the same headings are packed together** until `max_chars` is reached.
   A page break does not end a chunk: a paragraph that continues on the next page stays
   with its section, and the chunk then has spans on two pages.
3. **A paragraph longer than the limit is cut** after the last sentence end in reach, else
   at the last space in reach, else exactly at the limit. A cut in the first half of the
   reach is not taken (it would leave a crumb).
4. **Overlap.** When a chunk is closed because it is full, the next one begins with the end
   of the one before: at most `overlap_chars` characters, starting at a whole word. The
   overlap is page text with its own span. `metadata["overlap_chars"]` says how many
   characters at the start of a chunk repeat the one before. No overlap is carried across a
   heading or a table. The size limit always wins: the overlap shrinks, down to none, when
   the next piece would not fit beside it.
5. **A table is never mixed with paragraphs.** A table that fits is one chunk with one span.
   A longer table is cut between rows; every piece begins with the header rows, and each row
   is its own span, so one row can be cited alone. `metadata` holds `header_rows`,
   `first_row`, `last_row`, `header_repeated`, the `caption` when the parser found one, and
   `oversize: true` when a single row is longer than the limit (the row is kept whole).
   A header that takes more than half the limit is not repeated.
6. **Patent XML sections.** The parser names the part a block is in (abstract, description,
   claims). The section starts the heading path, and a new section clears the headings.

## What is left out, and how you can see it

Two kinds of block are in no chunk:

| Reason | What it is | Why |
| --- | --- | --- |
| `kind_other` | text the parser marked as `other`: sideways print in the margin | not part of the reading text |
| `too_short` | ordinary text blocks of fewer than 4 characters | page numbers and the crumbs a formula breaks into (`INGEST-LIMITS.md`) |

`chunk.skipped_blocks(document)` lists every one with its reason. `chunk.coverage(document,
chunks)` counts the characters of the document (white space aside) as `in_chunks`,
`in_headings`, `skipped` and `unaccounted`. `unaccounted` must be 0: it would be text that
fell through without a stated reason.

A heading longer than 150 characters is treated as text. A paragraph that the parser took
for a heading would otherwise vanish from what can be cited.

## What came out on three real papers

Counted by `benchmarks/prooflayer/chunk_samples.py` on the three CC BY papers of step 09
(`data/samples/`, fetched by `fetch_samples.py`), default settings, 2026-11-26. These are
counts, not a quality score: nobody has judged whether the cuts fall in good places.

| | 2409.16657 | 2410.22097 | 2503.01022 |
| --- | --- | --- | --- |
| pages, blocks | 17, 201 | 27, 1221 | 6, 123 |
| chunks (text + table) | 84 (79 + 5) | 95 (95 + 0) | 35 (32 + 3) |
| text chunk size: min, median, max | 191, 1040, 1200 | 139, 1068, 1199 | 100, 932, 1197 |
| chunks whose text is not at its spans | 0 | 0 | 0 |
| characters: total | 55,573 | 68,279 | 23,146 |
| in chunks | 54,962 | 67,540 | 22,766 |
| in headings | 495 | 275 | 217 |
| skipped | 116 | 464 | 163 |
| unaccounted | 0 | 0 | 0 |
| blocks skipped: too short, sideways | 35, 1 | 261, 1 | 6, 12 |
| seconds to chunk (parsing took 5.5, 5.2, 1.2) | 0.002 | 0.005 | 0.003 |

Over the three papers: 146,998 characters, 145,268 in chunks (98.8%), 987 in headings,
743 skipped, 0 unaccounted. 214 chunks, 0 with a problem.

## Limits (read before relying on it)

- **The chunker is only as good as the parser.** Step 09 found 5 of 7 tables in one paper;
  the two missed tables arrive here as ordinary text blocks and are chunked as paragraphs,
  with their columns run together. Merged table rows stay merged. Formula fragments of 4
  characters or more are kept as text.
- **A cut can fall inside a sentence.** The chunker does not understand text. "wt. %" and
  "Fig. 3" look like sentence ends to it. The overlap is the protection, not a cure.
- **A quote that runs across the join of two spans** (two paragraphs, or the overlap and what
  follows) is found by `Chunk.locate` as two spans. That is correct, but a reader sees two
  highlights.
- **1200 and 150 are starting values.** No experiment has compared sizes. The retrieval
  step can now do that: the settings are part of the chunker's name and of every chunk id,
  so two settings never mix in one comparison.
- **Heading text is not in the chunk text.** A question answered only by a heading ("What
  is section 3 called?") cannot be answered with a quote from a chunk. The heading path is
  searchable by keyword, and the heading blocks are still in the stored document.
- **No table is split inside a row**, so one very long row makes one very long chunk
  (marked `oversize`). None occurred in the three papers.
- **Nothing here is token-aware.** Sizes are in characters. A model's limit is in tokens;
  1200 characters of English are roughly 300 tokens, more for formulas and numbers.
