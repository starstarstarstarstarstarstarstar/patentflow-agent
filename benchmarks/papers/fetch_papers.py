"""Choose and download the open-access papers of `datasets/papers-mini-v0`.

    .venv/bin/python -I benchmarks/papers/fetch_papers.py select   # write papers.json (done once)
    .venv/bin/python -I benchmarks/papers/fetch_papers.py fetch    # download what is missing

Two steps, kept apart on purpose.

`select` asks arXiv's metadata service (OAI-PMH) for every record it stamped on ONE day in four
subject sets, and keeps papers by a rule that is written below as code. Nobody picked a paper
because it looked easy. The answer goes into `papers.json`, which is tracked in git.

`fetch` reads `papers.json` and nothing else. For every paper it asks arXiv for the record
again and reads the licence FROM THE RECORD. A paper whose licence is no longer the one in
`papers.json` is refused. Then it downloads the PDF into `data/papers/` (which git ignores)
and writes the checksum back.

Why the listing is not the source of truth afterwards: arXiv stamps a record again whenever it
is touched, so the same question asked next year lists other papers. `papers.json` is what was
chosen on the day; the dataset is rebuilt from it.

Manners: one request at a time, three seconds apart (arXiv asks for that), and a generic
client name that says nothing about who runs it.

`-I` on the command line: Python then ignores the current folder and environment variables
when it looks for modules. A habit worth having for any script that handles downloaded files.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MANIFEST = HERE / "papers.json"
OUT = ROOT / "data" / "papers"
OAI = "https://oaipmh.arxiv.org/oai"
PDF = "https://arxiv.org/pdf/{id}{version}"
ABS = "https://arxiv.org/abs/{id}{version}"
CLIENT = {"User-Agent": "document-parser-test/0.1 (python-urllib)"}
PAUSE_SECONDS = 3
MAX_BYTES = 40 * 1024 * 1024

# ----------------------------------------------------------------------------- the rule
# Licences that clearly allow the text to be copied into this repository. CC BY asks for the
# authors to be named and changes to be said (datasets/papers-mini-v0/SOURCES.md does both).
# CC BY-SA, CC BY-NC and arXiv's own "non-exclusive licence to distribute" are NOT in the list.
ALLOWED_LICENCES = (
    "http://creativecommons.org/licenses/by/4.0/",
    "http://creativecommons.org/publicdomain/zero/1.0/",
)
LISTING_DAY = "2025-03-04"  # the day arXiv stamped the step 09 sample 2503.01022
SETS = ("physics:cond-mat", "cs", "q-bio", "math")  # materials, computing, biology, formulas
PER_SET = 3
ID_PREFIX = "2503."  # new that week; a record stamped that day can be a paper from 2009
MAX_SOURCE_KB = 3000  # a small download is polite; arXiv's record gives the source size
# The three papers step 09 already read. They stay, so its limits document and this dataset
# talk about the same files.
STEP_09_SAMPLES = ("2409.16657", "2410.22097", "2503.01022")


def get(url: str) -> bytes:
    request = urllib.request.Request(url, headers=CLIENT)
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise SystemExit(f"{url}: more than {MAX_BYTES} bytes, refused")
    return data


def one_line(text: str) -> str:
    # The record is XML: "&amp;" in a title means "&". `html.unescape` turns it back.
    return " ".join(html.unescape(text).split())


def read_record(xml: str) -> dict:
    """The facts of ONE record, as arXiv's metadata gives them. `xml` is one <record>...</record>."""

    def field(name: str) -> str:
        found = re.search(rf"<{name}>(.*?)</{name}>", xml, re.S)
        return one_line(found.group(1)) if found else ""

    versions = re.findall(r'<version version="(v\d+)">', xml)
    sizes = re.findall(r"<size>(\d+)kb</size>", xml)
    return {
        "arxiv_id": field("id"),
        "licence": field("license"),
        "version": versions[-1] if versions else "",
        "versions": len(versions),
        "source_kb": int(sizes[-1]) if sizes else None,
        "title": field("title"),
        "authors": field("authors"),
        "categories": field("categories"),
    }


def records_of(xml: str) -> list[dict]:
    return [read_record(part) for part in re.findall(r"<record>.*?</record>", xml, re.S)]


def keep(record: dict, taken: set[str]) -> bool:
    """The whole selection rule for one record. Every line is a reason a paper is left out."""
    return (
        record["licence"] in ALLOWED_LICENCES
        and record["arxiv_id"].startswith(ID_PREFIX)
        and record["versions"] == 1  # one version: "the paper" and "v1" are the same file
        and record["source_kb"] is not None
        and record["source_kb"] <= MAX_SOURCE_KB
        and record["arxiv_id"] not in taken
    )


