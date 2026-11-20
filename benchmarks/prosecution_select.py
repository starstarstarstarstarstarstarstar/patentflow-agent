"""Pick the unseen applications for the prosecution test by the rule in
`benchmarks/prosecution/SELECTION-UNSEEN.md`. Reads only search metadata and each candidate's
document list (codes and formats); no document text is fetched or read here.

    USPTO_ODP_API_KEY=... python benchmarks/prosecution_select.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks" / "prosecution"
sys.path.insert(0, str(ROOT / "src"))

CENTERS = (1600, 1700, 2100, 2400, 2600, 2800, 3600, 3700)
OFFSETS = (12, 62)
SECOND = (1712, 1762, 2812, 2862)
NEEDED = {"CTNF", "REM", "CLM"}
USED = {"19049395", "18522056", "18519290"}
BASE = "https://api.uspto.gov/api/v1"


def main() -> int:
    from patentflow.prosecution.fetch import FileWrapperClient

    client = FileWrapperClient(base_url=BASE, api_key=os.environ["USPTO_ODP_API_KEY"],
                               cache_dir=ROOT / "var/cache/file_wrapper")

    def candidates(unit: int) -> list[dict]:
        q = (f"applicationMetaData.groupArtUnitNumber:{unit} AND "
             'applicationMetaData.applicationStatusDescriptionText:"Patented Case"')
        params = {"q": q, "rangeFilters": "applicationMetaData.filingDate 2023-01-01:2023-12-31",
                  "sort": "applicationMetaData.filingDate desc", "limit": 25}
        data = json.loads(client._get(f"{BASE}/patent/applications/search?{urlencode(params)}"))
        rows = [(r["applicationMetaData"].get("filingDate", ""), r["applicationNumberText"],
                 r["applicationMetaData"].get("inventionTitle", "")) for r in data.get("patentFileWrapperDataBag", [])]
        return [{"application": n, "filed": d, "title": " ".join(t.split())}
                for d, n, t in sorted(rows, key=lambda x: (x[0], x[1]), reverse=True)]

    def qualifies(app: str) -> bool:
        have = {e.get("documentCode") for e in client.list_documents(app)
                if any(o.get("mimeTypeIdentifier") == "XML" for o in e.get("downloadOptionBag") or [])}
        return have >= NEEDED

    picked, log = [], []
    for center in CENTERS:
        for off in OFFSETS:
            want = 2 if center + off in SECOND else 1
            for unit in range(center + off, center + off + 6):
                try:
                    cands = candidates(unit)
                except Exception as e:  # an art unit that does not exist returns an error or nothing
                    log.append(f"{unit}: search failed ({type(e).__name__})")
                    cands = []
                got, skipped = [], 0
                for c in cands:
                    if c["application"] in USED or not qualifies(c["application"]):
                        skipped += 1
                        continue
                    got.append({**c, "art_unit": unit,
                                "why": f"rule: art unit {unit}, qualifying application number {len(got) + 1} "
                                       f"by filing date, newest first ({skipped} newer ones did not qualify)"})
                    if len(got) == want:
                        break
                log.append(f"{unit}: {len(cands)} candidates, picked {[g['application'] for g in got]}")
                print(log[-1], flush=True)
                if len(got) == want:
                    picked += got
                    break
    (BENCH / "applications_unseen.json").write_text(json.dumps(picked, indent=1, ensure_ascii=False) + "\n")
    (BENCH / "selection_unseen.log").write_text("\n".join(log) + f"\nrequests made: {client.requests_made}\n")
    print(len(picked), "applications;", client.requests_made, "requests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
