"""Download the embedding model into the Hugging Face cache folder (about 133 MB, once).

    .venv/bin/python -I benchmarks/prooflayer/fetch_embedder.py

Why this script exists: the engine never downloads a model by itself, so on a new machine
vector search and hybrid search answer "the embedding model is not installed" and only keyword
search works. This is the one place that fetches it, so that it is always something a person
chose to do. It needs nothing beyond Python itself.

What it fetches: the two files of BAAI/bge-small-en-v1.5 (MIT licence) at ONE named revision,
the same revision and the same SHA-256 checksums that `deploy/app.Dockerfile` uses for the
worker image. A file whose checksum is different is deleted and the script stops.

Nothing about this machine or its user is sent: the request names two public files and
carries a generic client name.
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

REPO = "BAAI/bge-small-en-v1.5"
REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
# name inside the model folder -> the SHA-256 the file must have
FILES = {
    "onnx/model.onnx": "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        # Read in pieces: the model file is too large to hold in memory twice.
        for piece in iter(lambda: handle.read(1 << 20), b""):
            digest.update(piece)
    return digest.hexdigest()


def main() -> int:
    # The same folder `prooflayer.retrieve.embedder.hf_snapshot` looks in.
    folder = (
        Path.home()
        / ".cache/huggingface/hub"
        / ("models--" + REPO.replace("/", "--"))
        / "snapshots"
        / REVISION
    )
    for name, wanted in FILES.items():
        target = folder / name
        if target.is_file() and sha256_of(target) == wanted:
            print(f"already there: {target}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}"
        request = urllib.request.Request(url, headers={"User-Agent": "model-fetch/1"})
        part = target.with_name(target.name + ".part")
        try:
            with urllib.request.urlopen(request, timeout=120) as reply, part.open("wb") as out:
                for piece in iter(lambda: reply.read(1 << 20), b""):
                    out.write(piece)
        except OSError as error:  # no network, refused, disk full: say it and stop
            print(f"FAILED {url}: {type(error).__name__}: {error}")
            part.unlink(missing_ok=True)
            return 1
        got = sha256_of(part)
        if got != wanted:
            part.unlink()
            print(f"FAILED {name}: checksum {got} is not the expected {wanted}; file deleted")
            return 1
        part.replace(target)  # only a complete, checked file gets the real name
        print(f"fetched: {target}")
    print("the embedding model is in place; vector and hybrid search can use it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
