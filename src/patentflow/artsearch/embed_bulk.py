"""Bulk paragraph embedding on the GPU (bge-small-en-v1.5, CLS pooling, unit length, float16).

Runs under a Python that has torch + transformers (the system python3 here; the project venv
does not carry torch). Only stdlib, numpy, torch and transformers are imported, so it can be run
directly:

    python3 -I src/patentflow/artsearch/embed_bulk.py --index var/artsearch/art.sqlite3 \
        --out var/artsearch/vec

Incremental: it embeds paragraphs whose id is above the highest id already in a shard, and writes
one new shard per run (shard_NNNNN.f16.npy + shard_NNNNN.ids.npy). Paragraphs shorter than
MIN_CHARS (figure captions such as "FIG. 2 is a front view") are skipped. Text past MAX_TOKENS
tokens is truncated, so very long paragraphs are represented by their first ~256 tokens.
"""

from __future__ import annotations

import argparse
import glob
import os
import sqlite3
import sys
import time

import numpy as np

MODEL_ID = "BAAI/bge-small-en-v1.5"
MIN_CHARS = 40
MAX_TOKENS = 256


def model_dir() -> str:
    hub = os.path.expanduser("~/.cache/huggingface/hub/models--BAAI--bge-small-en-v1.5/snapshots")
    snaps = sorted(glob.glob(os.path.join(hub, "*")))
    if not snaps:
        raise SystemExit(f"{MODEL_ID} is not in the Hugging Face cache; download it first")
    return snaps[-1]


def last_embedded_id(out: str) -> int:
    hi = 0
    for f in glob.glob(os.path.join(out, "shard_*.ids.npy")):
        ids = np.load(f, mmap_mode="r")
        if len(ids):
            hi = max(hi, int(ids.max()))
    return hi


def main(argv: list[str] | None = None) -> int:
    import torch
    from transformers import AutoModel, AutoTokenizer

    ap = argparse.ArgumentParser()
    ap.add_argument("--index", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch", type=int, default=512)
    ap.add_argument("--chunk", type=int, default=200_000, help="rows read from SQLite at a time")
    ap.add_argument("--limit", type=int, help="stop after this many paragraphs (testing)")
    a = ap.parse_args(argv)

    os.makedirs(a.out, exist_ok=True)
    start_id = last_embedded_id(a.out)
    shard_no = len(glob.glob(os.path.join(a.out, "shard_*.ids.npy"))) + 1
    db = sqlite3.connect(f"file:{a.index}?mode=ro", uri=True)
    db.execute("PRAGMA busy_timeout = 60000")
    total = db.execute(
        "SELECT COUNT(*) FROM paras WHERE id > ? AND length(text) >= ?", (start_id, MIN_CHARS)
    ).fetchone()[0]
    if a.limit:
        total = min(total, a.limit)
    print(f"embedding {total} paragraph(s) above id {start_id} into shard {shard_no}", flush=True)
    if total == 0:
        return 0

    dev = "cuda" if torch.cuda.is_available() else "cpu"
    tok = AutoTokenizer.from_pretrained(model_dir())
    model = AutoModel.from_pretrained(model_dir()).to(dev).eval()
    if dev == "cuda":
        model = model.half()

    vecs = np.lib.format.open_memmap(
        os.path.join(a.out, f"shard_{shard_no:05d}.f16.tmp.npy"),
        mode="w+",
        dtype=np.float16,
        shape=(total, 384),
    )
    ids_out = np.zeros(total, dtype=np.int64)
    pos, cursor, t0 = 0, start_id, time.time()
    while pos < total:
        rows = db.execute(
            "SELECT id, text FROM paras WHERE id > ? AND length(text) >= ? ORDER BY id LIMIT ?",
            (cursor, MIN_CHARS, min(a.chunk, total - pos)),
        ).fetchall()
        if not rows:
            break
        cursor = rows[-1][0]
        order = sorted(range(len(rows)), key=lambda i: len(rows[i][1]))  # length-bucketed batches
        chunk_vecs = np.zeros((len(rows), 384), dtype=np.float16)
        with torch.inference_mode():
            for b in range(0, len(order), a.batch):
                idx = order[b : b + a.batch]
                enc = tok(
                    [rows[i][1] for i in idx],
                    padding=True,
                    truncation=True,
                    max_length=MAX_TOKENS,
                    return_tensors="pt",
                ).to(dev)
                cls = model(**enc).last_hidden_state[:, 0]
                cls = torch.nn.functional.normalize(cls.float(), dim=-1)
                chunk_vecs[idx] = cls.cpu().numpy().astype(np.float16)
        n = len(rows)
        vecs[pos : pos + n] = chunk_vecs
        ids_out[pos : pos + n] = [r[0] for r in rows]
        pos += n
        rate = pos / (time.time() - t0)
        print(
            f"  {pos}/{total} ({rate:.0f}/s, ETA {(total - pos) / rate / 60:.1f} min)", flush=True
        )
    vecs.flush()
    del vecs
    base = os.path.join(a.out, f"shard_{shard_no:05d}")
    if pos < total:  # rows disappeared mid-run (a re-ingested week): shrink the shard
        v = np.load(base + ".f16.tmp.npy", mmap_mode="r")[:pos]
        np.save(base + ".f16.npy", np.ascontiguousarray(v))
        os.remove(base + ".f16.tmp.npy")
    else:
        os.replace(base + ".f16.tmp.npy", base + ".f16.npy")
    np.save(base + ".ids.npy", ids_out[:pos])  # written last: marks the shard complete
    print(f"EMBED_DONE {pos} vectors in {time.time() - t0:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
