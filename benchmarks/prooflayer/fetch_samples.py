"""Download the sample PDFs named in samples.json into data/samples/ (which git ignores).

    .venv/bin/python -I benchmarks/prooflayer/fetch_samples.py            # fetch what is missing
    .venv/bin/python -I benchmarks/prooflayer/fetch_samples.py --record   # also write what was
                                                                          # read back into samples.json

Why a script and not files in the repository: the papers belong to their authors. Their
licence (CC BY 4.0) allows copying, but a repository should not carry megabytes of other
people's PDFs when eleven lines can fetch them.

What the script checks before it downloads anything: it asks arXiv's metadata service
(OAI-PMH) for the paper's record and reads the licence FROM THE RECORD. A paper whose licence
is not exactly the one in samples.json is refused. So the licence in the manifest is a thing
arXiv said, not a thing somebody assumed.

Manners: one request at a time, three seconds apart (arXiv asks for that), and a generic
client name that says nothing about who runs it.

`-I` on the command line: Python then ignores the current folder and environment variables
when it looks for modules. A habit worth having for any script that handles downloaded files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MANIFEST = HERE / "samples.json"
OUT = ROOT / "data" / "samples"
OAI = "https://oaipmh.arxiv.org/oai?verb=GetRecord&identifier=oai:arXiv.org:{id}&metadataPrefix=arXivRaw"
PDF = "https://arxiv.org/pdf/{id}{version}"
CLIENT = {"User-Agent": "document-parser-test/0.1 (python-urllib)"}
PAUSE_SECONDS = 3
MAX_BYTES = 40 * 1024 * 1024


def get(url: str) -> bytes:
    request = urllib.request.Request(url, headers=CLIENT)
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise SystemExit(f"{url}: more than {MAX_BYTES} bytes, refused")
    return data


def one_line(text: str) -> str:
    return " ".join(text.split())


def read_record(arxiv_id: str) -> dict:
    """Licence, newest version, title and authors, as arXiv's record gives them."""
    xml = get(OAI.format(id=arxiv_id)).decode("utf-8")

    def field(name: str) -> str:
        found = re.search(rf"<{name}>(.*?)</{name}>", xml, re.S)
        return one_line(found.group(1)) if found else ""

    versions = re.findall(r'<version version="(v\d+)">', xml)
    if not versions:
        raise SystemExit(f"{arxiv_id}: no version in the record; got {xml[:300]!r}")
    return {
        "licence": field("license"),
        "version": versions[-1],
        "title": field("title"),
        "authors": field("authors"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--record", action="store_true", help="write the facts into samples.json")
    args = parser.parse_args()

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    wanted = manifest["required_licence"]
    for sample in manifest["samples"]:
        arxiv_id = sample["arxiv_id"]
        record = read_record(arxiv_id)
        time.sleep(PAUSE_SECONDS)
        if record["licence"] != wanted:
            raise SystemExit(
                f"{arxiv_id}: licence is {record['licence']!r}, not {wanted!r}. Refused."
            )
        if sample.get("version") and sample["version"] != record["version"]:
            # A newer version exists. Keep the one the limits document was written about.
            record["version"] = sample["version"]

        # Each download gets a folder of its own: nothing else sits beside an untrusted file.
        folder = OUT / arxiv_id
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{arxiv_id}{record['version']}.pdf"
        if not target.exists():
            data = get(PDF.format(id=arxiv_id, version=record["version"]))
            if not data.startswith(b"%PDF-"):
                raise SystemExit(f"{arxiv_id}: the download is not a PDF")
            target.write_bytes(data)
            time.sleep(PAUSE_SECONDS)
        data = target.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if sample.get("sha256") and sample["sha256"] != digest:
            # arXiv rebuilds PDFs from their sources now and then, so the bytes can change
            # while the paper does not. Said out loud, not treated as an error.
            print(f"NOTE {arxiv_id}: sha256 differs from samples.json (the PDF was rebuilt)")
        print(
            f"{arxiv_id}{record['version']}  {len(data):>9} bytes  {record['licence']}  {target.relative_to(ROOT)}"
        )
        if args.record:
            sample.update(
                record,
                sha256=digest,
                bytes=len(data),
                source=PDF.format(id=arxiv_id, version=record["version"]),
            )
    if args.record:
        MANIFEST.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
