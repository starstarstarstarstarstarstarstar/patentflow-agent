"""Helpers for freezing a corpus: the selection tests and a byte-for-byte repeatable file.

Nothing here knows about patents beyond "a classification code is a string" and nothing here
imports PatentFlow. The script that reads the USPTO weekly files lives outside the package
(`benchmarks/evalbench/build_corpus.py`) and calls these functions.

Why "repeatable" needs care: a gzip file normally stores the time it was made, and Python
dictionaries keep the order they were filled in. Either one would give a different checksum
on every build. So documents are sorted, keys are sorted, and the gzip time is set to zero.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from pathlib import Path

from evalbench.schema import CorpusDocument

# 25 MB, counted in plain bytes (the smaller of the two usual meanings of "MB").
DEFAULT_MAX_BYTES = 25_000_000

# section letter, two-digit class, subclass letter: the first four characters of a CPC code.
_SUBCLASS = re.compile(r"^\s*([A-HY])\s*(\d{2})\s*([A-Z])")

# The notice test of SELECTION.md, exclusion (a). Each entry is (name for the count, pattern).
# The names are only used to report how many documents each pattern removed.
NOTICE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("copyright sign or mask-work sign", re.compile(r"[©Ⓜ]")),
    ("the word copyright", re.compile(r"\bcopyright", re.IGNORECASE)),
    ("copr.", re.compile(r"\bcopr\.", re.IGNORECASE)),
    ("mask work", re.compile(r"\bmask[\s-]*work", re.IGNORECASE)),
    ("(c) before a year", re.compile(r"\(c\)\s*(?:19|20)\d{2}\b", re.IGNORECASE)),
    ("*M*", re.compile(r"\*M\*", re.IGNORECASE)),
)


def subclass_of(cpc_code: str) -> str | None:
    """'C01B 32/05' -> 'C01B'. None when the text does not start like a CPC code."""
    m = _SUBCLASS.match(cpc_code.upper())
    return "".join(m.groups()) if m else None


def notice_hits(text: str) -> list[str]:
    """Names of the notice patterns found in `text`. An empty list means no notice."""
    return [name for name, pattern in NOTICE_PATTERNS if pattern.search(text)]


def hash_key(doc_id: str) -> str:
    """The order used by the size cut: a hash has no connection to what the document says."""
    return hashlib.sha256(doc_id.encode("utf-8")).hexdigest()


def corpus_lines(docs: Iterable[CorpusDocument]) -> bytes:
    """The uncompressed file: one document per line, sorted by doc_id, keys sorted."""
    ordered = sorted(docs, key=lambda d: d.doc_id)
    ids = [d.doc_id for d in ordered]
    if len(ids) != len(set(ids)):
        raise ValueError("two documents share a doc_id")
    lines = [
        json.dumps(d.model_dump(mode="json"), ensure_ascii=False, sort_keys=True) for d in ordered
    ]
    return ("\n".join(lines) + "\n").encode("utf-8") if lines else b""


def corpus_gzip(docs: Iterable[CorpusDocument]) -> bytes:
    """The compressed file. mtime=0 leaves the "made at" field empty so the bytes repeat.

    The bytes repeat on one machine. Another machine can ship a different build of the zlib
    compression library and produce different compressed bytes from the same text, which is
    why the build also records the checksum of the uncompressed lines.
    """
    return gzip.compress(corpus_lines(docs), compresslevel=9, mtime=0)


def size_cut(
    docs: Sequence[CorpusDocument], max_bytes: int = DEFAULT_MAX_BYTES
) -> list[CorpusDocument]:
    """Keep every document if the file fits; otherwise the longest hash-ordered prefix that fits.

    Returns the kept documents (in hash order when a cut was made). Nobody chooses which
    documents go: the hash of the id decides.
    """
    if len(corpus_gzip(docs)) <= max_bytes:
        return list(docs)
    by_hash = sorted(docs, key=lambda d: hash_key(d.doc_id))
    keep = len(by_hash)
    # Walk down one document at a time. Slow in theory, but it runs once and cannot be wrong
    # the way a clever search could be if the compressed size ever failed to shrink.
    while keep > 0 and len(corpus_gzip(by_hash[:keep])) > max_bytes:
        keep -= 1
    return by_hash[:keep]


def write_corpus(docs: Iterable[CorpusDocument], path: Path | str) -> dict[str, str | int]:
    """Write the corpus file and return its measured facts (counts, sizes, both checksums)."""
    docs = list(docs)
    raw = corpus_lines(docs)
    packed = gzip.compress(raw, compresslevel=9, mtime=0)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(packed)
    return {
        "documents": len(docs),
        "passages": sum(len(d.passages) for d in docs),
        "compressed_bytes": len(packed),
        "uncompressed_bytes": len(raw),
        "sha256": hashlib.sha256(packed).hexdigest(),
        "uncompressed_sha256": hashlib.sha256(raw).hexdigest(),
    }
