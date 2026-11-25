"""Reading and writing dataset files: JSON Lines in, JSON Lines appended, checksums verified.

JSON Lines means one JSON object per line. It suits label files because adding a judgment is
"write one more line at the end", which cannot damage the lines already there.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from evalbench.schema import DatasetManifest, FileEntry

M = TypeVar("M", bound=BaseModel)

MANIFEST_NAME = "dataset.json"


class DatasetError(ValueError):
    """A dataset file is malformed. The message names the file and the line."""


def _open_text(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open("r", encoding="utf-8")


def read_jsonl(path: Path | str, model: type[M]) -> list[M]:
    """Parse every non-blank line of `path` as `model`. Errors say which line is wrong."""
    path = Path(path)
    out: list[M] = []
    with _open_text(path) as fh:
        for line_no, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                out.append(model.model_validate_json(line))
            except ValidationError as e:
                first = e.errors()[0]
                where = ".".join(str(p) for p in first["loc"]) or "(whole record)"
                raise DatasetError(f"{path}:{line_no}: {where}: {first['msg']}") from e
    return out


def append_jsonl(path: Path | str, record: BaseModel) -> None:
    """Add one record as the last line of `path`. Earlier lines are never rewritten."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    # "a" = append mode: the operating system places every write at the end of the file.
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
        fh.flush()
        os.fsync(fh.fileno())  # make sure the judgment is on disk before we say it is saved


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_manifest(folder: Path | str) -> DatasetManifest:
    path = Path(folder) / MANIFEST_NAME
    try:
        return DatasetManifest.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as e:
        raise DatasetError(f"{path}: {e.errors()[0]['msg']}") from e


def file_entry(path: Path | str) -> FileEntry:
    """Checksum one file for the manifest. Record files (.jsonl, .jsonl.gz) also get a line count."""
    path = Path(path)
    records = None
    if path.name.endswith((".jsonl", ".jsonl.gz")):
        with _open_text(path) as fh:
            records = sum(1 for line in fh if line.strip())
    return FileEntry(sha256=sha256_file(path), records=records)


def save_manifest(folder: Path | str, manifest: DatasetManifest) -> Path:
    """Write `dataset.json`. Keys are sorted so the same manifest always gives the same file."""
    path = Path(folder) / MANIFEST_NAME
    text = json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def verify_manifest(folder: Path | str) -> list[str]:
    """Compare every file named in the manifest with its recorded checksum.

    Returns a list of problems; an empty list means the dataset is exactly what was released.
    """
    folder = Path(folder)
    problems: list[str] = []
    for rel, entry in sorted(load_manifest(folder).files.items()):
        target = folder / rel
        if not target.is_file():
            problems.append(f"{rel}: listed in the manifest but missing")
        elif sha256_file(target) != entry.sha256:
            problems.append(f"{rel}: contents differ from the manifest checksum")
    return problems
