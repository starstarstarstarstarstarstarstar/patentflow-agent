"""EvalBench: a small evaluation harness for systems that retrieve sources and make cited claims.

The harness knows nothing about patents. A system under test is reached through one adapter
file (see `evalbench.adapters`), and `tests/test_evalbench_boundary.py` fails the build if any
other file in this package imports the application it is testing.
"""

__version__ = "0.1.0"
