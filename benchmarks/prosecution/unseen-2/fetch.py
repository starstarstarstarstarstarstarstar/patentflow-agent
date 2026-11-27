"""Download the claim amendment (rule step 5) of each application in applications.json.

Uses the project's FileWrapperClient: the key goes to USPTO hosts only, the signed document
link is followed without it, 429 is retried with a wait, and every file is cached under
var/cache/file_wrapper/<number>/ (git-ignored).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    from patentflow.prosecution.fetch import FileWrapperClient

    client = FileWrapperClient(
        base_url="https://api.uspto.gov/api/v1",
        api_key=os.environ["USPTO_ODP_API_KEY"],
        cache_dir=ROOT / "var/cache/file_wrapper",
    )
    apps = json.loads((HERE / "applications.json").read_text())
    for a in apps:
        n = a["application"]
        entry = next(
            e
            for e in client.list_documents(n)
            if str(e.get("documentIdentifier")) == a["amendment_document"]
        )
        url = next(
            o["downloadUrl"]
            for o in entry["downloadOptionBag"]
            if o.get("mimeTypeIdentifier") == "XML"
        )
        doc_id = "".join(c for c in a["amendment_document"] if c.isalnum())
        # Same cache path as FileWrapperClient.prosecution_documents, so a later pipeline run reuses it.
        try:
            blob = client._cached(client.cache_dir / n / f"{doc_id}.CLM.tar", url)
            print(n, "ok", len(blob), "bytes", flush=True)
        except (
            Exception
        ) as e:  # reported, not hidden: the scorer counts a missing file as a failure
            print(n, "FAILED", type(e).__name__, e, flush=True)
    print("requests made:", client.requests_made)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