def listing(set_name: str, cache: Path | None) -> str:
    """One day's records of one subject set. A cache folder saves asking arXiv twice."""
    cached = cache / f"list_{set_name.replace(':', '_')}.xml" if cache else None
    if cached is not None and cached.is_file():
        return cached.read_text(encoding="utf-8")
    url = (
        f"{OAI}?verb=ListRecords&metadataPrefix=arXivRaw&set={set_name}"
        f"&from={LISTING_DAY}&until={LISTING_DAY}"
    )
    xml = get(url).decode("utf-8")
    time.sleep(PAUSE_SECONDS)
    if "<resumptionToken" in xml and re.search(r"<resumptionToken[^>]*>\S", xml):
        # A long listing comes in parts. This script reads one part only, so say so and stop:
        # a rule applied to half a list would not be the rule that is written above.
        raise SystemExit(f"{set_name}: the listing has more than one part; narrow the day")
    if cached is not None:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(xml, encoding="utf-8")
    return xml


def select(cache: Path | None) -> int:
    papers: list[dict] = []
    taken: set[str] = set(STEP_09_SAMPLES)
    for arxiv_id in STEP_09_SAMPLES:
        url = f"{OAI}?verb=GetRecord&identifier=oai:arXiv.org:{arxiv_id}&metadataPrefix=arXivRaw"
        record = read_record(get(url).decode("utf-8"))
        time.sleep(PAUSE_SECONDS)
        if record["licence"] not in ALLOWED_LICENCES:
            raise SystemExit(f"{arxiv_id}: licence {record['licence']!r} is not allowed. Refused.")
        papers.append({**record, "chosen_by": "step 09 sample"})
    for set_name in SETS:
        candidates = sorted(records_of(listing(set_name, cache)), key=lambda r: r["arxiv_id"])
        chosen = [r for r in candidates if keep(r, taken)][:PER_SET]
        print(f"{set_name}: {len(candidates)} records, {len(chosen)} chosen")
        for record in chosen:
            taken.add(record["arxiv_id"])
            papers.append({**record, "chosen_by": f"rule, set {set_name}"})
    for paper in papers:
        del paper["versions"]
        # The step 09 samples keep the version its limits document was written about.
        pinned = {"2409.16657": "v2"}.get(paper["arxiv_id"], paper["version"])
        paper["version"] = pinned
        paper["abs_url"] = ABS.format(id=paper["arxiv_id"], version=pinned)
        paper["pdf_url"] = PDF.format(id=paper["arxiv_id"], version=pinned)
    manifest = {
        "note": (
            "The papers of datasets/papers-mini-v0. Written by fetch_papers.py: `select` chose "
            "them by the rule in `rule`, `fetch` added sha256 and bytes. Licence, title, authors "
            "and categories are what arXiv's own record said, never what somebody assumed. "
            "The PDFs are not in the repository."
        ),
        "rule": {
            "allowed_licences": list(ALLOWED_LICENCES),
            "listing_day": LISTING_DAY,
            "listing_read_on": time.strftime("%Y-%m-%d", time.gmtime()),
            "sets": list(SETS),
            "per_set": PER_SET,
            "id_prefix": ID_PREFIX,
            "max_source_kb": MAX_SOURCE_KB,
            "order": "by arXiv id, first that pass; one version only; not taken by an earlier set",
            "kept_from_step_09": list(STEP_09_SAMPLES),
        },
        "papers": papers,
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(papers)} papers written to {MANIFEST.relative_to(ROOT)}")
    return 0


def fetch() -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    for paper in manifest["papers"]:
        arxiv_id, version = paper["arxiv_id"], paper["version"]
        url = f"{OAI}?verb=GetRecord&identifier=oai:arXiv.org:{arxiv_id}&metadataPrefix=arXivRaw"
        record = read_record(get(url).decode("utf-8"))
        time.sleep(PAUSE_SECONDS)
        if record["licence"] != paper["licence"] or record["licence"] not in ALLOWED_LICENCES:
            raise SystemExit(
                f"{arxiv_id}: arXiv now says licence {record['licence']!r}, "
                f"papers.json says {paper['licence']!r}. Refused."
            )
        # Each download gets a folder of its own: nothing else sits beside an untrusted file.
        folder = OUT / arxiv_id
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{arxiv_id}{version}.pdf"
        if not target.exists():
            data = get(paper["pdf_url"])
            if not data.startswith(b"%PDF-"):
                raise SystemExit(f"{arxiv_id}: the download is not a PDF")
            target.write_bytes(data)
            time.sleep(PAUSE_SECONDS)
        data = target.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if paper.get("sha256") and paper["sha256"] != digest:
            # arXiv rebuilds PDFs from their sources now and then, so the bytes can change
            # while the paper does not. The dataset was built from the bytes in papers.json,
            # so a rebuild from other bytes may cut the text elsewhere. Said, not hidden.
            print(f"NOTE {arxiv_id}: sha256 differs from papers.json (the PDF was rebuilt)")
        else:
            paper["sha256"], paper["bytes"] = digest, len(data)
        print(f"{arxiv_id}{version}  {len(data):>9} bytes  {record['licence']}")
    MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=("select", "fetch"))
    parser.add_argument("--cache", type=Path, help="select: folder that keeps the listings")
    args = parser.parse_args()
    return select(args.cache) if args.step == "select" else fetch()


if __name__ == "__main__":
    sys.exit(main())
