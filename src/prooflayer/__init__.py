"""ProofLayer: a document intelligence engine whose answers can be checked against the source.

This package must not import `patentflow` or `evalbench` (`tests/test_prooflayer_imports.py`
enforces it). PatentFlow is an application built ON the engine; EvalBench measures it from
outside through an adapter. Start reading at `docs/prooflayer/SPEC.md`.
"""

__version__ = "0.1.0"
