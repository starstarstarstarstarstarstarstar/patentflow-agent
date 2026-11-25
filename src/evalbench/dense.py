"""Meaning-based ("dense") retrieval over the corpus passages.

The idea in plain words: an embedding model turns a piece of text into a list of numbers (a
vector) so that texts about the same thing get vectors pointing the same way. To search, the
question is turned into a vector too, and every passage is scored by how closely its vector
points along the question's (the cosine similarity: 1 = same direction, 0 = unrelated).

This file knows nothing about any particular model. The caller hands in an `encode` function
(texts in, vectors out); the PatentFlow adapter supplies the real one, the tests a tiny fake.

Three decisions worth knowing:

- A DOCUMENT's score is the score of its BEST passage. One strongly matching paragraph is
  enough to nominate a document for the judging pool.
- The search is exact: every passage is compared with the question. The corpus is small enough
  (tens of thousands of passages) that this takes milliseconds, so there is no approximate
  index whose shortcuts would have to be explained.
- Embedding the passages takes minutes, so the vectors are kept in a cache folder. The folder
  name is a hash of everything the vectors depend on (the corpus content, the model, the
  settings). Change any of them and the name changes: a stale cache cannot be picked up.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from evalbench.schema import CorpusDocument

CACHE_SCHEMA = "evalbench.dense/1"
# Shorter passages are figure captions and headings ("FIG. 2 is a front view"). They match
# everything a little and nothing well, so they are not embedded (art search does the same).
MIN_CHARS = 40
# Measured on this corpus (CPU, 32 threads): 8 texts per call was fastest (46 passages/s; 32 gave 34).
BATCH = 8
# Scores are rounded before ranking so that a difference in the sixth decimal (which can change
# between two processors) cannot swap two documents. Equal scores are ordered by document id.
SCORE_DECIMALS = 5

MATRIX_FILE = "passages.f16.npy"
META_FILE = "meta.json"

Encode = Callable[[list[str]], "np.ndarray"]


class DenseError(RuntimeError):
    """The passage vectors could not be built or do not fit the corpus. The message says why."""


def corpus_checksum(corpus: Sequence[CorpusDocument]) -> str:
    """One hash of every passage id and text, in order.

    It is taken from the documents in memory, not from the corpus file: whatever was loaded is
    what gets embedded, so this is the checksum that cannot disagree with the vectors.
    """
    h = hashlib.sha256()
    for doc in corpus:
        for p in doc.passages:
            # \x1f and \x1e are separator characters that never occur in the text, so
            # ("ab", "c") and ("a", "bc") cannot produce the same bytes.
            h.update(f"{doc.doc_id}\x1f{p.passage_id}\x1f{p.text}\x1e".encode())
    return h.hexdigest()


def passage_rows(
    corpus: Sequence[CorpusDocument], min_chars: int = MIN_CHARS
) -> tuple[list[int], list[str]]:
    """The passages that get a vector: (position of the owning document, text), in corpus order."""
    doc_of: list[int] = []
    texts: list[str] = []
    for position, doc in enumerate(corpus):
        for p in doc.passages:
            if len(p.text) >= min_chars:
                doc_of.append(position)
                texts.append(p.text)
    return doc_of, texts


def unit_rows(vectors: np.ndarray) -> np.ndarray:
    """Scale every row to length 1, so that a dot product IS the cosine similarity."""
    vectors = np.asarray(vectors, dtype=np.float32)
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    # A row of zeros has no direction. Leave it as zeros (it then scores 0 against anything)
    # instead of dividing by zero.
    lengths[lengths == 0] = 1.0
    return vectors / lengths


def encode_all(
    texts: Sequence[str],
    encode: Encode,
    batch: int = BATCH,
    progress: Callable[[int, int], None] | None = None,
) -> np.ndarray:
    """One unit-length vector per text, in the order of `texts`.

    The texts are sent to the model shortest first: a batch is padded to its longest text, so
    batches of similar length waste the least work. Each vector is put back at its own row.
    """
    if not texts:
        raise DenseError("there is no passage to embed")
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    out: np.ndarray | None = None
    for start in range(0, len(order), batch):
        rows = order[start : start + batch]
        vectors = unit_rows(encode([texts[i] for i in rows]))
        if vectors.shape[0] != len(rows):
            raise DenseError(
                f"the encoder returned {vectors.shape[0]} vectors for {len(rows)} texts"
            )
        if out is None:
            out = np.zeros((len(texts), vectors.shape[1]), dtype=np.float32)
        out[rows] = vectors
        if progress:
            progress(min(start + batch, len(texts)), len(texts))
    assert out is not None
    return out


def cache_folder(root: Path | str, facts: dict) -> Path:
    """The cache folder for one exact set of facts (corpus checksum, model, settings)."""
    key = hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
    return Path(root) / key[:24]


def load_or_build(
    root: Path | str,
    facts: dict,
    texts: Sequence[str],
    encode: Encode,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[np.ndarray, bool]:
    """The passage matrix for `facts`, from the cache if it is there. Returns (matrix, was built).

    `facts` must hold everything the vectors depend on. The stored copy is used only when its
    own record of the facts is identical AND it has one row per text; anything else is rebuilt.
    """
    facts = {"schema": CACHE_SCHEMA, **facts, "passages": len(texts)}
    folder = cache_folder(root, facts)
    meta_path, matrix_path = folder / META_FILE, folder / MATRIX_FILE
    if meta_path.is_file() and matrix_path.is_file():
        try:
            same = json.loads(meta_path.read_text(encoding="utf-8")) == facts
        except json.JSONDecodeError:
            same = False
        if same:
            matrix = np.load(matrix_path)
            if matrix.shape[0] == len(texts):
                return matrix, False

    folder.mkdir(parents=True, exist_ok=True)
    # float16 = half the usual precision. It halves the file and changes a cosine similarity
    # only around the fourth decimal. The matrix is rounded BEFORE first use, so a fresh build
    # and a later load from the cache rank identically.
    matrix = encode_all(texts, encode, progress=progress).astype(np.float16)
    # Write under a temporary name and rename: a build that is interrupted half-way leaves no
    # file that looks complete. The meta file is written last and marks the cache as usable.
    tmp = folder / ("tmp-" + MATRIX_FILE)
    np.save(tmp, matrix)
    os.replace(tmp, matrix_path)
    meta_path.write_text(json.dumps(facts, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return matrix, True


def rank_documents(
    matrix: np.ndarray,
    doc_of: Sequence[int],
    doc_ids: Sequence[str],
    query: np.ndarray,
    k: int,
) -> list[tuple[str, float]]:
    """The k best documents as (doc_id, score), best first. Score = the best passage's cosine.

    A document with no embedded passage (every passage too short) cannot be ranked and is left
    out; it is not given a score of zero.
    """
    if matrix.shape[0] != len(doc_of):
        raise DenseError(f"{matrix.shape[0]} passage vectors for {len(doc_of)} passages")
    q = unit_rows(np.asarray(query, dtype=np.float32).reshape(1, -1))[0]
    passage_scores = matrix.astype(np.float32) @ q
    best = np.full(len(doc_ids), -np.inf, dtype=np.float32)
    # maximum.at: for every passage, raise its document's best score if this passage beats it.
    np.maximum.at(best, np.asarray(doc_of, dtype=np.int64), passage_scores)
    scored = [
        (doc_ids[i], round(float(best[i]), SCORE_DECIMALS))
        for i in range(len(doc_ids))
        if best[i] != -np.inf
    ]
    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return scored[:k]
