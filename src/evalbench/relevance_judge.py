"""An LLM judge that grades a document against a question: 0, 1 or 2 (GUIDE.md section 2).

THIS JUDGE CANNOT BE CALIBRATED. No expert relevance label exists for this dataset and the
owner has closed labelling, so there is nothing to measure the judge against. Its grades are
stored as `labeler_kind: ai` records and stay provisional for good: never a headline, never
shown in the expert section, never mixed into an expert score. `NO_CALIBRATION` is the
sentence the result and the report carry.

What the judge sees: section 2 of the labelling guide, the question text and the document.
That is all. `judge_document` takes a `CorpusDocument` and question texts; it is never handed
a `PoolEntry`, so it cannot know which retriever proposed the document or at what rank. It is
not shown the question's required facts either: those were written from a few chosen
documents, and showing them would turn "does this document answer the question?" into "is
this one of the documents the question was written from?".

THE RULES BELOW WERE FIXED BEFORE THE JUDGE SAW ANY POOLED PAIR (2026-11-26):

  R1. The whole document is read, in parts of whole passages (`WINDOW_CHARS` characters at
      most). WHY not only the best-matching passages: picking passages is itself a kind of
      retrieval, and it would favour the retriever that picks the same way.
  R2. The model grades each part. The document's grade is the HIGHEST part grade: one part
      that discloses an answer is enough for a 2, as the guide says.
  R3. A part graded 2 must come with a quote, and CODE checks that the quote is in the
      document (spacing and quote marks evened out). This is the guide's own test: "could a
      required fact of this question be quoted from this document?". A 2 whose quote is
      missing or is not in the document is recorded as 1 for that part, and the note says so.
  R4. A part the model cannot answer twice is cut in two and each half is judged. A half
      that still gets no answer leaves the pair unjudged; it is never guessed.

CHANGED DURING THE FIRST RUN (2026-11-26), and only this: the second try of R4 now gets three
times the room for its answer. One document had failed because the model's answer was cut
off at the token limit, and the identical second request was cut off the same way. No rule
about what a grade means was touched. Pairs judged before the change were not judged again.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from evalbench.judge import quote_in_passage
from evalbench.llm import ChatClient, LLMError
from evalbench.schema import (
    CorpusDocument,
    LabelerKind,
    LabelPass,
    RelevanceLabelRecord,
)

RELEVANCE_PROMPT_VERSION = 1
# About 8,000 tokens of patent text. The model's window is 16,384 tokens; the guide section,
# the question and the answer need under 1,000, and dense chemical names can take more tokens
# per character than plain prose, so the part is kept well under the limit.
WINDOW_CHARS = 30_000
NO_CALIBRATION = (
    "Not calibrated, and it cannot be: no expert relevance label exists for this dataset and "
    "none will be collected. Nobody has checked these grades. Treat every figure built on "
    "them as a provisional AI figure."
)


class RelevanceAnswer(BaseModel):
    """What the model must return for one part of a document. `because` comes first so the
    model says what it found before it commits to a grade.

    No `maxLength` and no `pattern`: with local Qwen either one switches the schema off.
    """

    model_config = ConfigDict(extra="forbid")

    because: str
    quote: str
    grade: Literal[0, 1, 2]


@dataclass(frozen=True)
class PartGrade:
    """One part of a document, graded. `model_grade` is what the model said; `grade` is what
    stands after rule R3."""

    part: int
    grade: int
    model_grade: int
    because: str
    quote: str


@dataclass(frozen=True)
class RelevanceJudgment:
    question_id: str
    doc_id: str
    grade: int
    note: str
    parts: tuple[PartGrade, ...]

    @property
    def lowered(self) -> int:
        """How many parts lost a grade 2 because their quote was not in the document (R3)."""
        return sum(1 for p in self.parts if p.model_grade == 2 and p.grade < 2)


# ---------------------------------------------------------------------------------------
# What the model is shown
# ---------------------------------------------------------------------------------------


def guide_section(guide_text: str) -> str:
    """Section 2 of the guide, word for word. The judge gets the rule the expert would get."""
    match = re.search(r"^## 2\..*?(?=^## \d+\.|\Z)", guide_text, flags=re.M | re.S)
    if match is None:
        raise ValueError("the guide has no section '## 2.' on relevance")
    return match.group(0).strip()


def windows(document: CorpusDocument, max_chars: int = WINDOW_CHARS) -> list[str]:
    """The document's text cut into parts of whole passages, in reading order (rule R1).

    Each passage is shown with its paragraph mark, for example `[0074]`, so the model can
    tell a background paragraph from an example. A single passage longer than a part (a long
    table) is cut into pieces.
    """
    lines: list[str] = []
    for passage in document.passages:
        mark = passage.passage_id.split(":", 1)[-1]
        text = passage.text
        for start in range(0, max(len(text), 1), max_chars):
            lines.append(f"{mark} {text[start : start + max_chars]}")
    parts: list[str] = []
    current: list[str] = []
    size = 0
    for line in lines:
        if current and size + len(line) > max_chars:
            parts.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        parts.append("\n".join(current))
    return parts


SYSTEM_INTRO = (
    "You are a careful labeller. You apply the rule below to ONE part of ONE document and "
    "answer in JSON. The owner ruling in the rule is binding.\n\n"
    "A long document is shown to you in parts. Grade the part you are given: 2 if this part "
    "itself discloses at least one specific answer to the question, 1 if it is on the topic "
    "of the question but gives none of what was asked, 0 if it is not on the topic. "
    "'Earlier work' means the document's account of what was known or done before it (its "
    "background), not what the document itself adds.\n\n"
    "Write `because` first: one short sentence (at most 30 words). Then `quote`: for grade 2, "
    "ONE unbroken run of at most 25 words copied exactly from the part that gives the answer, "
    "with no '...' and nothing left out or changed; for grade 0 or 1, an empty string. Then "
    "`grade`.\n\n"
    "===== RULE (labelling guide, section 2) =====\n"
)


def build_messages(
    question_text: str, document: CorpusDocument, part_text: str, part: int, of: int, guide: str
) -> tuple[str, str]:
    """(system text, user text). The document part comes BEFORE the question on purpose: the
    server keeps what it has already read, so a second question about the same part costs
    only the question."""
    system = SYSTEM_INTRO + guide_section(guide) + "\n===== END OF RULE ====="
    user = (
        f"DOCUMENT: {document.title}\nPART {part} OF {of}:\n{part_text}\n\n"
        f"QUESTION:\n{question_text}\n\n"
        "Grade this part of the document for this question."
    )
    return system, user


# ---------------------------------------------------------------------------------------
# Judging
# ---------------------------------------------------------------------------------------


def _ask(
    question_text: str,
    document: CorpusDocument,
    part_text: str,
    part: int,
    of: int,
    guide: str,
    client: ChatClient,
    max_tokens: int,
) -> list[RelevanceAnswer]:
    """One part, asked once and once more; then cut in two (rule R4). Raises `LLMError`
    when a half still gets no answer."""
    system, user = build_messages(question_text, document, part_text, part, of, guide)
    # WHY the second try gets three times the room: the usual failure is an answer cut off at
    # the token limit, so the JSON never closes. At temperature 0 the same request returns
    # the same cut-off answer, so asking the same way twice cannot help.
    for room in (max_tokens, max_tokens * 3):
        try:
            return [client.complete(system, user, RelevanceAnswer, room)]
        except LLMError:
            continue
    middle = len(part_text) // 2
    answers = []
    for half in (part_text[:middle], part_text[middle:]):
        system, user = build_messages(question_text, document, half, part, of, guide)
        answers.append(client.complete(system, user, RelevanceAnswer, max_tokens * 3))
    return answers


def _stand(part: int, answer: RelevanceAnswer, part_text: str) -> PartGrade:
    """Rule R3: a 2 stands only when its quote is in the part it was given."""
    grade = answer.grade
    quote = answer.quote.strip()
    if grade == 2 and not (quote and quote_in_passage(quote, part_text)):
        grade = 1
    return PartGrade(part, grade, answer.grade, answer.because.strip(), quote)


def judge_document(
    document: CorpusDocument,
    questions: Sequence[tuple[str, str]],
    guide: str,
    client: ChatClient,
    *,
    max_tokens: int = 250,
) -> list[RelevanceJudgment]:
    """Grade one document against each `(question id, question text)`.

    Part by part, and within a part question by question, so the server reads each part once.
    Raises `LLMError` when a part gets no answer (R4): the caller leaves those pairs unjudged.
    """
    parts = windows(document)
    graded: dict[str, list[PartGrade]] = {qid: [] for qid, _ in questions}
    for number, part_text in enumerate(parts, start=1):
        for qid, text in questions:
            answers = _ask(text, document, part_text, number, len(parts), guide, client, max_tokens)
            graded[qid].extend(_stand(number, a, part_text) for a in answers)
    return [_judgment(qid, document.doc_id, len(parts), graded[qid]) for qid, _ in questions]


def _judgment(qid: str, doc_id: str, n_parts: int, parts: list[PartGrade]) -> RelevanceJudgment:
    """Rule R2: the highest part grade is the document's grade. The note names the first
    part that reached it, so a reader can check the grade against the text."""
    grade = max((p.grade for p in parts), default=0)
    best = next((p for p in parts if p.grade == grade), None)
    note = f"read in {n_parts} part(s); part grades {[p.grade for p in parts]}"
    if best is not None:
        note += f"; part {best.part}: {best.because}"
        if grade == 2:
            note += f' | quote: "{best.quote}"'
    lowered = [p.part for p in parts if p.model_grade == 2 and p.grade < 2]
    if lowered:
        note += f" [a model grade 2 was recorded as 1 in part(s) {lowered}: quote not found]"
    return RelevanceJudgment(qid, doc_id, grade, note, tuple(parts))


def judge_labeler_id(model: str) -> str:
    """An id with no spaces that names the model and the prompt version."""
    name = re.sub(r"[^A-Za-z0-9.]+", "-", model).strip("-")
    return f"relevance-judge-{name}-prompt{RELEVANCE_PROMPT_VERSION}"


def to_record(
    judgment: RelevanceJudgment,
    *,
    labeler_id: str,
    guide_version: str,
    now: datetime | None = None,
) -> RelevanceLabelRecord:
    """A judgment as a label record. `labeler_kind` is always `ai`: provisional, never expert."""
    return RelevanceLabelRecord(
        record_id=f"reljudge-p{RELEVANCE_PROMPT_VERSION}-{judgment.question_id}-{judgment.doc_id}",
        labeler_id=labeler_id,
        labeler_kind=LabelerKind.ai,
        label_pass=LabelPass.first,
        guide_version=guide_version,
        created_at=now or datetime.now(UTC),
        note=judgment.note,
        question_id=judgment.question_id,
        doc_id=judgment.doc_id,
        grade=judgment.grade,
    )


def run_relevance_judge(
    pairs: Sequence[tuple[str, str]],
    question_texts: dict[str, str],
    documents: dict[str, CorpusDocument],
    guide: str,
    client: ChatClient,
    *,
    guide_version: str,
    done: Sequence[tuple[str, str]] = (),
    on_record: Callable[[RelevanceLabelRecord], None],
    on_failure: Callable[[str, str], None] = lambda doc_id, why: None,
    workers: int = 1,
) -> int:
    """Judge every `(question id, document id)` pair not in `done`.

    `pairs` is all this function is told about a pool: which documents wait for which
    question. Who proposed them is not passed in. The work is grouped by document and done in
    document-id order, which has nothing to do with any retriever's ranking. Each record is
    handed to `on_record` as soon as it exists, so a stopped run can be started again.
    """
    from concurrent.futures import ThreadPoolExecutor

    finished = set(done)
    by_doc: dict[str, list[str]] = {}
    for qid, doc_id in pairs:
        if (qid, doc_id) not in finished:
            by_doc.setdefault(doc_id, []).append(qid)
    labeler_id = judge_labeler_id(client.model)

    def one(doc_id: str) -> list[RelevanceLabelRecord]:
        questions = [(qid, question_texts[qid]) for qid in sorted(by_doc[doc_id])]
        try:
            judgments = judge_document(documents[doc_id], questions, guide, client)
        except LLMError as e:
            on_failure(doc_id, str(e))
            return []
        return [to_record(j, labeler_id=labeler_id, guide_version=guide_version) for j in judgments]

    judged = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for records in pool.map(one, sorted(by_doc)):
            for record in records:
                on_record(record)
                judged += 1
    return judged
