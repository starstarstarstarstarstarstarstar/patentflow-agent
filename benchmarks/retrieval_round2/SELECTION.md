# Which weeks are added to the index (round 2, written 2026-11-27, before any new week was downloaded)

Before: the benchmark index holds one weekly file, `ipa241226` (published 2024-12-26).

**Rule.** Add the 10 weekly APPXML files nearest in publication date to `ipa241226`: the 5 published
directly before it and the 5 published directly after it. No week is chosen or skipped for its content.

| Side | Files |
|---|---|
| before | `ipa241121`, `ipa241128`, `ipa241205`, `ipa241212`, `ipa241219` |
| after | `ipa250102`, `ipa250109`, `ipa250116`, `ipa250123`, `ipa250130` |

- Source: the Open Data Portal product listing, read on 2026-11-27 with `patentflow pgpub-list`. It shows one
  file for every Thursday from 2024-09-05 to 2025-04-24, so there is no gap on either side.
- A week that fails to download or parse is reported as failed. It is **not** replaced by another week.
- Every application in every file is indexed. No `--keep` filter. The same rule applied to the first week.
- Ten, inside the 8 to 12 asked for: it is symmetric and leaves room on disk.
- The old index `var/bulk_index.sqlite3` is not changed. The new one is a second file,
  `var/bulk_index_r2.sqlite3`, holding all 11 weeks, so the "before" result can still be re-run.
