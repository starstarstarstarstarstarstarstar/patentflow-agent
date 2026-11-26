"""The relevance judge: what it is shown, how a document's grade is formed, what it stores.

No test here needs a model. `ScriptedClient` answers from a function and remembers every
prompt, so a test can read exactly what the judge was shown.
"""

from __future__ import annotations

import pytest

from evalbench.llm import LLMError, answer_schema, schema_keys
from evalbench.relevance_judge import (
    NO_CALIBRATION,
    RelevanceAnswer,
    build_messages,
    guide_section,
    judge_document,
    run_relevance_judge,
    to_record,
    windows,
)
from evalbench.schema import CorpusDocument, CorpusPassage, LabelerKind

GUIDE = (
    "# Guide\n\n## 1. Support items\n\nSUPPORT RULES, not for this judge.\n\n"
    "## 2. Relevance of a document to a question\n\nGrade 2, 1 or 0. RELEVANCE RULES.\n\n"
    "## 3. When you are unsure\n\nUNSURE RULES.\n"
)
QUESTION = "Which amine is used for the polyamide layer?"


def document(doc_id: str = "doc-1", texts: tuple[str, ...] = ()) -> CorpusDocument:
    texts = texts or ("A membrane is described.", "The amine is m-phenylenediamine.")
    return CorpusDocument(
        doc_id=doc_id,
        title=f"Title of {doc_id}",
        passages=[
            CorpusPassage(passage_id=f"{doc_id}:[{n:04d}]", text=text)
            for n, text in enumerate(texts, start=1)
        ],
        meta={},
    )


class ScriptedClient:
    """Calls `answer(system, user)` for each request and keeps the prompts."""

    model = "scripted/fake 1"

    def __init__(self, answer) -> None:
        self.answer = answer
        self.asked: list[tuple[str, str]] = []
        self.room: list[int] = []  # the max_tokens of each request

    def complete(self, system, user, answer_model, max_tokens):
        self.asked.append((system, user))
        self.room.append(max_tokens)
        result = self.answer(system, user)
        if isinstance(result, Exception):
            raise result
        return result


def says(grade: int, quote: str = "", because: str = "why") -> RelevanceAnswer:
    return RelevanceAnswer(because=because, quote=quote, grade=grade)


def test_the_schema_holds_nothing_that_switches_structured_output_off():
    keys = schema_keys(answer_schema(RelevanceAnswer))
    assert "maxLength" not in keys and "pattern" not in keys


def test_the_judge_is_given_section_2_of_the_guide_and_nothing_else_of_it():
    assert "RELEVANCE RULES" in guide_section(GUIDE)
    assert "SUPPORT RULES" not in guide_section(GUIDE)
    assert "UNSURE RULES" not in guide_section(GUIDE)
    with pytest.raises(ValueError):
        guide_section("# A guide with no relevance section")


def test_the_prompt_puts_the_document_before_the_question():
    system, user = build_messages(QUESTION, document(), "PART TEXT", 1, 1, GUIDE)
    assert "RELEVANCE RULES" in system
    assert user.index("PART TEXT") < user.index(QUESTION)


def test_windows_keep_every_passage_once_and_in_order():
    doc = document(texts=tuple(f"passage {n} " + "x" * 50 for n in range(10)))
    parts = windows(doc, max_chars=200)
    assert len(parts) > 1
    joined = "\n".join(parts)
    assert [joined.count(f"passage {n} ") for n in range(10)] == [1] * 10
    assert joined.index("passage 0 ") < joined.index("passage 9 ")
    assert all(len(p) <= 200 for p in parts)


def test_a_passage_longer_than_a_part_is_cut_and_nothing_is_lost():
    doc = document(texts=("a" * 450,))
    parts = windows(doc, max_chars=200)
    assert sum(p.count("a") for p in parts) == 450


def test_the_document_grade_is_the_highest_part_grade(monkeypatch):
    # One passage per part, so the two parts can be told apart.
    monkeypatch.setattr("evalbench.relevance_judge.windows", _two_parts)
    doc = document(texts=("Background of membranes.", "The amine is m-phenylenediamine."))

    def answer(system, user):
        if "PART 2 OF 2" in user:
            return says(2, quote="The amine is m-phenylenediamine.")
        return says(1)

    [judgment] = judge_document(doc, [("q1", QUESTION)], GUIDE, ScriptedClient(answer))
    assert judgment.grade == 2
    assert [p.grade for p in judgment.parts] == [1, 2]
    assert "m-phenylenediamine" in judgment.note


def _two_parts(doc: CorpusDocument) -> list[str]:
    return [f"[{n}] {p.text}" for n, p in enumerate(doc.passages, start=1)]


