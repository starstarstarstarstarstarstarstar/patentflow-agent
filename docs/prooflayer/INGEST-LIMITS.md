# ProofLayer ingest: what it does and what it gets wrong

Written 2026-11-26 (build queue step 09). Code: `src/prooflayer/ingest/`. Tests:
`tests/test_prooflayer_ingest.py` (51 tests, on PDFs made inside the tests).

Read the second half before trusting the parser on a new kind of document. The first half
says what was built. The second half says what three real papers showed to be wrong, and
nothing in it is an accuracy figure.

## 1. What was built

Three parsers that fill one data model (`Document`, `Page`, `Block`, `Table`):

| Parser | Name stored in `Document.parser` | Input |
| --- | --- | --- |
| `PdfParser` | `pymupdf/1` | PDF |
| `PlainTextParser` | `plaintext/1` | UTF-8 text; a form feed starts a page, a blank line ends a block |
| `PatentXmlParser` | `patent-xml/1` | one patent document in Red Book or ST.96 XML |

`parse_bytes(data, source_name=...)` picks the parser from the first bytes of the file, never
from its name.

What `PdfParser` does to a page:

1. **Tables.** `find_tables` of PyMuPDF. Each table becomes a `Table` whose cells keep row,
   column and box, and one block of page text with the cells written out
   (`Sample | Temp (C)`, one row per line). `cell_span(document, table, row, col)` gives the
   exact characters of one cell, so a single value can be cited.
2. **Text.** PyMuPDF's text blocks, minus the ones that lie inside a table. A block that runs
   across both columns of the page is cut in two at the middle of the page.
3. **OCR.** A page with a picture on it and no text at all is drawn at 200 dots per inch and
   handed to the `OcrEngine` (`RapidOcrEngine`, RapidOCR on ONNX Runtime). Blocks made this
   way are marked `source = ocr` and carry the confidence of their least sure line. With no
   engine, or when the engine reads nothing, the page stays empty and
   `Document.metadata["partial"]` is true with the page listed in `pages_without_text`.
4. **Reading order.** One column: top to bottom. Two columns: each full-width block cuts the
   page into bands, and inside a band the left column is read before the right one
   (`layout.reading_order`).
5. **Headings.** By font: 1.5 times the body size is level 1, 1.15 times is level 2, bold at
   0.85 times the body size or more is level 3. Short blocks with at least one word only.
6. **Line ends.** Lines of a block are joined by a space. A hyphen at a line end is removed
   only when the document itself spells the joined word somewhere else.

Every block has a page number and a box. Every table cell has a box. Plain text and XML have
no layout: one page (or one per form feed), boxes are empty, and XML blocks carry `section`
(`title`, `abstract`, `description`, `claims`) instead.

`Document.metadata` of a PDF records what the parser did, as counts: `tables`,
`table_candidates_dropped`, `table_rows_split`, `blocks_cut_side_by_side`,
`line_end_hyphens_removed`, `line_end_hyphens_kept`, `two_column_pages`, `pages_ocr`,
`ocr_engine`, `pages_without_text`, `partial`, `body_font_size`, `pymupdf_version`.

## 2. The three real papers

Fetched by `benchmarks/prooflayer/fetch_samples.py` into `data/samples/` (not in git). The
script reads each paper's licence from arXiv's own record and refuses anything that is not
CC BY 4.0. Manifest: `benchmarks/prooflayer/samples.json`.

| arXiv id | Title | Authors | Licence |
| --- | --- | --- | --- |
| 2409.16657v2 | Post-Transition Metal Sn-Based Chalcogenide Perovskites: A Promising Lead-Free and Transition Metal Alternative for Stable, High-Performance Photovoltaics | Surajit Adhikari, Sankhasuvra Das, Priya Johari | CC BY 4.0 |
| 2503.01022v1 | LLM-Fusion: A Novel Multimodal Fusion Model for Accelerated Material Discovery | Onur Boyar, Indra Priyadarsini, Seiji Takeda, Lisa Hamada | CC BY 4.0 |
| 2410.22097v1 | Generalized arcsine laws for a sluggish random walker with subdiffusive growth | Giuseppe Del Vecchio Del Vecchio, Satya N. Majumdar | CC BY 4.0 |

Chosen for: tables (the first), two columns (the second), many formulas (the third). None of
them has a scanned page.

### How they were judged, and how far that goes

`benchmarks/prooflayer/ingest_samples.py` parsed them and wrote counts, the list of headings,
the tables, and pictures of pages with a box and a reading-order number on every block.

- The counts below come from that run on 2026-11-26.
- Three page pictures were looked at (page 2 of the first paper, page 1 of the second, page
  2 of the third), and the heading lists and table rows were read as text.
