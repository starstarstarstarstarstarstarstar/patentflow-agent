"""Pick unseen set 2 by the rule in RULE.md. Reads only search metadata and each candidate's
document list (codes, dates, formats); no claim text is fetched here.

    USPTO_ODP_API_KEY="$(cat ~/.config/patentflow/uspto_odp_key)" \
        .venv/bin/python benchmarks/prosecution/unseen-2/select.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "src"))

BASE = "https://api.uspto.gov/api/v1"
AREAS = {"M": "A61B*", "T": "H04L*"}
WINDOW = "applicationMetaData.filingDate 2021-07-01:2021-12-31"
PER_AREA = 8
MAX_CANDIDATES = 60
PAGE = 50
# A private list outside the repo; numbers in it are skipped and never written anywhere.
PRIVATE = Path.home() / ".config/patentflow/evalbench_examiner_applications.txt"


def used_before() -> set[str]:
    bench = ROOT / "benchmarks/prosecution"
    used = {
        a["application"]
        for f in ("applications.json", "applications_unseen.json")
        for a in json.loads((bench / f).read_text())
    }
    if PRIVATE.exists():
        used |= {ln.strip() for ln in PRIVATE.read_text().splitlines() if ln.strip().isdigit()}
    return used


def amendment_of(docs: list[dict]) -> dict | None:
    """The first CLM offered as XML dated after the earliest CTNF offered as XML (rule step 5)."""

    def xml(e):
        return any(o.get("mimeTypeIdentifier") == "XML" for o in e.get("downloadOptionBag") or [])

    ctnf = sorted(
        str(e.get("officialDate"))[:10] for e in docs if e.get("documentCode") == "CTNF" and xml(e)
    )
    if not ctnf:
        return None
    clms = [
        e
        for e in docs
        if e.get("documentCode") == "CLM" and xml(e) and str(e.get("officialDate"))[:10] > ctnf[0]
    ]
    clms.sort(key=lambda e: (str(e.get("officialDate"))[:10], str(e.get("documentIdentifier"))))
    return clms[0] if clms else None


def main() -> int:
    from patentflow.prosecution.fetch import FileWrapperClient

    client = FileWrapperClient(
        base_url=BASE,
        api_key=os.environ["USPTO_ODP_API_KEY"],
        cache_dir=ROOT / "var/cache/file_wrapper",
    )
    used = used_before()
    picked: list[dict] = []
    log: list[str] = []
    taken: set[str] = set()
    for area, cpc in AREAS.items():
        rows: list[tuple[str, str, str]] = []
        offset = 0
        while len(rows) < MAX_CANDIDATES:
            q = (
                f"applicationMetaData.cpcClassificationBag:{cpc} AND "
                'applicationMetaData.applicationStatusDescriptionText:"Patented Case"'
            )
            params = {
                "q": q,
                "rangeFilters": WINDOW,
                "sort": "applicationMetaData.filingDate asc",
                "offset": offset,
                "limit": PAGE,
            }
            data = json.loads(client._get(f"{BASE}/patent/applications/search?{urlencode(params)}"))
            bag = data.get("patentFileWrapperDataBag") or []
            rows += [
                (
                    r["applicationMetaData"].get("filingDate", ""),
                    r["applicationNumberText"],
                    " ".join((r["applicationMetaData"].get("inventionTitle") or "").split()),
                )
                for r in bag
            ]
            log.append(
                f"area {area}: page offset {offset}, {len(bag)} rows, total count {data.get('count')}"
            )
            if len(bag) < PAGE:
                break
            offset += PAGE
        # The API sorts by date; ties are put in application-number order here (rule step 1).
        rows.sort(key=lambda r: (r[0], r[1]))
        got = 0
        for i, (filed, number, title) in enumerate(rows[:MAX_CANDIDATES]):
            if number in used or number in taken:
                log.append(f"area {area} #{i + 1}: skipped (used before or already taken)")
                continue
            amend = amendment_of(client.list_documents(number))
            if amend is None:
                log.append(f"area {area} #{i + 1} {number}: does not qualify")
                continue
            got += 1
            taken.add(number)
            picked.append(
                {
                    "area": area,
                    "application": number,
                    "filed": filed,
                    "title": title,
                    "amendment_document": str(amend.get("documentIdentifier")),
                    "amendment_date": str(amend.get("officialDate"))[:10],
                    "why": f"rule: area {area}, candidate {i + 1} in filing order, qualifying pick {got}",
                }
            )
            log.append(f"area {area} #{i + 1} {number}: picked ({got})")
            print(log[-1], flush=True)
            if got == PER_AREA:
                break
    (HERE / "applications.json").write_text(json.dumps(picked, indent=1, ensure_ascii=False) + "\n")
    (HERE / "selection.log").write_text(
        "\n".join(log) + f"\nrequests made: {client.requests_made}\n"
    )
    print(len(picked), "applications;", client.requests_made, "requests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
