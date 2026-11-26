"""Identifiers that come out the same every time.

Why not random ids: the same file ingested twice must give the same document id and the same
chunk ids. That is what makes ingest safe to repeat (no duplicates) and what lets an evaluation
run on Monday be compared item by item with a run on Friday.
"""

from __future__ import annotations

import hashlib

# A character that does not occur in ordinary text (the ASCII "unit separator"). Joining the
# parts with it means ("ab", "c") and ("a", "bc") give different ids.
_SEPARATOR = "\x1f"
ID_HEX_CHARS = 16


def sha256_hex(data: bytes) -> str:
    """The SHA-256 checksum of some bytes, as 64 hexadecimal characters."""
    return hashlib.sha256(data).hexdigest()


def stable_id(prefix: str, *parts: str | int) -> str:
    """An id such as ``chk_3f2a9c0d1b7e4a55`` that depends only on the prefix and the parts.

    16 hexadecimal characters are 64 bits. Two different inputs getting the same id by accident
    would need about 4 billion ids in one store before it becomes likely, far more than this
    project will hold.
    """
    if not prefix or not prefix.isidentifier():
        raise ValueError(f"an id prefix must be a short plain word, got {prefix!r}")
    if not parts:
        raise ValueError("an id needs at least one part to be made from")
    joined = _SEPARATOR.join(str(p) for p in parts)
    return f"{prefix}_{hashlib.sha256(joined.encode('utf-8')).hexdigest()[:ID_HEX_CHARS]}"


def document_id_for(collection: str, digest: str) -> str:
    """The id of a document: made from its collection and the SHA-256 of its bytes.

    Why the collection is part of it (decided in step 10, `docs/DECISIONS.md` entry 13): in the
    web service a collection belongs to one user. If the id were made from the bytes alone,
    two users who upload the same PDF would get the SAME id, and the second upload would
    replace the first user's row. With the collection in the id they are two documents.
    The same file put twice into the same collection still gives the same id, which is what
    makes ingest safe to repeat.
    """
    return stable_id("doc", collection, digest)
