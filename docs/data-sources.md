# Data sources

PatentFlow only uses public data from official sources and original code. It does not scrape
sites without a supported interface, does not use internal endpoints of USPTO web tools (such as
Patent Public Search), and does not access confidential USPTO records, unpublished application
material or internal office-action files.

## 1. USPTO weekly full-text bulk XML (primary)

- Product: pre-grant publication full text with images, ODP product `APPDT`. Files are
  `ipaYYMMDD.zip`, one per weekly publication date (Thursdays). The text-only product is `APPXML`;
  grants are `PTGRXML` (`ipgYYMMDD.zip`). The parser handles all three.
- Format: USPTO "Red Book" XML, ST.36-based DTD `us-patent-application-v46-2022-02-17` for current
  applications. ST.96 is supported by a second parser (see architecture.md for its status).
- Download through the Open Data Portal datasets API:
  - `GET https://api.uspto.gov/api/v1/datasets/products/appdt?includeFiles=true&fileDataFromDate=YYYY-MM-DD&fileDataToDate=YYYY-MM-DD`
  - `GET https://api.uspto.gov/api/v1/datasets/products/files/APPDT/{year}/{ipaYYMMDD.zip}`
  - header `X-API-KEY: <your key>`
- `patentflow pgpub-list` and `patentflow pgpub-download` do this. The key is read from
  `USPTO_ODP_API_KEY` (or `PATENTFLOW_USPTO_ODP_API_KEY`) and is only ever sent to `*.uspto.gov`
  hosts. If the file request redirects to a CDN or signed storage URL, the redirect is followed
  without the key.
- A 401 or 403 stops with instructions instead of retrying.
- Weekly APPDT files are large because they include drawings (they can run to several GB). Use `--keep "regex"` when ingesting
  to index only documents in your field, and keep the zips outside the repo
  (`data/uspto_bulk/` is git-ignored).

## 2. USPTO Open Data Portal search (secondary)

`uspto_odp` searches `GET /api/v1/patent/applications/search` (Lucene query on title and
applicant). Results are metadata only. If the bulk index holds the same publication, its full
text is attached; otherwise the result is flagged as having no text to cite.

## Getting an ODP API key

1. Create or sign in to a USPTO.gov account at data.uspto.gov and complete multi-factor
   authentication (required since 2026-06-18).
2. Complete your profile. USPTO deactivated keys for accounts with incomplete profiles on
   2026-10-08, so an old key may have stopped working.
3. Open "Manage API Key" on data.uspto.gov and create a key.
4. Put it in `.env` as `USPTO_ODP_API_KEY=...` (never commit `.env`).

Check USPTO's current terms of use before automated downloads.

## 3. Offline demo corpus

`data/fixtures/sodium_ion_anode_snippets.json`: 10 real public patent documents about sodium-ion
anodes. Bibliographic data and verbatim excerpts were read from public Google Patents pages on
2026-11-18 with a fetch tool limited to 125 characters per quote, so the excerpts are short and
marked `partial`. One document is metadata only; one is a machine translation. The file lists
its own limitations, and every run that uses it says so. It exists so the pipeline can be
developed, demonstrated and tested without network access. It is not a landscape.

## 4. PatentsView (retired)

The PatentsView PatentSearch API paused on 2026-03-20 during USPTO's move to the Open Data
Portal, and its host no longer resolves. The provider name is kept so old configs fail with a
clear message instead of silently returning nothing.