- The reader was the AI that wrote the parser. No person checked anything.
- There is no ground truth for these papers, so there is **no accuracy figure** here. A line
  such as "5 of 7 tables found" compares the parser with the number of table captions in the
  paper, counted from the text.

| | 2409.16657 | 2503.01022 | 2410.22097 |
| --- | --- | --- | --- |
| Layout of the paper | one column | two columns | one column |
| Pages | 17 | 6 | 27 |
| Seconds to parse (one run, processor only) | about 6 | about 1.5 | about 5 |
| Characters of page text | 65,726 | 27,249 | 84,745 |
| Blocks: heading / text / other / table | 16 / 179 / 1 / 5 | 10 / 98 / 12 / 3 | 9 / 1,211 / 1 / 0 |
| Blocks of 3 characters or fewer | 35 | 6 | 261 |
| "Unreadable character" marks (U+FFFD) in the text | 25 | 0 | 362 |
| Tables found / table captions in the paper | 5 / 7 | 3 / 3 | 0 / 0 |
| Merged table rows cut apart | 1 | 14 | 0 |
| Line-end hyphens removed / kept | 13 / 6 | 86 / 35 | 5 / 3 |
| Blocks cut at the middle of the page | 12 | 0 | 22 |
| Pages reported as two-column | none | 1 to 5 | 13 |

## 3. What is wrong

### Tables

- **Missed.** 2 of the 7 tables of the first paper were not found at all (Tables VI and VII,
  pages 12 and 15). Their numbers are still in the page text, as loose blocks without rows
  or columns.
- **Rows merged.** Tables in papers rule a line under the header and none between body rows.
  The finder then returns the body as one row. The parser cuts such a row apart only when
  every cell has the same number of lines. That worked on the second paper (14 rows cut;
  Table 1 comes out as 10 rows by 5 columns). It did not work on the first paper: a subscript
  counts as a line of its own, so `CaSnS3` is two lines and the number beside it one. All 5
  tables found there have merged rows in the output (all five were read). Table I has 7 rows on the page and 3 in
  the output, with cells such as `6.71 7.08 9.67 6.90 7.22 9.82`.
- **Columns merged.** Table V of the first paper came out as 2 columns with nearly all the
  text in the first.
- **Subscripts fall out of line.** In table cells `CaSnS3` reads `CaSnS 3`.
- **Boxes of cut rows are estimates.** A row cut out of a merged row gets an equal slice of
  the merged cell's box. Right to about one row height, not exact.
- **The first row is called the header** (`header_rows = 1`) because the finder assumes so.
  Nothing checks it. A header of two rows is recorded as one.
- **The finder's "external header" is ignored.** In all 4 cases it reported on these papers
  it was the last line of the caption, cut in the middle of words.
- **Empty columns and rows are dropped.** A thick ruling line shows up as a column of empty
  cells; those are removed. A column left empty on purpose goes with them.
- **One row or one column is not kept as a table.**
- **Captions** are matched by the words "Table N" within 60 points above or below, all above
  or all below on a page. A caption set to the side, or far away, is not attached.
- The cells of the 8 tables found were not compared with the papers cell by cell.

### Formulas

- A displayed formula comes back as several small blocks (numerator, denominator, the rest):
  `dx(t)`, `= η(t) (1)`, `dt` for one fraction on page 2 of the third paper. That paper has
  1,211 text blocks on 27 pages, 261 of them 3 characters or shorter.
- A paragraph can be split where it holds a root sign or another tall symbol.
- Symbols from fonts that carry no character table come out as U+FFFD: 362 in the third
  paper, 25 in the first.
- Superscripts and subscripts lose their position: ten to the minus six reads `10−6`.
- There is no block kind for a formula, so these fragments are ordinary `text` blocks and
  will end up in chunks unless step 10 filters them.

### Text that is not body text

- **Page numbers, running heads and the arXiv stamp are kept.** In the first paper the page
  number is the first block of 16 of the 17 pages. The stamp down the side of page 1 is kept as kind `other`.
- **Words inside figures are kept** as blocks of their own: 25 blocks for one figure on
  page 1 of the second paper. One of them is text that cannot be seen in the picture of the page.
  The parser does not know what is visible.
- **Footnotes stay where they are printed**, between the end of the left column and the
  start of the right one.

### Headings

- Found: 16, 10 and 9. Read against the papers' own section headings, the lists look right
  for the numbered sections, with these faults:
- A title printed on two lines is two headings, and `Document.title` falls back to the first
  line only when the PDF stores no title (`LLM-Fusion: A Novel Multimodal Fusion Model for`).
