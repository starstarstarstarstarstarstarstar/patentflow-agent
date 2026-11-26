"""Verification: is the quote in the source, and does it back the statement?

- `rules.py`: the rule-based checker, version 5, on plain strings (`check_support`). Moved
  here from PatentFlow in build step 08 as version 4; PatentFlow imports it back.
- `locate.py`: where a found quote sits in the original text.
- `rule_verifier.py`: `RuleVerifier`, the rules behind the `Verifier` interface. The default.
- `judge.py`: `JudgeVerifier`, an OPTIONAL second opinion from a language model that may only
  lower a verdict, and the prompt it shares with EvalBench's judge. Off unless an application
  builds one. It failed its calibration; read that file's first paragraph.

Read `docs/prooflayer/VERIFY.md` for what was measured.
"""

from prooflayer.verify.judge import JudgeAnswer, JudgeClient, JudgeVerifier
from prooflayer.verify.rule_verifier import EvidenceVerdict, RuleVerifier
from prooflayer.verify.rules import VERIFIER_VERSION, RuleResult, check_support

__all__ = [
    "VERIFIER_VERSION",
    "EvidenceVerdict",
    "JudgeAnswer",
    "JudgeClient",
    "JudgeVerifier",
    "RuleResult",
    "RuleVerifier",
    "check_support",
]
