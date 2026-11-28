"""The optional second-opinion judge in the engine, and the prompt it shares with EvalBench.

No test here calls a model. `ScriptedClient` answers from a list.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys

import pytest
from prooflayer_fakes import BlockChunker, TextParser

import evalbench.judge as evalbench_judge
from evalbench.llm import LLMError, OpenAICompatibleClient, answer_schema
from evalbench.schema import Origin, SupportItem
from prooflayer.interfaces import Verifier
from prooflayer.models import Claim, Evidence, SupportStatus
from prooflayer.verify import JudgeVerifier, RuleVerifier
from prooflayer.verify import judge as engine_judge
from prooflayer.verify.judge import JudgeAnswer, JudgeClient

# sha256 of what the judge sends, taken from `src/evalbench/judge.py` at commit 62e1d23, BEFORE
# the prompt moved into the engine. The 200 published judge labels
# (datasets/patent-chem-v1/provisional/support_judge_labels.jsonl) were made with these bytes.
# If one of these three moves, the prompt changed: bump JUDGE_PROMPT_VERSION, and the published
# labels and their calibration no longer describe the judge.
SCHEMA_SHA = "e6a50874ede1f1d289af22f569cd006147707f4af725d3c34354a278d8aec0f8"
INTRO_SHA = "5035148d795b26fbda918ea8623d572809fd0b03cd6b32c811df581b864c497d"
MESSAGES_SHA = "a851be14dc0e0817449e8824cb2d5fa513d791b099ddffa87e477b7ded760bf2"

GUIDE = "Made-up guide: say supported only if the quote carries the whole statement."


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ---- one prompt, the same bytes as before


def test_the_answer_schema_is_byte_for_byte_what_it_was():
    assert sha(json.dumps(answer_schema(JudgeAnswer), sort_keys=True)) == SCHEMA_SHA


def test_the_system_text_is_byte_for_byte_what_it_was():
    assert sha(engine_judge.SYSTEM_INTRO) == INTRO_SHA


def test_evalbench_builds_the_same_two_messages_as_before():
    item = SupportItem(
        item_id="it-1",
        doc_id="P",
        passage_id="P:7",
        family_id="P",
        statement="The alloy contains 3 wt% Cr.",
        quote="3 wt. % Cr",
        passage_text="The alloy holds 3 wt. % Cr.\nIt is cast.",
        origin=Origin(kind="system_output", source="test", produced_by="test"),
    )
    system, user = evalbench_judge.build_messages(item, "GUIDE TEXT\n")
    assert sha(system + "\x00" + user) == MESSAGES_SHA


def test_evalbench_and_the_engine_hold_one_copy_not_two():
    assert evalbench_judge.JudgeAnswer is engine_judge.JudgeAnswer
    assert evalbench_judge.quote_in_passage is engine_judge.quote_in_passage
    assert evalbench_judge.SYSTEM_INTRO is engine_judge.SYSTEM_INTRO
    assert evalbench_judge.JUDGE_PROMPT_VERSION == engine_judge.JUDGE_PROMPT_VERSION == 1
    source = evalbench_judge.__file__
    with open(source, encoding="utf-8") as f:
        assert "You are a careful labeller" not in f.read()


def test_importing_the_judge_loads_neither_the_application_nor_numpy():
    # EvalBench's judge now reaches into the engine. It must still not load PatentFlow, and
    # the prompt must not drag in the engine's heavier parts.
    code = (
        "import sys, evalbench.judge\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in ('patentflow', 'numpy')))\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def test_evalbenchs_model_client_fits_the_engines_idea_of_a_client():
    # No request is sent: the class is only built and looked at.
    assert isinstance(OpenAICompatibleClient(), JudgeClient)


# ---- the second opinion

TEXT = "The slurry was stirred for 2 hours and filtered.\n\nThe yield was 5 g of white powder."


class ScriptedClient:
    """Answers from a list, in order, and remembers what it was asked. An exception in the
    list is raised instead of returned."""

    model = "scripted/fake 1"

    def __init__(self, answers: list) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[str, str, int]] = []

    def complete(self, system, user, answer_model, max_tokens):
        self.asked.append((system, user, max_tokens))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def says(label: str, because: str = "compared the hours") -> JudgeAnswer:
    return JudgeAnswer(
        because=because, label=label, reason="none" if label == "supported" else "other"
    )


def setup(statement: str, *quotes: tuple[int, str]):
    document = TextParser().parse(TEXT.encode(), source_name="made-up.txt")
    chunks = BlockChunker().chunk(document)
    draft = Claim(
        claim_id="clm-1",
        statement=statement,
        evidence=[
            Evidence(chunk_id=chunks[i].chunk_id, document_id=document.document_id, quote=q)
            for i, q in quotes
        ],
    )
    return draft, {c.chunk_id: c for c in chunks}


# The quote holds the statement's subject: version 8 rule A holds back a quote without it.
GOOD = ("The slurry was stirred for 2 hours.", (0, "The slurry was stirred for 2 hours"))


def judge_with(answers: list) -> tuple[JudgeVerifier, ScriptedClient]:
    client = ScriptedClient(answers)
    return JudgeVerifier(RuleVerifier(), client, GUIDE), client


def test_it_is_a_verifier_and_its_name_says_both_parts():
    verifier, _ = judge_with([])
    assert isinstance(verifier, Verifier)
    assert verifier.name == "rules/8+judge/1"


def test_it_refuses_to_run_without_a_guide():
    with pytest.raises(ValueError, match="labelling guide"):
        JudgeVerifier(RuleVerifier(), ScriptedClient([]), "   ")


def test_when_the_judge_agrees_the_claim_stays_supported_and_says_who_looked():
    verifier, client = judge_with([says("supported")])
    draft, known = setup(*GOOD)
    checked = verifier.verify(draft, known)
    assert checked.support is SupportStatus.supported
    assert checked.verifier == "rules/8+judge/1"
    last = checked.checks[-1]
    assert (last.name, last.passed) == ("model_judge", True)
    assert last.detail == "scripted/fake 1: compared the hours"
    # The rule checks are all still there, in front.
    assert checked.checks[0].name == "citation_exists"
    (system, user, max_tokens) = client.asked[0]
    assert GUIDE in system and "stirred for 2 hours" in user and max_tokens == 200


@pytest.mark.parametrize("label", ["partial", "unsupported", "invalid_citation"])
def test_when_the_judge_disagrees_the_claim_drops_to_partial_never_lower(label):
    verifier, _ = judge_with([says(label, "the statement adds a detail")])
    draft, known = setup(*GOOD)
    checked = verifier.verify(draft, known)
    assert checked.support is SupportStatus.partial
    assert f"model judge said {label}; needs human review" in checked.warnings
    assert (checked.checks[-1].name, checked.checks[-1].passed) == ("model_judge", False)
    # The quote keeps its place on the page: a person is about to read it.
    assert checked.evidence[0].located


@pytest.mark.parametrize(
    ("statement", "quote"),
    [
        ("The slurry was stirred for 3 hours.", "stirred for 2 hours"),  # rules: unsupported
        ("The slurry was stirred for 2 hours.", "stirred for 2 days"),  # quote not in the text
    ],
)
def test_the_judge_is_never_asked_about_a_claim_the_rules_refused(statement, quote):
    # ... so it cannot raise a verdict, whatever it would have said.
    verifier, client = judge_with([says("supported")])
    draft, known = setup(statement, (0, quote))
    checked = verifier.verify(draft, known)
    assert checked == RuleVerifier().verify(draft, known)
    assert client.asked == []


def test_no_answer_twice_is_no_second_opinion_and_the_claim_is_held_for_review():
    verifier, client = judge_with([LLMError("cut off"), LLMError("cut off again")])
    draft, known = setup(*GOOD)
    checked = verifier.verify(draft, known)
    assert checked.support is SupportStatus.partial
    assert "model judge said nothing usable; needs human review" in checked.warnings
    assert "LLMError: cut off again" in checked.checks[-1].detail
    # The second try gets three times the room, like EvalBench's judge.
    assert [asked[2] for asked in client.asked] == [200, 600]


def test_one_failed_call_then_an_answer_counts_as_the_answer():
    verifier, client = judge_with([TimeoutError("slow"), says("supported")])
    draft, known = setup(*GOOD)
    assert verifier.verify(draft, known).support is SupportStatus.supported
    assert len(client.asked) == 2


def test_with_two_quotes_the_judge_is_shown_the_one_the_rules_accepted():
    # Quote 1 is real but does not carry the statement; quote 2 does. The judge must be shown
    # quote 2 and nothing else: liking quote 1 must not be able to keep the claim supported.
    verifier, client = judge_with([says("unsupported")])
    draft, known = setup(
        "The slurry was stirred for 2 hours.",
        (1, "white powder"),
        (0, "The slurry was stirred for 2 hours"),
    )
    checked = verifier.verify(draft, known)
    assert len(client.asked) == 1
    assert "QUOTE:\nThe slurry was stirred for 2 hours\n" in client.asked[0][1]
    assert checked.support is SupportStatus.partial


def test_whatever_the_judge_says_the_verdict_is_never_better_than_the_rules_gave():
    order = ["invalid_citation", "unsupported", "unverified", "partial", "supported"]
    cases = [
        GOOD,
        ("The slurry was stirred for 3 hours.", (0, "stirred for 2 hours")),
        ("The slurry was not stirred for 2 hours.", (0, "stirred for 2 hours")),
        ("The yield was 5 g.", (1, "yield was 5 g")),
    ]
    for statement, quote in cases:
        draft, known = setup(statement, quote)
        by_rules = RuleVerifier().verify(draft, known).support.value
        for label in ("supported", "partial", "unsupported", "invalid_citation"):
            verifier, _ = judge_with([says(label)] * 2)
            with_judge = verifier.verify(draft, known).support.value
            assert order.index(with_judge) <= order.index(by_rules), (statement, label)


# ---- the computed effect of the judge (benchmarks/evalbench/second_opinion_effect.py)


def test_the_script_applies_the_same_rule_as_the_verifier():
    # The table in docs/prooflayer/VERIFY.md is COMPUTED from stored judge answers by a small
    # function in the script. It only describes `JudgeVerifier` if the two apply one rule.
    from test_verification_moved import load_script

    script = load_script("second_opinion_effect")
    cases = [
        GOOD,
        ("The slurry was stirred for 3 hours.", (0, "stirred for 2 hours")),
        ("The slurry was not stirred for 2 hours.", (0, "stirred for 2 hours")),
    ]
    seen = set()
    for statement, quote in cases:
        draft, known = setup(statement, quote)
        by_rules = RuleVerifier().verify(draft, known).support.value
        seen.add(by_rules)
        for label in ("supported", "partial", "unsupported", "invalid_citation"):
            verifier, _ = judge_with([says(label)])
            assert verifier.verify(draft, known).support.value == script.with_second_opinion(
                by_rules, label
            ), (statement, label)
        # No answer at all is treated like a disagreement, in both.
        verifier, _ = judge_with([LLMError("down"), LLMError("down")])
        assert verifier.verify(draft, known).support.value == script.with_second_opinion(
            by_rules, None
        )
    assert "supported" in seen and len(seen) >= 2


def test_the_figures_in_the_docs_are_what_the_script_prints(capsys):
    # No number in VERIFY.md or EVAL.md was typed by hand; this keeps it that way.
    from pathlib import Path

    from test_verification_moved import load_script

    docs = Path(__file__).resolve().parents[1] / "docs" / "prooflayer"
    assert load_script("second_opinion_effect").main() == 0
    printed = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(printed) > 15
    verify_md = (docs / "VERIFY.md").read_text(encoding="utf-8")
    missing = [line for line in printed if line not in verify_md]
    assert missing == [], "VERIFY.md does not show what the script prints now"
    eval_md = (docs / "EVAL.md").read_text(encoding="utf-8")
    for figure in (
        "| 121 | 104 |",
        "| 20 of 20 | 18 of 20 |",
        "| 18 of 20 | 19 of 20 |",
        "40 of 41 (0.874 to 0.996) | 35 of 35 (0.901 to 1.000)",
        "40 of 50 (0.670 to 0.888) | 35 of 50 (0.562 to 0.809)",
        "47 of 72 (0.538 to 0.752) | 43 of 72 (0.482 to 0.703)",
    ):
        assert figure in eval_md, figure
    # The table holds version 4 figures; the notes under it carry each later version. The
    # script prints version 8 now (rule A), and every figure it prints is in the version 8 note.
    assert "reads 123 and 106" in eval_md and "reads 133 and 106" in eval_md
    assert "40 of 43 (0.814 to 0.976)" in eval_md
    assert "111" in printed[3] and "93" in printed[3], printed[3]
    note = eval_md[eval_md.index("Under rules version 8") :]
    note = " ".join(note[: note.index("\n\n")].split())
    for row in printed[3:4] + printed[6:8] + printed[11:14]:
        cells = [c.strip() for c in row.split("  ") if c.strip()][1:]
        assert len(cells) == 2, row  # after the label: rules alone, then rules + judge
        assert f"{cells[0]} and {cells[1]}" in note, row