- The line of authors of the second paper is reported as a heading (12 point bold).
- "References" was found in none of the three. In the second paper PyMuPDF returns the whole
  column of references, heading included, as one block of 2,830 characters.
- Levels come from font size, so "II." and "A." of the first paper are both level 3. The
  nesting of sections is not recovered.
- A heading in body size that is not bold (italic, small capitals) and a bold run-in heading
  at the start of a paragraph are not found.
- Text from OCR never becomes a heading: there is no font to go by.

### Reading order

- Page 1 of the two-column paper reads in the right order in the picture that was looked at.
  Pages 2 to 6 were not looked at.
- The two-column test is: a column on each side of the middle (two blocks, or one of 200
  characters or more), running beside each other, with less than half the page's characters
  in full-width blocks. Page 13 of the third paper, which has one column, passes it. Three
  columns, a sidebar, and text wrapped around a figure are not handled.
- 12 and 22 blocks were cut at the middle of the page on the two one-column papers. Those
  are formula pieces left and right of the middle. Whether the cuts help or hurt there was
  not judged.
- A rotated page is not turned upright.

### Line ends and characters

- 104 line-end hyphens were removed and 44 kept. Kept ones include real compounds
  (`first-passage`, `many-body`) and broken words the document spells only once
  (`disor-dered`). Nobody counted how many of each.
- A hyphen is removed only when the joined word occurs elsewhere in the same document, so a
  real compound whose joined form also exists (`re-cover`, `recover`) can be joined wrongly.
- Accents made of two parts stay two characters: `Y¨uksel`.
- Ligatures are split into letters (`fi`), on purpose, so that search finds the word.

### OCR

- Run on one made page only: two lines of 14 point type, drawn as a picture. Both lines were
  read correctly, in about 1.2 seconds on the processor. **No real scan has been parsed.**
- A scanned page that also carries a little real text (a stamp, a page number) is not sent
  to OCR.
- OCR lines are grouped into paragraphs by distance. Tables and headings are not looked for
  on an OCR page.
- OCR runs on the processor at about a second a page. A 300-page scan is minutes, in the
  caller's thread.
- On Python 3.11 and 3.12 pip installs RapidOCR 1.4.4, on 3.13 it installs 1.2.3. Only 1.2.3
  was run. If the package cannot be imported, the OCR test skips with the reason.

### PDF files in general

- A password-protected file is refused. A damaged file is refused.
- Form fields, comments and attached files are not read.
- Right-to-left and vertical scripts were not tried.
- The table finder is nearly all of the parse time: the first paper takes about 5.4 seconds
  with it and 0.07 seconds with `PdfParser(tables=False)` (two runs each).

### Plain text and patent XML

- Plain text: a heading is a line starting with `#` or a short line in capitals. Lists and
  indented code become ordinary paragraphs.
- Patent XML: only the two shapes in `tests/data/` were read (three small made-up
  documents). A table cell that spans columns is written once and the row is padded on the
  right, so a value after a span can sit in the wrong column. Formulas, chemistry drawings
  and images inside the XML are reduced to whatever text they hold. A named entity nobody
  knows becomes U+FFFD and is counted in `unknown_entities`.
- No real weekly patent file was run through this parser in this step.

## 4. What this means for the next steps

- Step 10 (chunking) should drop or mark blocks of 3 characters or fewer and blocks of kind
  `other`, and should not trust `two_column_pages`.
- A table chunk is only as good as the table. On papers like the first one, expect merged
  rows.
- None of this has been measured against a retrieval or answer score. Per decision D10 the
  first such measurement belongs to the step that puts the parser in a pipeline.

## 5. Run it again

```
.venv/bin/python -I benchmarks/prooflayer/fetch_samples.py
.venv/bin/python -I benchmarks/prooflayer/ingest_samples.py --pages 1,2 data/samples/*/*.pdf
```

The pictures and lists land in `var/prooflayer/ingest/`.

## 6. Fifteen papers (build step 16): what breaks on papers that did not break on patents

`datasets/papers-mini-v0` put fifteen arXiv papers (264 pages) through `PdfParser` and
`StructureChunker`: 945 chunks, 904 of them text and 41 tables. This section lists what went
wrong there that a patent publication never showed.

**How this was found, and how far it goes.** The counts were made by a script from the parsed
text (`datasets/papers-mini-v0/build_info.json` holds the per-paper ones). The examples were read
by an AI in the output of that script. No person read anything, no page was compared with its
picture, and **there is still no accuracy figure**. A count below is a count of a pattern, not of
errors: the pattern can miss cases and can match things that are fine.

Why patents hid all of this: the patent corpus comes from USPTO XML. It has one column, no page
headers, numbered paragraphs, no reference list, and a formula is its own element that never
reaches the text. A paper as a PDF has none of that help.