def test_a_grade_2_without_a_quote_from_the_document_is_recorded_as_1():
    client = ScriptedClient(lambda s, u: says(2, quote="The amine is aniline."))
    [judgment] = judge_document(document(), [("q1", QUESTION)], GUIDE, client)
    assert judgment.grade == 1
    assert judgment.lowered == 1
    assert "quote not found" in judgment.note

    client = ScriptedClient(lambda s, u: says(2, quote=""))
    assert judge_document(document(), [("q1", QUESTION)], GUIDE, client)[0].grade == 1

    # Spacing does not count, as in the guide.
    client = ScriptedClient(lambda s, u: says(2, quote="The  amine is\nm-phenylenediamine."))
    assert judge_document(document(), [("q1", QUESTION)], GUIDE, client)[0].grade == 2


def test_a_part_with_no_answer_is_cut_in_two_and_then_left_unjudged_not_guessed():
    calls = {"n": 0}

    def answer(system, user):
        calls["n"] += 1
        # The whole part fails twice; each half then answers.
        return LLMError("cut off") if calls["n"] <= 2 else says(1)

    [judgment] = judge_document(document(), [("q1", QUESTION)], GUIDE, ScriptedClient(answer))
    assert calls["n"] == 4 and judgment.grade == 1 and len(judgment.parts) == 2

    with pytest.raises(LLMError):
        judge_document(
            document(), [("q1", QUESTION)], GUIDE, ScriptedClient(lambda s, u: LLMError("down"))
        )


def test_records_are_ai_records_and_name_the_pair():
    client = ScriptedClient(lambda s, u: says(0))
    [judgment] = judge_document(document(), [("q1", QUESTION)], GUIDE, client)
    record = to_record(judgment, labeler_id="relevance-judge-x", guide_version="1.0")
    assert record.labeler_kind is LabelerKind.ai
    assert (record.question_id, record.doc_id, record.grade) == ("q1", "doc-1", 0)
    assert record.record_id == "reljudge-p1-q1-doc-1"


def test_the_run_is_blind_to_the_retrievers_and_skips_what_is_done():
    """The run is told pairs only. Nothing a retriever produced can reach a prompt, because
    no argument carries it; this test pins that by reading every prompt."""
    docs = {d: document(d) for d in ("doc-b", "doc-a")}
    client = ScriptedClient(lambda s, u: says(1))
    kept = []
    failures = []
    judged = run_relevance_judge(
        [("q1", "doc-b"), ("q1", "doc-a"), ("q2", "doc-a")],
        {"q1": QUESTION, "q2": "Which solvent is used?"},
        docs,
        GUIDE,
        client,
        guide_version="1.0",
        done=[("q2", "doc-a")],
        on_record=kept.append,
        on_failure=lambda doc_id, why: failures.append(doc_id),
    )
    assert judged == 2 and not failures
    # Document-id order, whatever order the pairs came in.
    assert [(r.question_id, r.doc_id) for r in kept] == [("q1", "doc-a"), ("q1", "doc-b")]
    everything = " ".join(system + user for system, user in client.asked).lower()
    for word in ("retriever", "rank", "nominat", "keyword", "vector", "bm25", "score"):
        assert word not in everything, word
    assert "Which solvent" not in everything  # the pair already done was not asked again


def test_a_document_that_cannot_be_judged_is_reported_and_the_others_go_on():
    def answer(system, user):
        return LLMError("down") if "Title of doc-a" in user else says(1)

    failures = []
    kept = []
    judged = run_relevance_judge(
        [("q1", "doc-a"), ("q1", "doc-b")],
        {"q1": QUESTION},
        {d: document(d) for d in ("doc-a", "doc-b")},
        GUIDE,
        ScriptedClient(answer),
        guide_version="1.0",
        on_record=kept.append,
        on_failure=lambda doc_id, why: failures.append(doc_id),
    )
    assert judged == 1 and failures == ["doc-a"] and kept[0].doc_id == "doc-b"


def test_the_no_calibration_sentence_says_it_plainly():
    assert "cannot be" in NO_CALIBRATION and "no expert relevance label" in NO_CALIBRATION


def test_an_answer_cut_off_is_asked_again_with_more_room_not_the_same_way_twice():
    """A real failure of the first run: the model wrote a long `because`, hit the token limit
    and the JSON never closed. With temperature 0 the same request gives the same cut-off
    answer, so the second try must differ: it gets three times the room."""
    client = ScriptedClient(lambda s, u: LLMError("cut off") if len(client.room) == 1 else says(1))
    [judgment] = judge_document(document(), [("q1", QUESTION)], GUIDE, client)
    assert len(client.room) == 2 and client.room[1] == 3 * client.room[0]
    assert len(judgment.parts) == 1  # answered whole on the second try: no cutting in two
