"""Version 2 of the support judge: yes-or-no questions, the label worked out by code.

No test here needs a model. `ScriptedClient` stands in for it and answers from a list.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evalbench.judge import NO_ANSWER
from evalbench.judge_split import JudgeSplit
from evalbench.judge_v2 import (
    JUDGE_PROMPT_VERSION,
    KAPPA_MIN,
    QUESTIONS,
    SYSTEM_INTRO,
    JudgeAnswerV2,
    build_messages,
    calibrate_v2,
    judge_item_v2,
    judge_labeler_id_v2,
    label_from_answers,
    to_record_v2,
    verdict_v2,
)
from evalbench.llm import LLMError, answer_schema, schema_keys
from evalbench.schema import Origin, SupportItem, SupportLabel, reason_mismatch

GUIDE = "GUIDE TEXT: supported means the quote backs the whole statement."
ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-chem-v1"


def item(
    item_id: str = "it-1",
    *,
    doc_id: str = "doc-1",
    statement: str = "The slurry is stirred for 2 hours.",
    quote: str = "stirred for 2 hours",
    passage: str | None = "The slurry was stirred for 2 hours and filtered.",
    kind: str = "system_output",
) -> SupportItem:
    return SupportItem(
        item_id=item_id,
        doc_id=doc_id,
        passage_id=f"{doc_id}:p1",
        family_id=doc_id,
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


def yes(*true_questions: str, gap: str = "nothing") -> dict:
    """An answer in which exactly the named questions are answered yes."""
    answer = {"statement_asserts": "stirring for 2 hours", "not_in_quote": gap}
    answer.update({q: q in true_questions for q in QUESTIONS})
    return answer


# --- the label is worked out by code ----------------------------------------------------------


def test_five_times_no_is_supported_with_no_reason():
    assert label_from_answers(JudgeAnswerV2(**yes())) == (SupportLabel.supported, None)


@pytest.mark.parametrize(
    ("question", "label"),
    [
        # The guide's own worked calls: A, B, E and F are `unsupported`; C and D are `partial`.
        ("negation", "unsupported"),
        ("background_art", "unsupported"),
        ("wrong_entity", "unsupported"),
        ("wrong_number", "partial"),
        ("over_generalised", "partial"),
    ],
)
def test_each_reason_gives_the_label_of_the_guides_worked_call(question, label):
    got_label, got_reason = label_from_answers(JudgeAnswerV2(**yes(question)))
    assert (got_label.value, got_reason.value) == (label, question)


def test_with_two_reasons_the_first_in_the_guides_table_decides():
    # "Exactly one reason: the first that applies, top to bottom." A wrong number AND a wrong
    # entity is `wrong_entity`, so the label is `unsupported`, not `partial`.
    label, reason = label_from_answers(JudgeAnswerV2(**yes("wrong_number", "wrong_entity")))
    assert (label.value, reason.value) == ("unsupported", "wrong_entity")
    label, reason = label_from_answers(JudgeAnswerV2(**yes("over_generalised", "wrong_number")))
    assert (label.value, reason.value) == ("partial", "wrong_number")


def test_the_questions_are_the_guides_reasons_in_the_guides_order():
    assert QUESTIONS == (
        "negation",
        "background_art",
        "wrong_entity",
        "wrong_number",
        "over_generalised",
    )


def test_the_model_cannot_name_a_label_at_all():
    # The point of version 2: the model answers questions, code derives the label. If a
    # `label` field came back into the answer, the model would be choosing again.
    fields = set(JudgeAnswerV2.model_fields)
    assert fields == {"statement_asserts", "not_in_quote", *QUESTIONS}
    keys = schema_keys(answer_schema(JudgeAnswerV2))
    assert "maxLength" not in keys and "pattern" not in keys


# --- one item ----------------------------------------------------------------------------------


def test_the_address_check_is_still_code_and_the_model_is_not_asked():
    client = ScriptedClient([])
    got = judge_item_v2(item(quote="stirred for 3 hours"), GUIDE, client)
    assert got.label is SupportLabel.invalid_citation
    assert got.reason.value == "quote_not_in_passage" and client.asked == []
    got = judge_item_v2(item(passage=None), GUIDE, client)
    assert got.label is SupportLabel.invalid_citation and client.asked == []


def test_a_model_answer_becomes_a_judgment_with_the_models_own_words_in_the_note():
    client = ScriptedClient([yes("wrong_number", gap="statement says 3 hours, quote says 2")])
    got = judge_item_v2(item(), GUIDE, client)
    assert (got.label.value, got.reason.value) == ("partial", "wrong_number")
    assert "statement says 3 hours, quote says 2" in got.note
    system, user = client.asked[0]
    assert GUIDE in system
    for text in ("The slurry is stirred for 2 hours.", "stirred for 2 hours", "and filtered."):
        assert text in user
    assert "origin" not in user and "system_output" not in user


def test_a_cut_off_answer_is_asked_once_more_and_then_given_up():
    client = ScriptedClient([LLMError("cut off"), yes()])
    assert judge_item_v2(item(), GUIDE, client).label is SupportLabel.supported
    assert len(client.asked) == 2
    with pytest.raises(LLMError):
        judge_item_v2(item(), GUIDE, ScriptedClient([LLMError("a"), LLMError("b")]))


def test_every_possible_answer_makes_a_record_the_schema_accepts():
    for n in range(2 ** len(QUESTIONS)):
        chosen = [q for bit, q in enumerate(QUESTIONS) if n >> bit & 1]
        got = judge_item_v2(item(), GUIDE, ScriptedClient([yes(*chosen)]))
        record = to_record_v2(got, labeler_id="judge-x", guide_version="1.0")
        assert record.labeler_kind.value == "ai"
        assert reason_mismatch(record.label, record.reason) is None


def test_the_record_says_it_is_version_two():
    assert JUDGE_PROMPT_VERSION == 2
    got = judge_item_v2(item(), GUIDE, ScriptedClient([yes()]))
    labeler = judge_labeler_id_v2("scripted/fake 1")
    record = to_record_v2(got, labeler_id=labeler, guide_version="1.0")
    assert record.record_id == "judge-p2-it-1"
    assert labeler.endswith("prompt2") and " " not in labeler


# --- the prompt --------------------------------------------------------------------------------


def test_the_prompt_never_tells_the_judge_to_accept_a_changed_unit():
    # Three expert labels are known to be wrong: a changed unit was accepted. Version 2 must
    # not learn that from the key. The prompt says the opposite, in so many words.
    assert "units may not differ" in SYSTEM_INTRO and "mg is not g" in SYSTEM_INTRO
    lowered = SYSTEM_INTRO.lower()
    for forbidden in ("ignore the unit", "units do not matter", "accept a changed unit"):
        assert forbidden not in lowered


def test_no_benchmark_item_is_quoted_in_the_prompt():
    # The worked examples in the prompt are made up. If a statement or a quote of the real
    # dataset were pasted in as an example, the judge would have seen a test item. This reads
    # every item by program; nobody looks at them.
    prompt = " ".join(SYSTEM_INTRO.split()).lower()
    with (REAL / "support_items.jsonl").open(encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    assert len(rows) == 200
    for row in rows:
        for field in ("statement", "quote"):
            text = " ".join(row[field].split()).lower()
            # Very short quotes ("5 nm") could sit in any text by accident; skip those.
            if len(text) >= 25:
                assert text not in prompt, f"{row['item_id']} {field} is in the prompt"


def test_the_system_text_is_the_same_for_every_item():
    first, _ = build_messages(item("a", statement="One thing."), GUIDE)
    second, _ = build_messages(item("b", statement="Another thing."), GUIDE)
    assert first == second


# --- the rule of version 2 ---------------------------------------------------------------------


def test_the_bar_is_the_same_as_for_version_one():
    from evalbench.judge import KAPPA_MIN as OLD

    assert KAPPA_MIN == OLD == 0.70


def test_the_verdict_needs_both_held_out_groups_and_nothing_else():
    assert verdict_v2(0.80, 0.75)["verdict"] == "PASS"
    assert verdict_v2(0.70, 0.70)["verdict"] == "PASS"
    assert verdict_v2(0.69, 0.90)["verdict"] == "FAIL"
    # The AI-led labels must not carry the pass by themselves.
    assert verdict_v2(0.80, 0.60)["verdict"] == "FAIL"
    assert verdict_v2(None, None)["verdict"] == "FAIL"
    assert verdict_v2(0.80, 0.75)["c2_gap_to_retest"] == "not measurable"


def _records(labels: dict[str, str]) -> list:
    answer_for = {
        "supported": yes(),
        "partial": yes("wrong_number"),
        "unsupported": yes("negation"),
    }
    out = []
    for item_id, label in labels.items():
        if label == "invalid_citation":
            got = judge_item_v2(item(item_id, quote="not there"), GUIDE, ScriptedClient([]))
        else:
            got = judge_item_v2(item(item_id), GUIDE, ScriptedClient([answer_for[label]]))
        out.append(to_record_v2(got, labeler_id="judge-x", guide_version="1.0"))
    return out


def _two_halves():
    """Ten development items in document D, ten held-out items in document H."""
    dev = [item(f"d{n}", doc_id="D") for n in range(10)]
    held = [item(f"h{n}", doc_id="H") for n in range(10)]
    labels = ["supported", "partial", "unsupported", "invalid_citation", "supported"] * 2
    expert = {i.item_id: labels[n % 10] for n, i in enumerate([*dev, *held])}
    split = JudgeSplit(frozenset({"D"}), frozenset({"H"}))
    return dev, held, expert, split


def test_only_the_held_out_half_decides_the_verdict():
    dev, held, expert, split = _two_halves()
    # Perfect on the development half, always "supported" on the held-out half.
    judged = {i.item_id: expert[i.item_id] for i in dev} | {i.item_id: "supported" for i in held}
    result = calibrate_v2(
        [*dev, *held], _records(judged), expert, split, ai_led=[], clean=[], planted=[]
    )
    assert result["verdict"] == "FAIL"
    assert result["halves"]["development"]["groups"]["all"]["kappa"] == pytest.approx(1.0)
    assert result["halves"]["held_out"]["groups"]["all"]["n"] == 10
    assert "not evidence" in result["halves"]["development"]["standing"]

    # The other way round: poor on the half it was shaped on, perfect on the held-out half.
    judged = {i.item_id: "supported" for i in dev} | {i.item_id: expert[i.item_id] for i in held}
    result = calibrate_v2(
        [*dev, *held], _records(judged), expert, split, ai_led=[], clean=[], planted=[]
    )
    assert result["verdict"] == "PASS" and result["provisional"] is True


def test_a_held_out_item_without_an_answer_counts_against_the_judge():
    dev, held, expert, split = _two_halves()
    judged = {i.item_id: expert[i.item_id] for i in [*dev, *held] if i.item_id != "h0"}
    result = calibrate_v2(
        [*dev, *held], _records(judged), expert, split, ai_led=[], clean=[], planted=[]
    )
    block = result["halves"]["held_out"]["groups"]["all"]
    assert block["no_answer"] == 1 and block["confusion_matrix"]["supported"][NO_ANSWER] == 1
    assert block["raw_agreement"] == pytest.approx(0.9)


def test_ai_led_labels_cannot_carry_a_pass_on_the_held_out_half():
    dev, held, expert, split = _two_halves()
    led = ["h0", "h1", "h2", "h3", "h4"]
    # Right on the five AI-led held-out items, "supported" on the five that are not.
    judged = {i.item_id: expert[i.item_id] for i in dev}
    judged |= {i.item_id: (expert[i.item_id] if i.item_id in led else "supported") for i in held}
    result = calibrate_v2(
        [*dev, *held], _records(judged), expert, split, ai_led=led, clean=[], planted=[]
    )
    assert result["halves"]["held_out"]["groups"]["not_ai_led"]["n"] == 5
    assert result["c1_held_out_not_ai_led"] is False and result["verdict"] == "FAIL"


def test_constructed_items_are_scored_per_half_without_a_human_label():
    dev, held, expert, split = _two_halves()
    judged = {i.item_id: expert[i.item_id] for i in [*dev, *held]}
    result = calibrate_v2(
        [*dev, *held],
        _records(judged),
        expert,
        split,
        ai_led=[],
        clean=["d0", "h0", "h1"],  # h1 is judged `partial`: a clean item refused
        planted=["d1", "h2", "h5"],  # h5 is judged `supported`: a fault let through
    )
    held_c = result["halves"]["held_out"]["constructed"]
    assert (held_c["clean_passed"], held_c["clean_n"]) == (1, 2)
    assert (held_c["planted_rejected"], held_c["planted_n"]) == (1, 2)
    assert result["halves"]["development"]["constructed"]["clean_n"] == 1


# --- an answer that contradicts itself ----------------------------------------------------------
# Seen on a made-up probe while the judge was being shaped: the model wrote "the quote says
# outer layer has 8 mm" under `not_in_quote` and then answered no five times. Taken at its
# word that is `supported`, for a statement the model itself had just faulted.


def test_a_named_gap_with_five_noes_is_asked_about_once_more():
    first = yes(gap="the quote says the outer layer, the statement says the inner layer")
    client = ScriptedClient([first, yes("wrong_entity", gap="8 mm belongs to the outer layer")])
    got = judge_item_v2(item(), GUIDE, client)
    assert (got.label.value, got.reason.value) == ("unsupported", "wrong_entity")
    assert len(client.asked) == 2
    # The second question shows the model its own words, so it knows what to settle.
    assert (
        "the quote says the outer layer, the statement says the inner layer" in client.asked[1][1]
    )
    assert client.asked[1][0] == client.asked[0][0]  # the same system text: the cache still fits


def test_the_second_answer_may_also_withdraw_the_gap():
    client = ScriptedClient([yes(gap="the furnace is not named"), yes(gap="nothing")])
    got = judge_item_v2(item(), GUIDE, client)
    assert got.label is SupportLabel.supported and got.reason is None


def test_a_gap_named_twice_with_five_noes_is_never_supported():
    client = ScriptedClient([yes(gap="the duration"), yes(gap="the duration is missing")])
    got = judge_item_v2(item(), GUIDE, client)
    assert (got.label.value, got.reason.value) == ("partial", "other")
    assert "the duration is missing" in got.note and "twice" in got.note
    record = to_record_v2(got, labeler_id="judge-x", guide_version="1.0")
    assert reason_mismatch(record.label, record.reason) is None


@pytest.mark.parametrize("text", ["nothing", "Nothing.", " nothing ", "None", "nothing missing"])
def test_the_ways_of_writing_nothing_are_not_a_gap(text):
    client = ScriptedClient([yes(gap=text)])
    assert judge_item_v2(item(), GUIDE, client).label is SupportLabel.supported
    assert len(client.asked) == 1


# --- version 2 in a run and in the report -------------------------------------------------------
# Imports sit here, beside the tests that use them: everything above needs no dataset at all.

from evalbench_dummy import (  # noqa: E402
    DummyAdapter,
    add_expert_labels,
    build_tiny_dataset,
    support_label,
    tiny_label_facts,
)

from evalbench.cli import judge_v2_line  # noqa: E402
from evalbench.io import append_jsonl, file_entry, load_manifest, save_manifest  # noqa: E402
from evalbench.judge_split import SPLIT_FILE, SPLIT_SCHEMA  # noqa: E402
from evalbench.report import render  # noqa: E402
from evalbench.runner import JUDGE_SUPPORT_FILE, JUDGE_V2_SUPPORT_FILE, run, validate  # noqa: E402

# The tiny dataset's expert labels: s1 supported, s2 partial (documents D1, D2: development
# here), s3 supported, s4 and s5 invalid_citation (documents D3, D4: held out here).
EXPERT = {
    "s1": "supported",
    "s2": "partial",
    "s3": "supported",
    "s4": "invalid_citation",
    "s5": "invalid_citation",
}
RIGHT_ON_HELD_OUT_ONLY = {**EXPERT, "s1": "partial", "s2": "supported"}
RIGHT_ON_DEVELOPMENT_ONLY = {**EXPERT, "s3": "partial", "s4": "supported", "s5": "supported"}


def _pin(folder, rel: str) -> None:
    manifest = load_manifest(folder)
    files = {**manifest.files, rel: file_entry(folder / rel)}
    save_manifest(folder, manifest.model_copy(update={"files": files}))


def _tiny_with_v2(tmp_path, judge_labels: dict[str, str], *, split: bool = True, kind="ai"):
    """The tiny dataset with expert labels, a split and a pinned version 2 judge file."""
    folder = build_tiny_dataset(tmp_path / "ds")
    add_expert_labels(folder)
    for item_id, label in judge_labels.items():
        append_jsonl(
            folder / JUDGE_V2_SUPPORT_FILE,
            support_label(f"judge-p2-{item_id}", item_id, label, kind=kind),
        )
    _pin(folder, JUDGE_V2_SUPPORT_FILE)
    if split:
        (folder / SPLIT_FILE).parent.mkdir(parents=True, exist_ok=True)
        (folder / SPLIT_FILE).write_text(
            json.dumps(
                {
                    "schema": SPLIT_SCHEMA,
                    "dev_doc_ids": ["D1", "D2"],
                    "held_out_doc_ids": ["D3", "D4"],
                }
            ),
            encoding="utf-8",
        )
        _pin(folder, SPLIT_FILE)
    # No AI-led label in these tests, so "held out, not AI-led" is the same three items.
    return folder, tiny_label_facts(folder, ai_led_items=[])


def test_without_a_version_2_file_the_run_says_version_2_was_not_measured(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    add_expert_labels(folder)
    result = run(folder, DummyAdapter(), label_facts=tiny_label_facts(folder))
    block = result["citation_verification"]["llm_judge_v2"]
    assert block["status"] == "no judge labels" and block["verdict"] is None
    page = render(result)
    assert "JUDGE VERSION 2: FAILED" not in page and "JUDGE VERSION 2: PASSED" not in page
    assert "judge v2  not measured" in judge_v2_line(block)


def test_without_the_split_file_version_2_cannot_be_calibrated(tmp_path):
    folder, facts = _tiny_with_v2(tmp_path, EXPERT, split=False)
    block = run(folder, DummyAdapter(), label_facts=facts)["citation_verification"]["llm_judge_v2"]
    assert block["status"] == "not calibrated" and block["verdict"] is None
    assert SPLIT_FILE in block["reason"]


def test_a_judge_that_is_only_right_on_the_half_it_was_shaped_on_fails(tmp_path):
    folder, facts = _tiny_with_v2(tmp_path, RIGHT_ON_DEVELOPMENT_ONLY)
    assert validate(folder).ok
    result = run(folder, DummyAdapter(), label_facts=facts)
    block = result["citation_verification"]["llm_judge_v2"]
    assert block["verdict"] == "FAIL"
    assert block["halves"]["development"]["groups"]["all"]["kappa"] == pytest.approx(1.0)
    assert block["halves"]["held_out"]["groups"]["all"]["n"] == 3
    page = render(result)
    assert "JUDGE VERSION 2: FAILED" in page and "tuned on, not evidence" in page
    assert "Its labels score nothing" in page
    assert "judge v2  FAIL" in judge_v2_line(block)

    # "Scores nothing": the expert and provisional scores are the same with or without it.
    plain = build_tiny_dataset(tmp_path / "plain" / "ds")
    add_expert_labels(plain)
    without = run(plain, DummyAdapter(), label_facts=tiny_label_facts(plain, ai_led_items=[]))
    for part in ("expert", "provisional_ai"):
        for key in ("n", "accuracy", "confusion_matrix"):
            got = result["citation_verification"][part][key]
            assert got == without["citation_verification"][part][key]


def test_a_judge_that_is_right_on_the_held_out_half_passes_with_its_limits_beside_it(tmp_path):
    folder, facts = _tiny_with_v2(tmp_path, RIGHT_ON_HELD_OUT_ONLY)
    result = run(folder, DummyAdapter(), label_facts=facts)
    block = result["citation_verification"]["llm_judge_v2"]
    assert block["verdict"] == "PASS" and block["provisional"] is True
    assert block["c2_gap_to_retest"] == "not measurable"
    page = render(result)
    assert "JUDGE VERSION 2: PASSED" in page
    # A pass is never shown bare: the size of the half and what a pass does not mean.
    for words_beside in ("point estimate", "provisional AI labeller", "3 held-out items"):
        assert words_beside in page, words_beside
    assert "judge v2  PASS" in judge_v2_line(block)


def test_version_1_is_still_shown_as_it_was_measured_when_version_2_exists(tmp_path):
    folder, facts = _tiny_with_v2(tmp_path, RIGHT_ON_HELD_OUT_ONLY)
    for item_id in EXPERT:  # a version 1 judge that calls everything supported: it fails
        append_jsonl(
            folder / JUDGE_SUPPORT_FILE,
            support_label(f"judge-p1-{item_id}", item_id, "supported", kind="ai"),
        )
    _pin(folder, JUDGE_SUPPORT_FILE)
    assert validate(folder).ok
    result = run(folder, DummyAdapter(), label_facts=facts)
    assert result["citation_verification"]["llm_judge"]["verdict"] == "FAIL"
    assert result["citation_verification"]["llm_judge_v2"]["verdict"] == "PASS"
    page = render(result)
    assert "JUDGE: FAILED" in page and "JUDGE VERSION 2: PASSED" in page


def test_a_version_2_file_must_hold_ai_records_only(tmp_path):
    folder, _ = _tiny_with_v2(tmp_path, {"s6": "supported"}, kind="expert")
    problems = validate(folder).problems
    assert any(JUDGE_V2_SUPPORT_FILE in p and "not 'ai' labels" in p for p in problems)


# --- the run script: the development filter and the frozen model ------------------------------

import importlib.util  # noqa: E402

from evalbench.io import read_jsonl  # noqa: E402
from evalbench.judge_v2 import FROZEN_MODEL  # noqa: E402
from evalbench.schema import SupportLabelRecord  # noqa: E402


def _run_script():
    path = ROOT / "benchmarks" / "evalbench" / "run_support_judge.py"
    spec = importlib.util.spec_from_file_location("run_support_judge", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AlwaysNo(ScriptedClient):
    """Answers no to all five questions, for ever, and remembers which model it was built as."""

    built_with: list = []

    def __init__(self, model: str | None = None) -> None:
        super().__init__([])
        AlwaysNo.built_with.append(model)
        self.model = model or "the-clients-own-default"

    def complete(self, system, user, answer_model, max_tokens):
        self.asked.append((system, user))
        return answer_model.model_validate(yes())


def test_the_development_run_never_sends_a_held_out_item_to_the_model(tmp_path, monkeypatch):
    folder = build_tiny_dataset(tmp_path / "ds")
    (folder / SPLIT_FILE).parent.mkdir(parents=True, exist_ok=True)
    (folder / SPLIT_FILE).write_text(
        json.dumps(
            {
                "schema": SPLIT_SCHEMA,
                "dev_doc_ids": ["D1", "D2"],
                "held_out_doc_ids": ["D3", "D4"],
                "development": {"item_ids": ["s1", "s2"]},
                "held_out": {"item_ids": ["s3", "s4", "s5"]},
            }
        ),
        encoding="utf-8",
    )
    # The tiny dataset has no guide of its own; the run script reads one from the folder.
    (folder / "GUIDE.md").write_text(GUIDE, encoding="utf-8")
    script = _run_script()
    clients: list[AlwaysNo] = []

    def make(model=None):
        clients.append(AlwaysNo(model))
        return clients[-1]

    monkeypatch.setattr(script, "OpenAICompatibleClient", make)
    monkeypatch.delenv("EVALBENCH_LLM_MODEL", raising=False)
    work = tmp_path / "work.jsonl"
    args = ["judge", "--prompt-version", "2", "--half", "development"]
    args += ["--dataset", str(folder), "--work", str(work), "--failures", str(tmp_path / "f")]
    assert script.main(args) == 0
    judged = sorted(r.item_id for r in read_jsonl(work, SupportLabelRecord))
    assert judged == ["s1", "s2"]
    # Nothing of a held-out item reached the model: not its statement, not its quote.
    sent = " ".join(user for _, user in clients[0].asked)
    assert "Calcined at 600" not in sent and "Plated at 35" not in sent
    # With no model named in the environment, version 2 runs on its frozen model.
    assert clients[0].model == FROZEN_MODEL


def test_only_a_run_over_all_items_can_be_published(tmp_path):
    script = _run_script()
    with pytest.raises(SystemExit):
        script.main(["publish", "--prompt-version", "2", "--half", "development"])


# --- the real dataset: the document must say what the run measures ---------------------------

from evalbench.label_facts import DEFAULT_FACTS_FILE  # noqa: E402
from evalbench.runner import judge_v2_calibration, load_dataset  # noqa: E402


@pytest.fixture(scope="module")
def real_v2():
    # No adapter and no model: the published label file is read and compared with the
    # expert labels, nothing else.
    return judge_v2_calibration(load_dataset(REAL), ROOT / DEFAULT_FACTS_FILE)


def test_the_real_version_2_file_covers_every_item_and_both_halves(real_v2):
    assert real_v2["items_judged"] == real_v2["items_total"] == 200
    assert real_v2["prompt_version"] == 2
    assert real_v2["labeler_ids"] == [judge_labeler_id_v2(FROZEN_MODEL)]
    held, dev = real_v2["halves"]["held_out"], real_v2["halves"]["development"]
    assert (held["groups"]["all"]["n"], held["groups"]["not_ai_led"]["n"]) == (37, 26)
    assert (dev["groups"]["all"]["n"], dev["groups"]["not_ai_led"]["n"]) == (35, 30)
    assert held["constructed"]["clean_n"] + dev["constructed"]["clean_n"] == 20
    assert held["constructed"]["planted_n"] + dev["constructed"]["planted_n"] == 20


def test_the_judge_document_says_what_version_2_measured(real_v2):
    # JUDGE.md is written by hand. If the labels, the judge file, the split or the rule
    # change, the figures in it go stale; this test then fails and names the figure.
    doc = (ROOT / "docs" / "evalbench" / "JUDGE.md").read_text(encoding="utf-8")
    assert f"**Version 2 verdict: {real_v2['verdict']}**" in doc
    for side, half in real_v2["halves"].items():
        for name in ("all", "not_ai_led"):
            group = half["groups"][name]
            assert f"{group['kappa']:.3f}" in doc, f"kappa of {side} {name} is not in JUDGE.md"
            same = round(group["raw_agreement"] * group["n"])
            assert f"{same} of {group['n']}" in doc, f"agreement of {side} {name}"
        c = half["constructed"]
        assert f"{c['clean_passed']} of {c['clean_n']}" in doc
        assert f"{c['planted_rejected']} of {c['planted_n']}" in doc
    assert "—" not in doc  # no em dashes in the docs