| What was counted | Count |
|---|---|
| Papers with at least one page flagged two-column | 6 of 15 (41 of 264 pages) |
| Papers where a heading "References" or "Bibliography" was found | 9 of 15 |
| Short lines that occur in 3 or more chunks of the same paper (page headers and footers) | 55 different lines, in 10 of 15 papers |
| Text chunks where fewer than 6 characters in 10 are plain letters | 135 of 904 |
| The same, in the three mathematics papers alone | 44 of 108 |
| A word with reference numbers stuck to its end (rough pattern) | 72, of which 59 in one paper |
| A line-end hyphen kept with a space after it (rough pattern) | 24 |
| Tables found (not judged) | 39 |

### Page headers and footers inside paragraphs

A paper prints its title, the authors or the conference on every page. The parser keeps those
lines as text, in the place where the page breaks. A sentence that runs over a page break gets
the header in its middle:

```
However, there exist many
WWW '25, April 28-May 2, 2025, Sydney, NSW, Australia
surveillance videos in the real world, where implicit scene information ...
```

Other lines found this way: the paper's own title, "Jiamin Luo et al.", "A PREPRINT", and in
one paper a line of the template the authors wrote in. A model that quotes the sentence cleanly
has quoted something that is not in the chunk character for character, and the quote check
fails. Not measured: how often that happens in an answer run.

### The reference list

- In 6 of 15 papers the parser found no "References" heading. The entries then sit under the
  last heading of the body. In 2503.01022 every reference entry is filed under
  "Experiments > Using a Larger LLM". Nothing marks such a chunk as other people's work.
  At least three quotes of `papers-mini-v0` are reference entries for that reason.
- Reference numbers printed as superscripts are stuck to the word before them:
  "single oxidation state80,81." A rule that collects the numbers of a sentence reads 80 and 81.
- Reference numbers in brackets, "[11, 40, 47]", are numbers of the sentence as well. The first
  build of the dataset planted a "wrong number" fault inside such a bracket
  (`docs/evalbench/DEBUGGING-NOTES.md`, note 26).

### Formulas

Step 09 saw formulas in fragments in one paper. With three mathematics papers in the set it is
the main content of whole documents.

- Subscripts and superscripts are flattened into the line, and the space after them can be lost:
  "P0F", "Rp+1,q", "[SnX6]8−are produced". The last one reads as the number 8 followed by a word.
- A formula set on its own lines comes out as short lines in an order that is not the reading
  order:

```
' , 0, 1) are term-equivalent to implicative-orthomodular lattices (X, →,∗, 1), by the mutually inverse transformations:
The orthomodular lattices (X, ∧, ∨,
' and
ψ : x ∧y := (x →y∗)∗,
```

- Three papers hold the replacement character (a glyph with no letter behind it, such as a tall
  bracket or an integral sign).

### Headings

- The two mathematics papers of 12 and 19 pages gave 2 and 3 headings. Their section titles are
  centred small capitals, which the size-and-bold rule does not see. What it took for a heading
  instead: the author line and the last line of the title. Every chunk of one paper is filed
  under its author's name.
- "Theorem 2.3.", "Definition 2.7.", "Proof." start a paragraph in bold and are not headings, so
  a chunk does not know which theorem it belongs to.
- A title on two lines came back as its second line only (already listed in section 3).

### Lines that were not joined

In one paper (2503.00016, 41 pages) every printed line is still its own line in the chunk text.
The sentence rule of the dataset, which refuses a sentence with a line break, found 10 usable
sentences there against 25 to 273 in the other papers. Why this paper differs was not looked into.

### Two columns

41 pages in 6 papers were flagged. The order of the columns was NOT checked page by page in this
step. The roughly 80 quotes read from four two-column papers were in order, which says little:
a sentence inside one block cannot show that two blocks are in the wrong order.

### Hyphens

A hyphen at the end of a printed line is sometimes kept with a space ("Scene- Balanced",
"GPT- 2") and sometimes kept inside the word ("direc-tion", "de-gree"). Step 09 listed this; in
a paper with product names it changes names.

### What follows (nothing below is built)

- Drop a short line that repeats on three or more pages before chunking. It is cheap and it
  repairs sentences across page breaks.
- Find the reference list by what it looks like (many initials and years) when no heading says so.
- None of this has been measured against an answer score. The dataset built in this step cannot
  measure it: its quotes are copied from the parsed text, so a parse error is in the quote too.

### Run it again

```
.venv/bin/python -I benchmarks/papers/fetch_papers.py fetch
.venv/bin/python benchmarks/papers/build_dataset.py --check
```
