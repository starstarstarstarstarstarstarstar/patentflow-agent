"""The embedding model: text in, vectors out.

In plain words: an embedding model turns a text into a list of numbers (a vector) so that two
texts about the same thing get vectors that point the same way. Search by meaning is then
arithmetic: turn the question into a vector and look for the stored vectors closest to it.

The model is BAAI/bge-small-en-v1.5 (384 numbers per text), run from its ONNX file on the
processor. ONNX is a file format for a trained model that a small runtime (`onnxruntime`) can
execute without PyTorch, which is why no multi-gigabyte package is needed to search.

This is the ONE implementation of that model in the repository. PatentFlow's art search used to
carry its own copy; `patentflow.artsearch.vectors.QueryEncoder` is now a thin subclass of
`OnnxEmbedder`, and `tests/test_prooflayer_embedder.py` proves the numbers did not change.

The model files are NOT downloaded by this module. They are read from the Hugging Face cache
folder; if they are not there the error says so and nothing is fetched behind your back.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from prooflayer.interfaces import TextRole

MODEL_REPO = "BAAI/bge-small-en-v1.5"
# The model was trained with this sentence in front of every QUESTION and nothing in front of a
# passage. Leaving it out makes the question vectors slightly worse, so it is part of the model.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
DIMENSION = 384
# The longest text the model can read, in tokens (word pieces). Longer text is cut off here.
MODEL_MAX_TOKENS = 512
MODEL_FILES = ("tokenizer.json", "onnx/model.onnx")


class ModelNotInstalled(RuntimeError):
    """The model files are not on this machine. The message says which and where it looked."""


def hf_snapshot(repo: str, files: Sequence[str] = ()) -> Path:
    """The folder of a model in the Hugging Face cache (the newest snapshot that is there).

    `repo` is "owner/name". Raises `ModelNotInstalled` when the folder or one of `files` is
    missing. It only looks; it never downloads.
    """
    hub = Path.home() / ".cache/huggingface/hub" / ("models--" + repo.replace("/", "--"))
    snapshots = sorted((hub / "snapshots").glob("*"))
    if not snapshots:
        raise ModelNotInstalled(f"{repo} is not in the Hugging Face cache")
    folder = snapshots[-1]
    absent = [name for name in files if not (folder / name).is_file()]
    if absent:
        raise ModelNotInstalled(f"{repo}: file(s) missing in {folder.name}: {', '.join(absent)}")
    return folder


def model_dir() -> Path:
    """The folder of the embedding model. Kept under this name because PatentFlow calls it."""
    return hf_snapshot(MODEL_REPO)


class OnnxEmbedder:
    """`Embedder` for bge-small-en-v1.5.

    `embed(texts, role=...)` is the engine's interface: any number of texts, unit-length rows.
    `encode(texts, query=...)` is ONE call to the model for ONE batch, exactly what PatentFlow's
    encoder always did; `embed` is built on it.
    """

    dimension = DIMENSION

    def __init__(
        self,
        folder: Path | None = None,
        *,
        max_tokens: int = MODEL_MAX_TOKENS,
        batch_size: int = 8,
    ) -> None:
        # Imported here, not at the top of the file: the engine can then be imported (and its
        # other parts used) on a machine without these two packages.
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = folder or hf_snapshot(MODEL_REPO, MODEL_FILES)
        self.folder = Path(folder)
        self.max_tokens = max_tokens
        self.batch_size = batch_size
        self.tok: Any = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
        self.tok.enable_truncation(max_tokens)
        # Padding: the texts of one batch are filled up to the length of the longest, because
        # the model takes a rectangle of numbers. The attention mask tells it which are filler.
        self.tok.enable_padding()
        options = ort.SessionOptions()
        options.log_severity_level = 3  # errors only
        self.sess: Any = ort.InferenceSession(
            str(self.folder / "onnx/model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        # The name carries everything that changes the vectors: the model, the exact published
        # version of its files, and where texts are cut. Stored vectors are tied to this name.
        self.name = f"{MODEL_REPO}@{self.folder.name[:12]}:onnx:{max_tokens}"

    def encode(self, texts: list[str], *, query: bool) -> np.ndarray:
        """One batch through the model. `query=True` puts the question instruction in front."""
        texts = [(QUERY_PREFIX + t) if query else t for t in texts]
        enc = self.tok.encode_batch(texts)
        ids = np.array([e.ids for e in enc], dtype=np.int64)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        # [0] = the first output (one vector per token); [:, 0] = the vector of the first token
        # of each text. This model was trained so that the first token's vector stands for the
        # whole text.
        out = self.sess.run(
            None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        )[0][:, 0]
        # Divide each row by its length, so every vector has length 1 and a dot product of two
        # of them IS their cosine similarity.
        return (out / np.linalg.norm(out, axis=1, keepdims=True)).astype(np.float32)

    def embed(self, texts: Sequence[str], *, role: TextRole) -> np.ndarray:
        if role not in ("query", "passage"):
            raise ValueError(f"role must be 'query' or 'passage', not {role!r}")
        out = np.zeros((len(texts), self.dimension), dtype=np.float32)
        # Shortest first: a batch is padded to its longest text, so batches of similar length
        # waste the least work. Each vector is written back to its own row, so the order of the
        # result is the order of `texts`.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        for start in range(0, len(order), self.batch_size):
            rows = order[start : start + self.batch_size]
            out[rows] = self.encode([texts[i] for i in rows], query=role == "query")
        return out


def text_to_embed(heading_path: Sequence[str], text: str) -> str:
    """What is embedded for a chunk: its headings, then its text.

    `Chunk.text` never holds the heading (it must equal the page text at its spans), but a
    paragraph under "Example 3" means more with those words in front. Every caller that embeds
    chunks uses this one function, so stored vectors and later ones are made the same way.
    """
    return "\n".join([*heading_path, text]) if heading_path else text
