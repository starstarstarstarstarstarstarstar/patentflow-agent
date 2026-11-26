"""Chunking: a parsed `Document` in, a list of `Chunk`s out, every chunk tied to its page.

One chunker today, `StructureChunker`: by heading and paragraph, with a size limit and an
overlap, tables as their own chunks with the header rows repeated. How it cuts and what it
leaves out: `docs/prooflayer/CHUNKING.md`.
"""

from __future__ import annotations

from prooflayer.chunk.structure import (
    CHUNKER_VERSION,
    MIN_BLOCK_CHARS,
    SkippedBlock,
    StructureChunker,
    coverage,
    skip_reason,
    skipped_blocks,
    split_text,
)

__all__ = [
    "CHUNKER_VERSION",
    "MIN_BLOCK_CHARS",
    "SkippedBlock",
    "StructureChunker",
    "coverage",
    "skip_reason",
    "skipped_blocks",
    "split_text",
]
