"""Retrieval: the embedding model, keyword, vector and hybrid search, and the optional reranker.

Importing this package loads no model and needs no optional package: `onnxruntime` and
`tokenizers` are imported only when an `OnnxEmbedder` or `OnnxCrossEncoderReranker` is made.
"""

from prooflayer.retrieve.embedder import (
    DIMENSION,
    MODEL_REPO,
    QUERY_PREFIX,
    ModelNotInstalled,
    OnnxEmbedder,
    hf_snapshot,
    model_dir,
    text_to_embed,
)
from prooflayer.retrieve.rerank import (
    RERANKER_REPO,
    OnnxCrossEncoderReranker,
    RerankingRetriever,
    reorder,
    reranker_status,
)
from prooflayer.retrieve.retrievers import (
    RRF_K,
    HybridRetriever,
    KeywordRetriever,
    VectorRetriever,
    reciprocal_rank_fusion,
)

__all__ = [
    "DIMENSION",
    "MODEL_REPO",
    "QUERY_PREFIX",
    "RERANKER_REPO",
    "RRF_K",
    "HybridRetriever",
    "KeywordRetriever",
    "ModelNotInstalled",
    "OnnxCrossEncoderReranker",
    "OnnxEmbedder",
    "RerankingRetriever",
    "VectorRetriever",
    "hf_snapshot",
    "model_dir",
    "reciprocal_rank_fusion",
    "reorder",
    "reranker_status",
    "text_to_embed",
]
