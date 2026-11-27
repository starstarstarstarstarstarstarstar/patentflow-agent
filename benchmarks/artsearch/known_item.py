"""Known-item test for `patentflow art-search`.

draw  : pick N indexed documents with a fixed seed (half applications, half grants), write each
        one's claim-1 sentence to sentences.json. The sentences go to a blind paraphraser (a fresh
        model given only the sentences) which writes paraphrases.json: [{"id": .., "paraphrase": ..}].
score : search each paraphrase in FTS and hybrid mode (top 10) and report whether the source
        document (exact) or its family (same application) was found, and at what rank.

    .venv/bin/python benchmarks/artsearch/known_item.py draw
    .venv/bin/python benchmarks/artsearch/known_item.py score
"""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

from patentflow.artsearch.search import art_search
from patentflow.artsearch.store import ArtStore

HERE = Path(__file__).resolve().parent
INDEX = HERE.parents[1] / "var/artsearch/art.sqlite3"
VEC = HERE.parents[1] / "var/artsearch/vec"
# Any fixed number works: it only makes the draw repeatable. Changed on 2026-11-27 from a value
# that named something private; no draw was ever saved, so no result depended on the old value.
SEED = 20261124
N = 10


def _claim_sentence(text: str, max_words: int = 70) -> str:
    t = re.sub(r"^\s*1\s*\.\s*", "", text).strip()
    words = t.split()
    return " ".join(words[:max_words])


def draw() -> None:
    s = ArtStore(INDEX, readonly=True)
    rng = random.Random(SEED)
    out = []
    for doc_type in ("app", "grant"):
        ids = [
            r[0]
            for r in s.db.execute("SELECT id FROM docs WHERE doc_type = ? ORDER BY id", (doc_type,))
        ]
        rng.shuffle(ids)
        got = 0
        for i in ids:
            row = s.db.execute(
                "SELECT d.pub_no, d.title, p.text FROM docs d JOIN paras p ON p.doc_id = d.id"
                " WHERE d.id = ? AND p.section = 'claims' AND p.num = '1'",
                (i,),
            ).fetchone()
            if not row or len(row[2].split()) < 20:
                continue
            out.append(
                {
                    "id": len(out) + 1,
                    "pub_no": row[0],
                    "title": row[1],
                    "sentence": _claim_sentence(row[2]),
                }
            )
            got += 1
            if got == N // 2:
                break
    (HERE / "sentences.json").write_text(json.dumps(out, indent=1))
    blind = [{"id": x["id"], "sentence": x["sentence"]} for x in out]
    (HERE / "sentences_blind.json").write_text(json.dumps(blind, indent=1))
    print(f"wrote {len(out)} sentences")


def score() -> None:
    s = ArtStore(INDEX, readonly=True)
    src = {x["id"]: x for x in json.loads((HERE / "sentences.json").read_text())}
    para = json.loads((HERE / "paraphrases.json").read_text())
    from patentflow.artsearch.vectors import QueryEncoder, VectorIndex

    vindex, enc = VectorIndex(VEC), QueryEncoder()
    rows = []
    for p in para:
        x = src[p["id"]]
        appl = s.db.execute("SELECT appl_no FROM docs WHERE pub_no = ?", (x["pub_no"],)).fetchone()[
            0
        ]
        fam = {r[0] for r in s.db.execute("SELECT pub_no FROM docs WHERE appl_no = ?", (appl,))}
        row = {"id": x["id"], "pub_no": x["pub_no"], "paraphrase": p["paraphrase"]}
        for mode in ("fts", "hybrid"):
            res = art_search(
                s, p["paraphrase"], mode=mode, k=10, vec_dir=VEC, vindex=vindex, encoder=enc
            )
            pubs = [r.pub_no for r in res]
            row[f"{mode}_rank"] = pubs.index(x["pub_no"]) + 1 if x["pub_no"] in pubs else None
            fr = [i + 1 for i, q in enumerate(pubs) if q in fam]
            row[f"{mode}_family_rank"] = fr[0] if fr else None
        rows.append(row)
    n = len(rows)
    summary = {}
    for mode in ("fts", "hybrid"):
        summary[mode] = {
            "recall_at_10_exact": sum(r[f"{mode}_rank"] is not None for r in rows) / n,
            "recall_at_10_family": sum(r[f"{mode}_family_rank"] is not None for r in rows) / n,
            "mrr_exact": sum(1 / r[f"{mode}_rank"] for r in rows if r[f"{mode}_rank"]) / n,
        }
    (HERE / "known_item_results.json").write_text(
        json.dumps({"summary": summary, "rows": rows}, indent=1)
    )
    for r in rows:
        print(
            f"{r['id']:>2} {r['pub_no']:<17} fts {r['fts_rank']!s:>4} (fam {r['fts_family_rank']!s:>4})"
            f"  hybrid {r['hybrid_rank']!s:>4} (fam {r['hybrid_family_rank']!s:>4})"
        )
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    {"draw": draw, "score": score}[sys.argv[1]]()
