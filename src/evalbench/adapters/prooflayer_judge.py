"""The doorway to the judge's prompt, which lives in the ProofLayer engine.

WHY the prompt is not in EvalBench any more: the engine offers the same judge as an optional
second opinion (`prooflayer.verify.judge.JudgeVerifier`). Two copies of one prompt would drift
apart, and then a figure measured for one would be quoted for the other. So there is one copy,
in the engine, and the engine must not import EvalBench.

WHY this file and not a plain import in `evalbench/judge.py`: EvalBench may import a system
only from inside `evalbench/adapters/` (`tests/test_prooflayer_imports.py`). This is the one
line of the harness that knows where the judge's prompt comes from.

What is shared is the prompt, the shape of the answer and the address check. EvalBench keeps
everything that makes it a measurement: which items are judged, the label records, the
calibration against expert labels and the pass rule (`evalbench/judge.py`).

The cost, said plainly: EvalBench's judge and the engine's second opinion are the same judge.
Never grade a pipeline that uses the second opinion with this judge and the same model.
"""

from prooflayer.verify.judge import (
    JUDGE_PROMPT_VERSION,
    SYSTEM_INTRO,
    JudgeAnswer,
    build_messages,
    quote_in_passage,
)

__all__ = [
    "JUDGE_PROMPT_VERSION",
    "SYSTEM_INTRO",
    "JudgeAnswer",
    "build_messages",
    "quote_in_passage",
]
