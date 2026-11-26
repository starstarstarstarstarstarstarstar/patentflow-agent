"""ProofLayer Cloud: the web service around the engine (sign-in, ownership, jobs).

The engine (`prooflayer`) knows nothing about users. This package adds who is asking and what
they may see. It may import `prooflayer`; it imports neither `patentflow` nor `evalbench`.
Read `docs/cloud/SPEC.md` first.
"""

__version__ = "0.1.0"
