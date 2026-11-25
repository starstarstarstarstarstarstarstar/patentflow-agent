# patent-chem-v1: how the corpus is selected

Written and committed on 2026-11-25, **before any document was downloaded or read**. The git
history proves the order: this file's first commit is older than the commit that adds the corpus.
Everything below the line "Result" is filled in after the build and changes nothing above it.

No document is chosen by hand at any point. Every step is a mechanical rule that a script applies.

## The rule

1. **Source.** The USPTO weekly full-text file of published patent applications (bulk product
   `APPXML`, "Patent Application Full Text Data (No Images)"), fetched from the USPTO Open Data
   Portal. A document is one `us-patent-application` record in that file.

2. **Week.** The first USPTO application publication date of 2021. Applications publish on
   Thursdays, so this is expected to be Thursday 2021-01-07 (weekly file `ipa210107.zip`). If
   the Portal's listing shows a different first date in 2021, the listing wins and the difference
   is recorded under "Result".

3. **Class.** A document is selected when the subclass of its MAIN CPC classification is one of

   `C01B`, `C01G`, `C02F`, `C25B`, `B01D`, `B01J`.

   The main CPC is the classification in the record's `main-cpc` element, which is the first CPC
   listed in the record. The subclass is its first four characters (section, class, subclass).
   Further CPCs, IPC codes and national classes are ignored. A record with no main CPC is not
   selected.

4. **Exclusions**, applied to the documents selected by step 3:

   (a) any document carrying a copyright or mask-work notice (37 CFR 1.71(d)-(e));

   (b) any application where the benchmark's labeller is or was the examiner of record.

5. **Floor.** At least 300 documents must remain after the exclusions. Below 300, the following
   publication weeks are added in order, whole weeks only, until the floor is met. A week is
   never added in part and never skipped.

6. **Size cut.** If `corpus.jsonl.gz` is larger than 25 MB (25,000,000 bytes), the documents are
   ordered by the SHA-256 hash of their `doc_id` (hexadecimal, ascending) and the longest prefix
   of that order whose file fits is kept. The size cut is applied last; if it brings the count
   under the floor, the smaller corpus stands and that is reported.

## How each rule is applied by the script

These details were also fixed before any data was seen.

**Document id.** `doc_id` is the publication number with its kind code, with no spaces, as the
existing parser prints it (for example `US20210000001A1`).

**Notice test for exclusion (a).** All the text of the record (every text node of the XML
record, joined with spaces) is searched, ignoring letter case, for any of:

| what | pattern |
|---|---|
| the copyright sign or the mask-work sign | `©` or `Ⓜ` |
| the word copyright in any form | `\bcopyright` |
| the abbreviation | `\bcopr\.` |
| mask work | `\bmask[\s-]*work` |
| a typed copyright sign before a year | `\(c\)\s*(?:19|20)\d{2}\b` |
| the typed mask-work sign | `\*M\*` |

One match excludes the document. The test is deliberately broad: it also removes a document
that only mentions the word (for example in a literature citation). Losing such a document is
accepted; keeping a document with a real notice is not.

**Examiner test for exclusion (b).** The labeller keeps a private list, outside this repository,
of the application numbers of the applications they examine or examined. A document whose
application number is on that list is excluded. The list is built from the labeller's own local
files only; the labeller's name is not sent to any service to build it. The repository records
the number of documents excluded, never which ones.

**Privacy screen.** A document whose text contains any term on the labeller's private deny-list
(the same list `evalbench.denylist` checks) is excluded as well, and counted on its own line.
This keeps a document that merely refers to one of those applications (for example as a parent
application) out of the repository.

**Counting.** The floor is checked on the number of documents left after exclusions (a), (b)
and the privacy screen.

## Known limits of this rule

- One early-2021 week is a small, dated sample of six chemistry subclasses. It says nothing
  about other technologies or later filing practice.
- The main CPC is the Office's classification at publication. A document about, say, a catalyst
  can sit under another main subclass and is then not in the corpus.
- Exclusion (b) is as complete as the labeller's private list. It cannot be checked from public
  data without naming the labeller, so it is not checked that way.
- Exclusion (a) is a text test, not a legal finding. It over-excludes on purpose.

## Result

Built on 2026-11-25 by `benchmarks/evalbench/build_corpus.py select`. The rule above was not
changed. Every number below is copied from `build_info.json`, which the build wrote.

**Weeks.** The Portal's listing confirmed the first 2021 file is `ipa210107.zip` (2021-01-07).
That week alone gave 103 documents, under the floor, so the following weeks were added in
order. The floor was met with the third week; the fourth was not read.

| weekly file | records in file | applications | no main CPC | in the six subclasses | kept |
|---|---|---|---|---|---|
| `ipa210107.zip` | 7,498 | 7,260 | 6 | 103 | 103 |
| `ipa210114.zip` | 8,051 | 7,756 | 6 | 116 | 116 |
| `ipa210121.zip` | 7,493 | 7,262 | 2 | 108 | 106 |
| total | 23,042 | 22,278 | 14 | 327 | 325 |

In all three files the `main-cpc` element was the first CPC listed (0 exceptions), and no
record failed to parse.

**Exclusions** (of the 327 candidates):

| reason | documents |
|---|---|
| (a) copyright or mask-work notice | 2 |
| (b) labeller is or was the examiner of record | 0 |
| privacy screen | 0 |

Of the two (a) exclusions, one carried the full 37 CFR 1.71(e) authorization paragraph and one
only had a copyright sign printed after a product name. The second is the over-exclusion the
rule accepts.

**Size cut.** Not needed: the file is 4,718,256 bytes, under the 25,000,000 limit. 0 removed.

**Corpus.** 325 documents, 44,833 passages (338 abstract paragraphs, 38,615 description
paragraphs, 5,880 claims), 24,427,855 bytes of text before compression.

| main subclass | B01D | B01J | C01B | C01G | C02F | C25B |
|---|---|---|---|---|---|---|
| documents | 123 | 79 | 46 | 9 | 55 | 13 |

**Checksums.** `corpus.jsonl.gz` and the other frozen files are pinned in `dataset.json`.
`build_info.json` also records the checksum of the uncompressed text. That is the one to
compare when rebuilding on another machine: this file was compressed with zlib-ng 1.3.1, and
a different build of the compression library can turn the same text into different bytes.

**To rebuild** (needs the three weekly files in `data/uspto_bulk/`, no private file):

    python benchmarks/evalbench/build_corpus.py build --check

**What the result does not show.** Anyone can repeat rule steps 1 to 3 and exclusion (a) from
public data. Exclusion (b) and the privacy screen can only be repeated by the labeller, because
the lists behind them are private. A count of 0 means "none of the listed applications was
among the 327 candidates"; it is only as complete as that list.
