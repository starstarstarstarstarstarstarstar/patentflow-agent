"""Meaning-based layer: query encoder (ONNX, CPU) and an IVF-PQ paragraph index (faiss).

Paragraph vectors are made on the GPU by `embed_bulk.py` (same model, torch). This module:
  - encodes a query with the model's ONNX export (no torch needed in the venv),
  - builds `ivfpq.faiss` over all shards (`patentflow art-vectors`),
  - searches it, then re-scores the candidates exactly against the stored float16 vectors.

Optional: needs `faiss-cpu`, `onnxruntime`, `tokenizers` (`pip install -e .[artsearch]`).
"""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path

import numpy as np

from prooflayer.retrieve.embedder import DIMENSION, QUERY_PREFIX, OnnxEmbedder, model_dir

# The query encoder itself lives in the engine now (`prooflayer.retrieve.embedder`): one
# implementation of the model for PatentFlow and ProofLayer. The names below are kept so that
# every caller of this module works as before; `tests/test_prooflayer_embedder.py` checks that
# the vectors are the same numbers the old copy of the code produced.
DIM = DIMENSION

__all__ = ["DIM", "QUERY_PREFIX", "QueryEncoder", "VectorIndex", "build_index", "model_dir"]


class QueryEncoder(OnnxEmbedder):
    """The engine's embedder under PatentFlow's old name and call shape.

    Old: `QueryEncoder(folder).encode(texts, query=True)`, one batch, cut at 512 tokens. The
    only thing added here is the default `query=True`, which the engine's method does not have.
    """

    def __init__(self, mdir: Path | None = None):
        super().__init__(mdir or model_dir())

    def encode(self, texts: list[str], *, query: bool = True) -> np.ndarray:
        return super().encode(texts, query=query)


def _shards(vec_dir: Path) -> list[tuple[Path, Path]]:
    out = []
    for ids in sorted(glob.glob(str(vec_dir / "shard_*.ids.npy"))):
        v = ids.replace(".ids.npy", ".f16.npy")
        if os.path.exists(v):
            out.append((Path(v), Path(ids)))
    return out


def build_index(
    vec_dir: Path, *, nlist: int = 4096, m: int = 48, train_n: int = 400_000, seed: int = 0
) -> dict:
    """(Re)build the IVF-PQ index over every complete shard. Vector position = faiss id."""
    import faiss

    shards = _shards(vec_dir)
    if not shards:
        raise RuntimeError(f"no embedding shards in {vec_dir}")
    sizes = [np.load(i, mmap_mode="r").shape[0] for _, i in shards]
    total = int(sum(sizes))
    rng = np.random.default_rng(seed)
    nlist = min(nlist, max(16, total // 64))
    take = rng.choice(total, size=min(train_n, total), replace=False)
    take.sort()
    train = np.zeros((len(take), DIM), dtype=np.float32)
    off, j = 0, 0
    for (v, _), n in zip(shards, sizes):
        arr = np.load(v, mmap_mode="r")
        sel = take[(take >= off) & (take < off + n)] - off
        train[j : j + len(sel)] = arr[sel].astype(np.float32)
        j += len(sel)
        off += n
    quant = faiss.IndexFlatIP(DIM)
    index = faiss.IndexIVFPQ(quant, DIM, nlist, m, 8, faiss.METRIC_INNER_PRODUCT)
    index.train(train)
    off = 0
    for (v, _), n in zip(shards, sizes):
        arr = np.load(v, mmap_mode="r")
        for s in range(0, n, 500_000):
            block = np.ascontiguousarray(arr[s : s + 500_000], dtype=np.float32)
            index.add_with_ids(block, np.arange(off + s, off + s + len(block), dtype=np.int64))
        off += n
    faiss.write_index(index, str(vec_dir / "ivfpq.faiss"))
    meta = {
        "shards": [str(v.name) for v, _ in shards],
        "sizes": sizes,
        "total": total,
        "nlist": nlist,
        "m": m,
    }
    (vec_dir / "ivfpq.json").write_text(json.dumps(meta))
    return meta


class VectorIndex:
    def __init__(self, vec_dir: Path, nprobe: int = 64):
        import faiss

        self.vec_dir = Path(vec_dir)
        meta = json.loads((self.vec_dir / "ivfpq.json").read_text())
        self.index = faiss.read_index(str(self.vec_dir / "ivfpq.faiss"))
        self.index.nprobe = nprobe
        self.vecs = [np.load(self.vec_dir / n, mmap_mode="r") for n in meta["shards"]]
        self.ids = [
            np.load(self.vec_dir / n.replace(".f16.npy", ".ids.npy"), mmap_mode="r")
            for n in meta["shards"]
        ]
        self.offsets = np.cumsum([0] + meta["sizes"])
        self.total = meta["total"]

    @staticmethod
    def available(vec_dir: Path) -> bool:
        return (Path(vec_dir) / "ivfpq.faiss").exists()

    def search(self, q: np.ndarray, k: int = 1000) -> list[tuple[int, float]]:
        """(para_id, cosine) best first. PQ shortlist of 3k, exact float16 re-score."""
        _, pos = self.index.search(q.reshape(1, -1).astype(np.float32), max(k * 3, 300))
        pos = pos[0][pos[0] >= 0]
        if not len(pos):
            return []
        shard = np.searchsorted(self.offsets, pos, side="right") - 1
        exact = np.empty(len(pos), dtype=np.float32)
        pids = np.empty(len(pos), dtype=np.int64)
        for s in np.unique(shard):
            sel = np.where(shard == s)[0]
            local = pos[sel] - self.offsets[s]
            order = np.argsort(local)
            loc_sorted = local[order]
            vv = self.vecs[s][loc_sorted].astype(np.float32)
            exact[sel[order]] = vv @ q.astype(np.float32)
            pids[sel[order]] = self.ids[s][loc_sorted]
        best = np.argsort(-exact)[:k]
        return [(int(pids[i]), float(exact[i])) for i in best]
