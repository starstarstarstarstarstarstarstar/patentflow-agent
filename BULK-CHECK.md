# PatentFlow: bulk PGPub (Patent Application Full Text) access check

Run: 2026-11-17. All results below are from requests made in this session. No key, no sign-in, nothing installed.

## Verdict

**No. This PC cannot download USPTO's weekly pre-grant publication full-text files without an account or key.**
None was downloaded, so the inspection steps (XML format, fields, document count, sodium-ion count, sample
document) were **not run**. `data/raw/` and `data/samples/` exist but are empty.

## Where the files are offered now

| Source | URL | Anonymous result |
|---|---|---|
| Old Bulk Data Storage System (BDSS) | `https://bulkdata.uspto.gov/` and `https://bulkdata.uspto.gov/data/patent/application/redbook/fulltext/2025/` | `000`: **host does not resolve** (empty answer from local DNS, 1.1.1.1 and 8.8.8.8). Retired |
| ODP dataset page for PGPub full text (product **APPDT**) | `https://data.uspto.gov/bulkdata/datasets/appdt` | HTTP `200`, but that is only the single-page app shell (12,258 B). In a headless browser it renders as the **"Registration \| Open Data Portal"** sign-in wall, with no file list |
| ODP bulk directory | `https://data.uspto.gov/bulkdata` | `200` app shell, same sign-in wall |
| ODP datasets API: product metadata | `https://api.uspto.gov/api/v1/datasets/products/appdt` (also `?latest=true`) | **`401` `{"message":"Unauthorized"}`** |
| ODP datasets API: product search | `https://api.uspto.gov/api/v1/datasets/products/search` | **`401`** |
| ODP datasets API: file download (guessed pattern) | `https://api.uspto.gov/api/v1/datasets/products/files/APPDT/2025/ipa251106.zip` | **`401` Unauthorized** |
| PatentsView transition guide | `https://data.uspto.gov/support/transition-guide/patentsview` | Page loads. Says legacy PatentsView "is migrating to the USPTO's Open Data Portal … starting on March 20, 2026". Its bulk tables now point into ODP |
| BDSS transition guide | `https://data.uspto.gov/support/transition-guide/bdss` | Page loads. Says verbatim: "bulkdata.uspto.gov … has been retired. The bulk data files previously on BDSS are accessible through Open Data Portal's Bulk Data Directory", and "ODP requires users to get their unique API key to access data." Old bookmark `bulkdata…/officialgazette/2024/` maps to `data.uspto.gov/bulkdata/datasets/gzlst`, so the same pattern gives `…/datasets/appdt` for application full text |

### Access rules quoted from ODP's own banner (shown on every page)
- "starting on June 18, 2026, you'll need to sign in with a valid USPTO.gov account … your USPTO.gov account requires multi-factor authentication (MFA)."
- "effective August 18, 2026, users are required to provide four additional fields of information on their USPTO profile. API keys for accounts that did not complete these fields by October 8, 2026, have been deactivated."

So the browser route needs a USPTO.gov account with MFA, and the script route needs an ODP API key from that account. Both are **free**, but they are a manual sign-up and not keyless.

## Not done (blocked on the above)
- No weekly file downloaded, so there is no filename or size.
- No XML format check. My expectation, **not verified this session**, is that recent `ipaYYMMDD.zip` files use the ST.36-style `us-patent-application` DTD.
- No document count, no sodium-ion count, no `data/samples/` example.

## Side finding: a third-party archived copy exists (not downloaded)
The Internet Archive's availability API (`https://archive.org/wayback/available?url=…`) returned:
- `…/redbook/fulltext/2024/ipa241226.zip`: **archived**, snapshot `20250118053548`, status 200
  (`http://web.archive.org/web/20250118053548/https://bulkdata.uspto.gov/data/patent/application/redbook/fulltext/2024/ipa241226.zip`)
- `…/2025/ipa250102.zip` and `…/2025/ipa251106.zip`: no snapshot

That file is the 2024-12-26 weekly file, almost a year old, from a non-USPTO mirror. It wasn't downloaded because the brief asked for a recent file from the official sources.
It would work as a **parser-test fixture**, but not as a live data feed.

## Decision needed
1. **Register a free USPTO.gov account (MFA) and get an ODP API key** (the owner has to do this, since it's an identity sign-up). Then the official recent weekly APPDT files can be fetched by script, and this check can be re-run with the key held in an env var.
2. **Or** use the archived 2024-12-26 file now for parser development only, and add the official feed later.

## Addendum (2026-11-17, later): archived weekly file downloaded and counted
Owner OK'd a year-old file and set the focus to materials science and semiconductors.
- Downloaded `ipa241226.zip` from the Internet Archive snapshot above into `data/raw/` (git-ignored):
  180,407,640 bytes, sha256 `2433f2b3d3f4ef73fb820fa847c23f76b194ec0cf5e9101f31a208274801d990`,
  one XML file of 1,061,404,835 bytes. The size matches the original's `Content-Length`.
- `patentflow inspect-bulk` parses it (redbook format). Full pass: **8,116 applications**, every one with CPC codes, in about 29 s.
- **1,181 (14.6%)** have at least one CPC code in a materials/semiconductor group. The groups overlap, and
  secondary codes count, so a few hits are loose (for example, diaper patents under C08 polymers):

| Group (CPC prefixes) | Applications |
|---|---|
| Semiconductor devices (H01L, H10) | 549 |
| Electrochemistry/batteries (H01M, C25) | 310 |
| Polymers (C08) | 132 |
| Fab processes/equipment (H01J37, C23C, C30B) | 90 |
| Inorganic materials (C01) | 53 |
| Metallurgy/alloys (C21, C22, B22F) | 53 |
| Lithography/photoresists (G03F) | 45 |
| Ceramics/glass (C03, C04) | 38 |
| Nanotech (B82) | 18 |
