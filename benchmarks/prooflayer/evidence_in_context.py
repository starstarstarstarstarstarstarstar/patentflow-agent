"""No model is asked. For how many required facts is the evidence inside the chunks shown?

The plain pipeline shows the model the K best chunks for a question. A required fact of the
benchmark names its evidence: a document and a quote. If that quote is in none of the K
chunks, no generator can cite it, however good. So this count is a CEILING for any pipeline
that reads K chunks of this ranking, and it separates two reasons for a low score: "the
evidence was never shown" and "the evidence was shown and not used".

BY CONSTRUCTION, on the questions' own evidence quotes (AI-written, unreviewed). It is not a
measure of retrieval quality: a fact can be stated in other passages too.

    .venv/bin/python benchmarks/prooflayer/evidence_in_context.py

Reads the store built by the EvalBench adapter (var/evalbench/prooflayer/<key>/store.sqlite3).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from prooflayer.models import RetrievalQuery, SearchFilter
from prooflayer.retrieve import HybridRetriever, KeywordRetriever, OnnxEmbedder, VectorRetriever
from prooflayer.store import SqliteStore

CACHE = Path("var/evalbench/prooflayer")
COLLECTION = "evalbench"
QUESTIONS = Path("datasets/patent-chem-v1/questions.jsonl")
KS = (8, 16, 24, 40, 80)
HYBRID_DEPTH = 200  # the depth the EvalBench adapter fuses at


def squeeze(text: str) -> str:
    """Spaces and line breaks made the same on both sides before comparing."""
    return " ".join(text.split())


def main() -> None:
    found_stores = sorted(CACHE.glob("*/store.sqlite3"))
    if len(found_stores) != 1:
        sys.exit(f"expected exactly one store under {CACHE}, found {len(found_stores)}")
    store = SqliteStore(found_stores[0])
    names = {d.document_id: d.source_name for d in store.list_documents(collection=COLLECTION)}
    hybrid = HybridRetriever(
        [
            KeywordRetriever(store, store.keyword_index),
            VectorRetriever(store, store.vector_index, OnnxEmbedder()),
        ],
        depth=HYBRID_DEPTH,
    )
    found = dict.fromkeys(KS, 0)
    chars = dict.fromkeys(KS, 0)
    facts = questions = 0
    for line in QUESTIONS.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        question = json.loads(line)
        questions += 1
        hits = hybrid.retrieve(
            RetrievalQuery(
                text=question["question"], top_k=max(KS), where=SearchFilter(collection=COLLECTION)
            )
        )
        for k in KS:
            chars[k] += sum(len(h.chunk.text) for h in hits[:k])
        for fact in question["required_facts"]:
            facts += 1
            for k in KS:
                found[k] += any(
                    names[h.chunk.document_id] == e["doc_id"]
                    and squeeze(e["quote"]) in squeeze(h.chunk.text)
                    for e in fact["evidence"]
                    for h in hits[:k]
                )
    for k in KS:
        print(
            f"K={k:3d}: evidence quote inside a shown chunk for {found[k]:2d} of {facts} facts; "
            f"mean characters shown per question {chars[k] // questions:,}"
        )
    store.close()


if __name__ == "__main__":
    main()
