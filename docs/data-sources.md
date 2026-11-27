# Data sources

PatentFlow only uses public data from official sources and original code. It does not scrape
sites without a supported interface, does not use internal endpoints of USPTO web tools (such as
Patent Public Search), and does not access confidential USPTO records or unpublished application
material. Office actions are read only from the public file wrapper served by the official API.

## 1. USPTO weekly full-text bulk XML (primary)

- Product: pre-grant publication full text **without drawings**, ODP product `APPXML`. Files are
  `ipaYYMMDD.zip`, one per weekly publication date (Thursdays), about 200 MB each; the whole
  series from 2001 is 1,405 files and 169 GB (product listing of 2026-11-20). The same text with
  embedded TIFF drawings is `APPDT` (several GB per week, about 4,300 GB in total); set
  `PATENTFLOW_PGPUB_PRODUCT=APPDT` only if you need it. Grants are `PTGRXML` (`ipgYYMMDD.zip`).
  The parser handles all three.
- Format: USPTO "Red Book" XML, ST.36-based DTD `us-patent-application-v46-2022-02-17` for current
  applications. ST.96 is supported by a second parser (see patentflow/PIPELINE.md for its status).
- Download through the Open Data Portal datasets API:
  - `GET https://api.uspto.gov/api/v1/datasets/products/appxml?includeFiles=true&fileDataFromDate=YYYY-MM-DD&fileDataToDate=YYYY-MM-DD`
  - `GET https://api.uspto.gov/api/v1/datasets/products/files/APPXML/{year}/{ipaYYMMDD.zip}`
  - header `X-API-KEY: <your key>`
- `patentflow pgpub-list` and `patentflow pgpub-download` do this. The key is read from
  `USPTO_ODP_API_KEY` (or `PATENTFLOW_USPTO_ODP_API_KEY`) and is only ever sent to `*.uspto.gov`
  hosts. If the file request redirects to a CDN or signed storage URL, the redirect is followed
  without the key.
- A 401 or 403 stops with instructions instead of retrying.
- Checked live on 2026-11-20: `ipa261119.zip` (206,924,781 bytes) downloaded in 4 s and
  `ingest-bulk --keep "atomic layer deposition"` indexed 185 of its applications in 43 s.
- Use `--keep "regex"` when ingesting to index only documents in your field, and keep the zips
  outside the repo (`data/uspto_bulk/` is git-ignored). An unfiltered week is about 8,000
  applications and a 3 GB index.
- For many weeks, add `--compact` (a new index file only). It stores each document once instead of three
  times: for `ipa241226` the file is 1.09 GB instead of 3.09 GB. On that week it gave the same 640
  results, in the same order with the same scores, for the 16 benchmark questions' saved search terms
  (`benchmarks/retrieval_round2/layout_check.json`). It has no passage table; ranking passages inside
  one document then builds a small index in memory.

## 2. USPTO Open Data Portal search (secondary)

`uspto_odp` searches `GET /api/v1/patent/applications/search` (Lucene query on title and
applicant; 13.2 million application records on 2026-11-20). Results are metadata only: the
search does not look inside abstracts, claims or descriptions, so a topic is found only when it
is in the title. If the bulk index holds the same publication, its full text is attached;
otherwise the result is flagged as having no text to cite.

## 3. USPTO file wrapper: prosecution history

`patentflow prosecution <application number>` reads the public examination record of one
application:

- `GET /api/v1/patent/applications/{number}/documents` lists every document in the file wrapper.
- Office actions (`CTNF`, `CTFR`, `CTAV`, `CTRS`), notices of allowance (`NOA`), applicant
  remarks (`REM`) and claim sets (`CLM`) are downloaded when USPTO offers them as XML (ST.96).
  The download link redirects to a signed URL on a second USPTO host; the key is not sent to any
  non-USPTO host.
- Documents offered as PDF only are listed in the report as not read. Nothing is OCR'd locally.
- Applicant papers are USPTO's own OCR of scanned pages, so they can contain OCR errors. Quotes
  are checked against that OCR text, not against the page image.
- ODP answers `429` to back-to-back calls. The client spaces requests (15 per minute by default),
  retries with backoff and caches every response under `var/cache/file_wrapper/`.

Only published applications have a public file wrapper. Unpublished applications and internal
USPTO material are not accessible through this API and are not used.

## Getting an ODP API key

1. Create or sign in to a USPTO.gov account at data.uspto.gov and complete multi-factor
   authentication (required since 2026-06-18).
2. Complete your profile. USPTO deactivated keys for accounts with incomplete profiles on
   2026-10-08, so an old key may have stopped working.
3. Open "Manage API Key" on data.uspto.gov and create a key.
4. Pass it per command (`USPTO_ODP_API_KEY=... patentflow ...`) or put it in `.env` as
   `USPTO_ODP_API_KEY=...` (never commit `.env`).

Check USPTO's current terms of use before automated downloads.

## 4. Offline demo corpus

`data/fixtures/sodium_ion_anode_snippets.json`: 10 real public patent documents about sodium-ion
anodes. Bibliographic data and verbatim excerpts were read from public Google Patents pages on
2026-11-18 with a fetch tool limited to 125 characters per quote, so the excerpts are short and
marked `partial`. One document is metadata only; one is a machine translation. The file lists
its own limitations, and every run that uses it says so. It exists so the pipeline can be
developed, demonstrated and tested without network access. It is not a landscape.

## 5. PatentsView (retired)

The PatentsView PatentSearch API paused on 2026-03-20 during USPTO's move to the Open Data
Portal, and its host no longer resolves. The provider name is kept so old configs fail with a
clear message instead of silently returning nothing.
