# Claim parser on unseen set 2: results

Run once on 2026-11-27. Rule: `RULE.md`, committed (129251a) before any of these applications was
searched for or fetched. Parser: `src/patentflow/prosecution/parse.py`, unchanged since that commit.
Files: `applications.json` (the 16 picks and why), `selection.log`, `results/scores.json` (every
claim, its markup and the parser's passage), `results/reading_*.txt` (the 5 items read).

Reproduce: `choose.py` and `fetch.py` (need the key, read from its file), then
`.venv/bin/python benchmarks/prosecution/unseen-2/score.py` (no network; reads the cache).

## The set

- 16 applications, 8 per area: area M (CPC A61B, medical diagnosis and surgery) and area T
  (CPC H04L, digital transmission). All "Patented Case". 23 requests for the selection, 16 for
  the documents; no 429 was met and nothing failed to download.
- 3 of 19 candidates walked did not qualify (no claim set after the first Non-Final Rejection
  in XML); none were skipped as used before.
- Weak point of the rule, seen only after the picks: the API's ascending date sort put every
  pick on the first day of the window (all 16 were filed 2021-07-01). The set spans two
  technology areas but one filing day.

## Counted by script

| What | Area M | Area T | All 16 |
|---|---|---|---|
| Parsed without error | 8 of 8 | 8 of 8 | **16 of 16** |
| Claim elements in the XML | 179 | 158 | 337 |
| Passages the parser kept (independent or changed claims) | 68 | 58 | 126 |
| Claims whose status is made of USPTO status words | 179 | 158 | **337 of 337** |
| Claims with `Ins`/`Del` markup | 31 | 52 | 83 |
| ... of those with an amendment note | 31 | 52 | **83 of 83** |
| ... marked pieces missing from the note | 0 | 0 | **0** |
| Claim numbers 1 to N with no gap and no repeat | 3 of 8 | 5 of 8 | **8 of 16** |
| Status says amended but the XML has no markup | 1 claim | 0 | 1 claim in 1 application |

The parser drops dependent claims that this paper did not change; that is its design, so 126 of
337 is not a loss. Every claim marked as new got the "new claim" note in the 5 items read (4 of 4).

## Each kind of failure, with one example

Counted by script unless marked otherwise. The first two rows come from `score.py`; the others
were counted by a short script written after the reading, over all 16 (same cached files, the
parser not run again and not changed).

| Kind | Count | Example | What it costs |
|---|---|---|---|
| A range of cancelled claims is one claim element | 4 applications | 17364948: element numbered 13 holds `13-16. (Canceled)`; the passage id is `claim13` | the text is kept, but claims 14 to 16 have no passage of their own; a check of numbers sees a gap |
| Two claims in one claim element (source conversion) | 3 elements, 2 applications | 17305176: the element numbered 16 also holds `17. (Original) The non-transitory computer-readable medium of claim 15 ...`; the same for 19 and 20 | claim 17 and claim 20 do not exist for the parser; a fact about claim 17 would cite claim 16 |
| A claim number missing, an image placeholder in the claim before it | 2 applications | 17309931: no claim 10 anywhere in the text; claim 9 ends with an `.svg` placeholder | the claim is silently absent; nothing in the passages says so. Cause not confirmed (likely the claim is only in the image) |
| Status "Currently amended" with no markup | 1 claim | 17365116 claim 44 | no note, so nothing says the claim changed; the same file has images inside claims 45 and 46 |
| Short deletions in double brackets are not read as deletions | 32 claims in 9 applications | 17305193 claim 1: `...from the information processing terminal;[[and]] in response to ...` | `[[and]]` stays in the claim text as if it were claim language and is not listed under "Deleted"; in 17364948 claim 17 `[[each]]the first` lands under "Added" because the bracket sits inside an `Ins` element |
| Page header text inside claim text | 13 claims in 4 applications | 17305176 claim 8: `... to: Attorney Docket No. ... receive new credit data` | the header becomes part of a quotable passage |
| Struck-through text read by OCR as noise | 5 deleted pieces in 2 applications | 17305193 claim 4: `Deleted: ra=sereenforoeeei=ving inntruetion...` | the note is faithful to the XML and useless to a reader |
| Words joined across a line or a mark | seen in 3 of the 5 read (AI reading, not counted) | 17364948 claim 17 `a[[n]] firstextension member`; 17305193 claim 1 XML `andin a case` | a quote copied from the passage carries the joined word; the parser joins inline pieces with no space on purpose (OCR splits words) |

## AI reading of 5 drawn by seed

Drawn with `random.Random(20261127)` from the 16 (`results/reading_draw.json`). Read by the Claude
session running this step (Claude Opus 5.5), claim by claim, comparing each claim's text with its
`Ins`/`Del` marks (`XML` lines in `results/reading_*.txt`) against the parser's passage (`PARSE`).
This is a reading, not a measured accuracy.

| Application | Claims in XML | Kept | With markup / noted | Note matches markup | Problems seen |
|---|---|---|---|---|---|
| 17305176 | 18 (20 claims in the text) | 3 | 3 / 3 | yes, all 3 | claims 17 and 20 merged into 16 and 19; page header in claim text; `the[[a]l second node` (an OCR'd double-bracket deletion) left in the text |
| 17305193 | 14 | 5 | 5 / 5 | yes for the added text; the deleted text of claims 4 and 13 is OCR noise from struck text | `[[and]]` left in the text of claims 1, 6, 10 and not listed as deleted |
| 17305235 | 20 | 3 | 2 / 2 | yes, both | none seen; claim 9 (independent, original) kept without a note, as designed |
| 17364948 | 25 | 15 | 9 / 9 | yes, all 9; dependent claims whose wording changed are kept with their notes | `13-16. (Canceled)` as one claim; `[[each]]` and `[[n]]` mixed into added text; `firstextension` joined |
| 17365032 | 29 | 6 | 3 / 3 | yes, all 3; claim 55's changed dependency (`Added: 52. Deleted: 54`) is right | `1-51. (Cancelled)` as one claim numbered 1 |

In all 5, every `Ins` piece appeared under "Added" and every `Del` piece under "Deleted", and no
claim text came from a deleted piece. The faults seen were all in the source conversion (merged
claims, page headers, OCR of struck text) or in the double-bracket convention, which the parser
does not know.

## What is still weak

- The note is only as good as USPTO's `Ins`/`Del` markup. Deletions written as `[[...]]` (allowed by
  37 CFR 1.121(c) for five characters or fewer) are invisible to the parser: 32 claims here.
- Nothing in the output warns when a claim number is missing or two claims share one element.
  8 of 16 claim sets have a gap or a merged claim, and a reader of the passages cannot tell.
- 16 applications, two CPC areas, one filing day. The counts say where the parser breaks; they are
  not a rate to quote for file wrappers in general.
- Only claim sets were tested. Office actions and remarks go through a different path in
  `parse.py` and were not part of this set.

## Fixes this suggests (listed, not made)

1. Read `[[...]]` inside claim text as a deletion: drop it from the body, list it under "Deleted".
2. Split a claim element when its text holds a second `N. (status)` start, and expand
   `13-16. (Canceled)` into one entry per number.
3. After parsing, compare the claim numbers found with 1 to N and add a warning to the run for each
   gap, naming any image placeholder nearby.
4. Remove repeated page-header lines (`Attorney Docket No. ...`) found in three or more claims.
5. Flag a deleted piece that is mostly not dictionary words as "struck text not readable" instead
   of printing it.

Any of these must be tuned on this set or the earlier ones and then scored on a new set chosen by
a new rule; this set is now seen.
