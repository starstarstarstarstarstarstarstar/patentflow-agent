"""The LLM judge: what it sees, how it decides, and the test it has to pass.

No test here needs a model. `ScriptedClient` stands in for it and answers from a list.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, Field

from evalbench.judge import (
    KAPPA_MIN,
    NO_ANSWER,
    JudgeAnswer,
    agreement_block,
    build_messages,
    calibrate,
    construction_block,
    judge_item,
    judge_labeler_id,
    quote_in_passage,
    run_judge,
    to_record,
    verdict,
)
from evalbench.llm import LLMError, answer_schema, schema_keys
from evalbench.schema import Origin, SupportItem, SupportLabel, reason_mismatch

GUIDE = "GUIDE TEXT: supported means the quote backs the whole statement."


def item(
    item_id: str = "it-1",
    *,
    statement: str = "The slurry is stirred for 2 hours.",
    quote: str = "stirred for 2 hours",
    passage: str | None = "The slurry was stirred for 2 hours and filtered.",
    kind: str = "system_output",
) -> SupportItem:
    return SupportItem(
        item_id=item_id,
        doc_id="doc-1",
        passage_id="doc-1:p1",
        family_id="doc-1",
        statement=statement,
        quote=quote,
        passage_text=passage,
        origin=Origin(kind=kind, source="test", produced_by="test"),
    )


class ScriptedClient:
    """Answers from a list, in order, and remembers everything it was asked."""

    model = "scripted/fake 1"

    def __init__(self, answers: list) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[str, str]] = []

    def complete(self, system, user, answer_model, max_tokens):
        self.asked.append((system, user))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer_model.model_validate(answer)


def says(label: str, reason: str = "none", because: str = "compared the numbers") -> dict:
    return {"because": because, "label": label, "reason": reason}


# --- what the judge sees ------------------------------------------------------------------


def test_the_judge_is_shown_the_guide_the_statement_the_quote_and_the_passage_only():
    client = ScriptedClient([says("supported")])
    judge_item(item(), GUIDE, client)
    system, user = client.asked[0]
    assert GUIDE in system
    assert "The slurry is stirred for 2 hours." in user
    assert "stirred for 2 hours" in user
    assert "The slurry was stirred for 2 hours and filtered." in user


def test_a_support_item_has_no_field_that_could_carry_a_verdict_or_a_label():
    # The judge takes a SupportItem. If someone later adds a label or a verdict to the item,
    # this test fails and the judge's blindness has to be thought about again.
    assert set(SupportItem.model_fields) == {
        "schema_version",
        "item_id",
        "doc_id",
        "passage_id",
        "family_id",
        "statement",
        "quote",
        "passage_text",
        "origin",
    }
    system, user = build_messages(item(), GUIDE)
    assert "origin" not in user and "system_output" not in user


def test_the_answer_schema_has_nothing_that_switches_structured_output_off():
    keys = schema_keys(answer_schema(JudgeAnswer))
    assert "maxLength" not in keys and "pattern" not in keys


def test_a_description_that_mentions_a_banned_word_is_not_a_banned_key():
    class Fine(BaseModel):
        """This text says maxLength and "pattern" but the schema uses neither."""

        text: str

    assert answer_schema(Fine)["properties"]["text"] == {"title": "Text", "type": "string"}


def test_a_schema_with_a_length_limit_is_refused_loudly():
    class Bad(BaseModel):
        text: str = Field(max_length=10)

    with pytest.raises(LLMError, match="maxLength"):
        answer_schema(Bad)


# --- step 1: the address check is done by code ----------------------------------------------


def test_spacing_line_breaks_and_curly_quotes_do_not_count():
    assert quote_in_passage("stirred  for\n2 hours", "It was stirred for 2 hours.")
    assert quote_in_passage("the “green” body", 'heated the "green" body')


def test_a_changed_number_means_the_quote_is_not_there():
    assert not quote_in_passage("dried for 10 minutes", "dried for 5 minutes at 90° C.")


def test_a_quote_that_is_not_in_the_passage_is_invalid_and_the_model_is_not_asked():
    client = ScriptedClient([])
    got = judge_item(item(quote="stirred for 3 hours"), GUIDE, client)
    assert got.label is SupportLabel.invalid_citation
    assert got.reason.value == "quote_not_in_passage"
    assert client.asked == []


def test_no_passage_at_the_address_is_invalid_and_the_model_is_not_asked():
    client = ScriptedClient([])
    got = judge_item(item(passage=None), GUIDE, client)
    assert got.label is SupportLabel.invalid_citation and client.asked == []


# --- step 2: the model's answer becomes a record the schema accepts ---------------------------


def test_a_supported_answer_never_carries_a_reason():
    got = judge_item(item(), GUIDE, ScriptedClient([says("supported", "wrong_number")]))
    assert got.label is SupportLabel.supported and got.reason is None


def test_a_reason_that_does_not_fit_is_dropped_and_the_label_is_kept():
    got = judge_item(item(), GUIDE, ScriptedClient([says("partial", "quote_not_in_passage")]))
    assert got.label is SupportLabel.partial and got.reason is None
    assert "does not fit" in got.note


def test_every_possible_answer_makes_a_record_that_obeys_the_reason_rule():
    reasons = JudgeAnswer.model_json_schema()["properties"]["reason"]["enum"]
    for label in SupportLabel:
        for reason in reasons:
            got = judge_item(item(), GUIDE, ScriptedClient([says(label.value, reason)]))
            record = to_record(got, labeler_id="judge-x", guide_version="1.0")
            assert record.labeler_kind.value == "ai"
            assert reason_mismatch(record.label, record.reason) is None


def test_a_cut_off_answer_is_asked_once_more_with_more_room():
    client = ScriptedClient([LLMError("cut off"), says("partial", "wrong_number")])
    got = judge_item(item(), GUIDE, client)
    assert got.label is SupportLabel.partial and len(client.asked) == 2


def test_the_record_id_and_labeler_id_have_no_spaces():
    assert " " not in judge_labeler_id("scripted/fake 1")
    got = judge_item(item(), GUIDE, ScriptedClient([says("supported")]))
    record = to_record(
        got,
        labeler_id=judge_labeler_id("scripted/fake 1"),
        guide_version="1.0",
        now=datetime(2026, 11, 26, 7, 0, tzinfo=UTC),
    )
    assert record.record_id == "judge-p1-it-1"


def test_a_run_keeps_going_after_a_failure_and_skips_what_is_done():
    items = [item("a"), item("b"), item("c"), item("d")]
    client = ScriptedClient(
        [says("supported"), LLMError("down"), LLMError("down"), says("unsupported", "negation")]
    )
    kept, failed = [], []
    n = run_judge(
        items,
        GUIDE,
        client,
        guide_version="1.0",
        done=["a"],
        on_record=kept.append,
        on_failure=lambda i, why: failed.append(i),
    )
    assert n == 2 and [r.item_id for r in kept] == ["b", "d"] and failed == ["c"]


# --- calibration and the pass rule -----------------------------------------------------------


def test_the_pass_rule_needs_kappa_in_both_groups():
    assert verdict(0.80, 0.75, None)["verdict"] == "PASS"
    assert verdict(0.80, 0.75, None)["c2_gap_to_retest"] == "not measurable"
    assert verdict(KAPPA_MIN, KAPPA_MIN, None)["verdict"] == "PASS"
    assert verdict(0.69, 0.90, None)["verdict"] == "FAIL"
    # The AI-led labels must not carry the pass by themselves.
    assert verdict(0.80, 0.60, None)["verdict"] == "FAIL"
    assert verdict(None, None, None)["verdict"] == "FAIL"


def test_the_gap_to_the_retest_is_used_when_a_retest_exists():
    assert verdict(0.75, 0.75, 0.84)["c2_gap_to_retest"] == "met"
    failed = verdict(0.75, 0.75, 0.90)
    assert failed["c2_gap_to_retest"] == "failed" and failed["verdict"] == "FAIL"


def test_an_item_the_judge_did_not_answer_counts_as_a_disagreement():
    expert = {"a": "supported", "b": "partial", "c": "supported"}
    block = agreement_block(["a", "b", "c"], expert, {"a": "supported", "b": "partial"})
    assert block["n"] == 3 and block["no_answer"] == 1
    assert block["raw_agreement"] == pytest.approx(2 / 3)
    assert block["confusion_matrix"]["supported"][NO_ANSWER] == 1
    assert block["disagreements"] == ["c"]


def test_constructed_items_are_scored_without_any_human_label():
    judge = {"c1": "supported", "c2": "partial", "p1": "unsupported", "p2": "supported"}
    block = construction_block(["c1", "c2"], ["p1", "p2", "p3"], judge)
    assert (block["clean_passed"], block["clean_n"]) == (1, 2)
    # p3 has no answer: an unanswered planted fault is NOT counted as caught.
    assert (block["planted_rejected"], block["planted_n"]) == (1, 3)
    assert block["planted_let_through"] == ["p2", "p3"]


def _records(labels: dict[str, str]) -> list:
    out = []
    for item_id, label in labels.items():
        reason = "none" if label == "supported" else "wrong_number"
        got = judge_item(item(item_id), GUIDE, ScriptedClient([says(label, reason)]))
        out.append(to_record(got, labeler_id="judge-x", guide_version="1.0"))
    return out


def test_calibration_reports_three_groups_and_a_verdict():
    items = [item(f"s{n}") for n in range(6)] + [
        item(f"c{n}", kind="constructed") for n in range(4)
    ]
    expert = {i.item_id: ("supported" if n % 2 else "partial") for n, i in enumerate(items)}
    result = calibrate(
        items,
        _records(expert),
        expert,
        ai_led=["c0", "c1"],
        clean=["c1", "c3"],
        planted=["c0", "c2"],
        retest_kappa=None,
    )
    assert result["verdict"] == "PASS" and result["provisional"] is True
    assert result["groups"]["all_expert_labels"]["n"] == 10
    assert result["groups"]["not_ai_led"]["n"] == 8
    assert result["groups"]["system_outputs_only"]["n"] == 6
    assert result["groups"]["all_expert_labels"]["kappa"] == pytest.approx(1.0)
    assert result["constructed"]["planted_rejected"] == 2


def test_a_judge_that_calls_everything_supported_fails():
    items = [item(f"s{n}") for n in range(10)]
    expert = {i.item_id: ("supported" if n % 2 else "unsupported") for n, i in enumerate(items)}
    result = calibrate(
        items,
        _records({i.item_id: "supported" for i in items}),
        expert,
        ai_led=[],
        clean=[],
        planted=[],
        retest_kappa=None,
    )
    assert result["verdict"] == "FAIL"
    assert result["groups"]["all_expert_labels"]["raw_agreement"] == pytest.approx(0.5)
