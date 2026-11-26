"""The logic behind the labelling page, kept free of any web code so it can be tested alone.

The page (`ui/evalbench_label.py`) only draws what this module hands it and calls back into it
when a key is pressed. Four ideas shape everything here:

1. BLIND. The page is given a *view*: a small object holding only what the expert may see
   (statement, quote, passage). It never holds the item's origin, an AI label, the verifier's
   verdict, a sampling stratum or the retriever that proposed a document. The item id stays on
   this side, inside a `Task`, because the id itself gives the origin away (`con-...`, `sys-...`).
2. APPEND-ONLY. A judgment is one new line at the end of a label file. Nothing is rewritten.
   "Undo" is a new line that names the line it replaces.
3. NO HIDDEN STATE. Where to resume, what is due for a retest and what is in dispute are all
   worked out from the label file each time. Close the page at any moment: nothing is lost.
4. NO DICE. Every "random" choice is a sort by hash (`evalbench.sampling`), so it can be redone
   by hand and gives the same answer on every machine.

This module never opens `sampling/support_draw_strata.json` or `provisional/`: those hold the
verifier's verdicts and the AI labels, which the expert must not see. The same goes for the
file that says why an item is on a recheck list: only the list itself is read here.
"""

from __future__ import annotations

import hashlib
import html
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from evalbench.io import append_jsonl, load_manifest, read_jsonl
from evalbench.labels import (
    LabelFileError,
    LabelRecord,
    LabelStatus,
    Resolved,
    Target,
    resolve,
    target_of,
)
from evalbench.sampling import hash_key, hash_order
from evalbench.schema import (
    CorpusDocument,
    ErrorReason,
    LabelerKind,
    LabelPass,
    PoolEntry,
    QuestionItem,
    RelevanceLabelRecord,
    SupportItem,
    SupportLabel,
    SupportLabelRecord,
    reason_mismatch,
)

# --------------------------------------------------------------------------------------
# Fixed choices. Changing any of these changes which items come back for a retest or the
# order documents are shown in, so they are constants in one place, not settings.
# --------------------------------------------------------------------------------------

LABELER_ENV = "EVALBENCH_LABELER_ID"
ALLOW_DRAFT_ENV = "EVALBENCH_ALLOW_DRAFT_GUIDE"

RETEST_ONE_IN = 5  # one item in every five = 20%
RETEST_WAIT = timedelta(days=7)
RETEST_SEED = "labelling/retest/1"
RELEVANCE_ORDER_SEED = "labelling/relevance-order/1"

SUPPORT_LABELS_FILE = "labels/support.jsonl"
RELEVANCE_LABELS_FILE = "labels/relevance.jsonl"
SUPPORT_DRAW_FILE = "sampling/support_draw.json"
RECHECK_LIST_FILE = "sampling/recheck_1.json"  # written by benchmarks/evalbench/build_recheck.py
QUESTIONS_FILE = "questions.jsonl"  # exists only once the owner has frozen the questions
POOLS_DIR = "pools"
POOLS_INDEX = "pools/index.json"

# One key per answer. "C" and "R" cannot be used: Streamlit keeps them for itself.
SUPPORT_KEYS: dict[str, SupportLabel] = {
    "S": SupportLabel.supported,
    "P": SupportLabel.partial,
    "U": SupportLabel.unsupported,
    "I": SupportLabel.invalid_citation,
}
REASON_KEYS: dict[str, ErrorReason] = {
    "1": ErrorReason.wrong_number,
    "2": ErrorReason.wrong_entity,
    "3": ErrorReason.negation,
    "4": ErrorReason.background_art,
    "5": ErrorReason.over_generalised,
    "6": ErrorReason.quote_not_in_passage,
    "7": ErrorReason.other,
}
GRADE_KEYS: dict[str, int] = {"0": 0, "1": 1, "2": 2}


def reasons_for(label: SupportLabel) -> tuple[ErrorReason, ...]:
    """The reasons that belong to a label. The page offers only these; the rest are greyed out.

    reasons_for(invalid_citation) -> (quote_not_in_passage,)
    reasons_for(partial)          -> every reason except quote_not_in_passage
    reasons_for(supported)        -> ()   a supported label has no reason
    """
    if label is SupportLabel.supported:
        return ()
    return tuple(r for r in REASON_KEYS.values() if reason_mismatch(label, r) is None)


UNDO_KEY = "Z"
BACK_KEY = "B"

# A recheck is a second look at an item on the same day, saved as a correction of the first
# answer. The record has no field of its own for that (the schema is frozen), so the note
# carries a fixed mark at its start, and whatever the labeller typed follows it.
RECHECK_PREFIX = "recheck:"
RECHECK_REMINDER = (
    "Second look. Compare every number, unit, sign and formula in the statement with the quote."
)


class LabellingError(ValueError):
    """Something stops a judgment from being recorded. The message is written for the labeller."""


# --------------------------------------------------------------------------------------
# What the page is allowed to see
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SupportView:
    """Everything the page may show for one support item. There is no id and no origin here."""

    position: int  # 1-based place in the list being worked through
    total: int
    statement: str
    quote: str
    # The passage cut into (text, is_quote) pieces so the quote can be highlighted.
    # None = nothing exists at the cited address.
    passage_parts: tuple[tuple[str, bool], ...] | None
    quote_found: bool  # True when the quote occurs in the passage character for character


@dataclass(frozen=True)
class RelevanceView:
    """Everything the page may show for one pooled document. No retriever, no rank."""

    position: int
    total: int
    question: str
    doc_id: str  # the document's own public number; it says nothing about who proposed it
    title: str
    passages: tuple[tuple[str, str], ...]  # (paragraph or claim number, text)


@dataclass(frozen=True)
class Task:
    """One thing to judge: the target (kept on this side) and the view (handed to the page)."""

    target: Target
    view: SupportView | RelevanceView


def highlight(passage: str, quote: str) -> tuple[tuple[str, bool], ...]:
    """Cut `passage` into pieces, marking each exact occurrence of `quote`.

    highlight("a b a", "a") -> (("a", True), (" b ", False), ("a", True))
    A quote that does not occur leaves the passage as one unmarked piece.
    """
    if not quote or quote not in passage:
        return ((passage, False),)
    parts: list[tuple[str, bool]] = []
    start = 0
    while True:
        at = passage.find(quote, start)
        if at == -1:
            break
        if at > start:
            parts.append((passage[start:at], False))
        parts.append((quote, True))
        start = at + len(quote)
    if start < len(passage):
        parts.append((passage[start:], False))
    return tuple(parts)


def parts_to_html(parts: Sequence[tuple[str, bool]]) -> str:
    """The pieces as HTML, quote pieces inside <mark>.

    `html.escape` turns < > & into harmless text first. Patent text is full of "<" (as in
    "pH < 7"); without escaping, the browser would read it as the start of a tag and swallow
    the rest of the passage.
    """
    return "".join(
        f"<mark>{html.escape(text)}</mark>" if marked else html.escape(text)
        for text, marked in parts
    )


def support_view(item: SupportItem, position: int, total: int) -> SupportView:
    """Build the blind view of one item. This is the only door from an item to the page."""
    if item.passage_text is None:
        parts, found = None, False
    else:
        parts = highlight(item.passage_text, item.quote)
        found = item.quote in item.passage_text
    return SupportView(position, total, item.statement, item.quote, parts, found)


def relevance_view(
    question: QuestionItem, doc: CorpusDocument, position: int, total: int
) -> RelevanceView:
    # The label is the passage's own number ("[0023]", "claim3"): its id without the document.
    passages = tuple((p.passage_id.removeprefix(doc.doc_id + ":"), p.text) for p in doc.passages)
    return RelevanceView(position, total, question.question, doc.doc_id, doc.title, passages)


# --------------------------------------------------------------------------------------
# Who is labelling, and may a label be recorded at all
# --------------------------------------------------------------------------------------


def labeler_from_env(env: Mapping[str, str]) -> str:
    """The labeller id, from the environment. Refuses to guess one.

    The id is written into every record and the records are committed, so it should be a
    pseudonym such as "expert-1", never a real name.
    """
    value = env.get(LABELER_ENV, "").strip()
    if not value:
        raise LabellingError(
            f"No labeller id. Set {LABELER_ENV} to a short pseudonym without spaces "
            f"(for example {LABELER_ENV}=expert-1). It is stored in every record, so do not use a real name."
        )
    if any(ch.isspace() for ch in value):
        raise LabellingError(f"{LABELER_ENV} must not contain spaces (got {value!r}).")
    return value


@dataclass(frozen=True)
class Gate:
    allowed: bool
    message: str  # why recording is refused, or the warning to show when a draft is overridden


def recording_gate(guide_version: str, env: Mapping[str, str]) -> Gate:
    """May expert labels be recorded under this guide version?

    A label made under a draft guide was made under rules that may still change, so it cannot
    be compared with later labels. The refusal can be lifted on purpose (for a demo or a test
    on a temp copy) with EVALBENCH_ALLOW_DRAFT_GUIDE=1; nothing else lifts it.
    """
    if not guide_version.endswith("-draft"):
        return Gate(True, "")
    if env.get(ALLOW_DRAFT_ENV, "") == "1":
        return Gate(
            True,
            f"Guide version {guide_version} is a DRAFT and {ALLOW_DRAFT_ENV}=1 is set: every record "
            "made now is stamped with the draft version. Use this for demos on a temp copy only.",
        )
    return Gate(
        False,
        f"Refusing to record expert labels: the labelling guide is still a draft (version "
        f"{guide_version}). Labels made before the guide is final cannot be compared with later ones. "
        f"Finalise GUIDE.md and set guide_version in dataset.json; or, for a demo on a temp copy "
        f"only, start the page with {ALLOW_DRAFT_ENV}=1.",
    )


# --------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SupportDeck:
    items: dict[str, SupportItem]
    order: tuple[str, ...]  # item ids in the fixed labelling order
    batch_size: int  # size of batch 1 (the 40 older items plus the first block of the draw)

    def targets(self) -> list[Target]:
        return [("support", item_id) for item_id in self.order]


def load_support_deck(dataset: Path | str) -> SupportDeck:
    dataset = Path(dataset)
    items = {i.item_id: i for i in read_jsonl(dataset / "support_items.jsonl", SupportItem)}
    draw = json.loads((dataset / SUPPORT_DRAW_FILE).read_text(encoding="utf-8"))
    order = tuple(draw["order"])
    # The order file and the item file are written by the same script, but check anyway: an id
    # in one and not the other would mean an item is silently never shown.
    if len(order) != len(set(order)) or set(order) != set(items):
        raise LabellingError(
            f"{SUPPORT_DRAW_FILE} and support_items.jsonl do not name the same items"
        )
    return SupportDeck(items, order, int(draw["batch_1"]["size"]))


def load_records(path: Path | str, model: type) -> list:
    """Every record in a label file; an absent file simply means nothing is labelled yet."""
    path = Path(path)
    return read_jsonl(path, model) if path.is_file() else []


def question_hash(text: str) -> str:
    """The tag a pool carries so that an edited question can be told from the one it was built for."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RelevanceDeck:
    questions: dict[str, QuestionItem]
    docs: dict[str, CorpusDocument]
    order: tuple[tuple[str, str], ...]  # (question id, doc id)
    # Plain sentences: why there is nothing to grade, or which pools were left out.
    problems: tuple[str, ...]

    def targets(self) -> list[Target]:
        return [("relevance", q, d) for q, d in self.order]


def relevance_order(pools: Mapping[str, Sequence[str]], question_ids: Sequence[str]) -> list:
    """Questions in their frozen order; inside a question the documents are shuffled by hash.

    Shuffling hides the rank a retriever gave a document. Keeping one question together lets
    the expert hold a single question in mind while grading its documents.
    """
    out: list[tuple[str, str]] = []
    for qid in question_ids:
        for doc_id in hash_order(pools.get(qid, ()), RELEVANCE_ORDER_SEED, qid):
            out.append((qid, doc_id))
    return out


def load_relevance_deck(dataset: Path | str) -> RelevanceDeck:
    """Frozen questions that have a current pool. Anything missing is reported, not guessed.

    Expected files (written by the pool builder, not by this module):
      questions.jsonl          frozen QuestionItems
      pools/<question id>.jsonl   one PoolEntry per line
      pools/index.json         {"pools": {"<question id>": {"question_sha256": "..."}}}
    A pool whose recorded hash differs from the hash of the question text today is stale: the
    question was edited after the pool was built, so its documents are not graded.
    """
    dataset = Path(dataset)

    def empty(*problems: str) -> RelevanceDeck:
        return RelevanceDeck({}, {}, (), tuple(problems))

    if not (dataset / QUESTIONS_FILE).is_file():
        return empty(
            "There are no frozen questions yet (questions.jsonl does not exist). Draft questions "
            "are not graded: freeze them first, then build the pools."
        )
    questions = {q.item_id: q for q in read_jsonl(dataset / QUESTIONS_FILE, QuestionItem)}
    index_path = dataset / POOLS_INDEX
    if not index_path.is_file():
        return empty(
            f"The questions are frozen but no pool has been built ({POOLS_INDEX} does not exist)."
        )
    tagged = json.loads(index_path.read_text(encoding="utf-8")).get("pools", {})

    problems: list[str] = []
    pools: dict[str, list[str]] = {}
    for qid, question in questions.items():
        pool_file = dataset / POOLS_DIR / f"{qid}.jsonl"
        if qid not in tagged or not pool_file.is_file():
            problems.append(f"{qid}: no pool has been built for this question.")
            continue
        if tagged[qid].get("question_sha256") != question_hash(question.question):
            problems.append(
                f"{qid}: its pool is stale (the question text changed after the pool was built)."
            )
            continue
        entries = read_jsonl(pool_file, PoolEntry)
        if any(e.question_id != qid for e in entries):
            problems.append(f"{qid}: its pool file holds entries of another question.")
            continue
        pools[qid] = sorted({e.doc_id for e in entries})

    if not pools:
        return RelevanceDeck(questions, {}, (), (*problems, "No question has a usable pool."))

    wanted = {d for docs in pools.values() for d in docs}
    docs = {
        d.doc_id: d
        for d in read_jsonl(dataset / "corpus.jsonl.gz", CorpusDocument)
        if d.doc_id in wanted
    }
    missing = sorted(wanted - set(docs))
    if missing:
        raise LabellingError(f"pooled documents are not in the corpus: {', '.join(missing[:5])}")
    order = relevance_order(pools, list(questions))
    return RelevanceDeck(questions, docs, tuple(order), tuple(problems))


# --------------------------------------------------------------------------------------
# Where to resume, and progress
# --------------------------------------------------------------------------------------


def first_pass_done(records: Sequence[LabelRecord]) -> set[Target]:
    """Targets that already have a live first-pass expert label."""
    return {t for t, r in resolve(records).items() if r.first is not None}


def next_unlabelled(order: Sequence[Target], done: set[Target]) -> int | None:
    """Index (0-based) of the first target in `order` not yet labelled; None when all are."""
    for index, target in enumerate(order):
        if target not in done:
            return index
    return None


@dataclass(frozen=True)
class Progress:
    done: int
    total: int
    batch_done: int
    batch_size: int

    def text(self) -> str:
        return f"{self.done} of {self.total} labelled · batch 1: {self.batch_done} of {self.batch_size}"


def progress(order: Sequence[Target], done: set[Target], batch_size: int) -> Progress:
    """Counts for the progress line. Batch 1 is the first `batch_size` targets of the order."""
    batch_size = min(batch_size, len(order))
    return Progress(
        done=sum(1 for t in order if t in done),
        total=len(order),
        batch_done=sum(1 for t in order[:batch_size] if t in done),
        batch_size=batch_size,
    )


# --------------------------------------------------------------------------------------
# Building and saving records
# --------------------------------------------------------------------------------------


def new_record_id() -> str:
    # uuid4 is a random 128-bit number: two records will not get the same id in practice.
    return f"lab-{uuid.uuid4().hex[:16]}"


def make_record(
    target: Target,
    answer: SupportLabel | int,
    *,
    labeler_id: str,
    guide_version: str,
    label_pass: LabelPass,
    now: datetime,
    reason: ErrorReason | None = None,
    note: str = "",
    supersedes: str | None = None,
    record_id: str | None = None,
) -> LabelRecord:
    """One expert judgment as a record, or a LabellingError that says what is missing.

    The schema already refuses a non-supported label without a reason and the reason `other`
    without a note; this turns its technical error into one sentence. An adjudication is the
    final word on a disagreement, so it must always say why.
    """
    note = note.strip()
    if label_pass is LabelPass.adjudication and not note:
        raise LabellingError("An adjudication needs a note saying why this is the final call.")
    common = dict(
        record_id=record_id or new_record_id(),
        labeler_id=labeler_id,
        labeler_kind=LabelerKind.expert,
        label_pass=label_pass,
        guide_version=guide_version,
        created_at=now,
        note=note,
        supersedes=supersedes,
    )
    try:
        if target[0] == "support":
            # A reason that does not belong to the label is refused HERE, for every new
            # record. The schema does not refuse it, so that old lines stay readable
            # (see `schema.reason_mismatch`).
            mismatch = reason_mismatch(SupportLabel(answer), reason)
            if mismatch:
                raise LabellingError(f"Not saved: {mismatch}.")
            return SupportLabelRecord(item_id=target[1], label=answer, reason=reason, **common)
        return RelevanceLabelRecord(question_id=target[1], doc_id=target[2], grade=answer, **common)
    except ValidationError as e:
        # The schema's messages start with "Value error, "; keep only the sentence.
        raise LabellingError(e.errors()[0]["msg"].removeprefix("Value error, ")) from e


def labels_path(dataset: Path | str, task: str) -> Path:
    return Path(dataset) / (SUPPORT_LABELS_FILE if task == "support" else RELEVANCE_LABELS_FILE)


def save(dataset: Path | str, record: LabelRecord) -> Path:
    """Append one record to the label file of its task and return that file's path."""
    path = labels_path(dataset, record.task)
    append_jsonl(path, record)
    return path


def last_undoable(
    records: Sequence[LabelRecord], labeler_id: str, *, recheck_only: bool = False
) -> LabelRecord | None:
    """The record "undo last" would correct: the newest line by this labeller, if it is live.

    Undo does not delete. The page shows the item again, and the new answer is saved as a
    record whose `supersedes` names this one. If the newest line has itself been replaced
    already, there is nothing to undo.

    `recheck_only`: during a recheck, only a recheck answer can be undone. Without this, the
    first press of "undo" would bring up the newest first-pass line and print what it said,
    and a recheck must not show an earlier answer.
    """
    replaced = {r.supersedes for r in records if r.supersedes}
    mine = [r for r in records if r.labeler_id == labeler_id]
    if not mine or mine[-1].record_id in replaced:
        return None
    if recheck_only and not is_recheck(mine[-1]):
        return None
    return mine[-1]


# --------------------------------------------------------------------------------------
# Recheck: a second look on the same day, saved as a correction
# --------------------------------------------------------------------------------------


def recheck_note(typed: str) -> str:
    """The note of a recheck record: the mark, then what the labeller typed.

    recheck_note("") -> "recheck:"        recheck_note("sign") -> "recheck: sign"
    """
    return f"{RECHECK_PREFIX} {typed.strip()}".strip()


def is_recheck(record: LabelRecord) -> bool:
    return record.note.startswith(RECHECK_PREFIX)


def load_recheck_list(dataset: Path | str, deck: SupportDeck) -> tuple[Target, ...]:
    """The items to look at again, in the order the list file gives. No file = nothing to do.

    Only the `order` of the file is used. Why an item is on the list is kept in another file,
    which is not opened here: the page must not be able to tell.
    """
    path = Path(dataset) / RECHECK_LIST_FILE
    if not path.is_file():
        return ()
    order = json.loads(path.read_text(encoding="utf-8"))["order"]
    if len(order) != len(set(order)):
        raise LabellingError(f"{RECHECK_LIST_FILE} names an item twice")
    unknown = [i for i in order if i not in deck.items]
    if unknown:
        raise LabellingError(
            f"{RECHECK_LIST_FILE} names items that are not in support_items.jsonl: "
            + ", ".join(unknown[:5])
        )
    return tuple(("support", item_id) for item_id in order)


def own_first(
    records: Sequence[LabelRecord], target: Target, labeler_id: str
) -> LabelRecord | None:
    """This labeller's live first-pass record for the target: the one a recheck replaces."""
    resolved = resolve(records).get(target)
    first = resolved.first if resolved else None
    return first if first is not None and first.labeler_id == labeler_id else None


def rechecked(records: Sequence[LabelRecord], labeler_id: str) -> set[Target]:
    """Targets that have a recheck record by this labeller, replaced since or not."""
    return {target_of(r) for r in records if r.labeler_id == labeler_id and is_recheck(r)}


@dataclass(frozen=True)
class RecheckQueue:
    listed: tuple[Target, ...]  # the whole list, in page order
    pending: tuple[Target, ...]  # not yet looked at again
    done: int

    @property
    def total(self) -> int:
        return len(self.listed)

    def position(self, target: Target) -> int:
        """1-based place of the target in the list ("item 3 of 20")."""
        return self.listed.index(target) + 1


def recheck_queue(
    listed: Sequence[Target], records: Sequence[LabelRecord], labeler_id: str
) -> RecheckQueue:
    """Which listed items still wait for their second look. Worked out from the label file."""
    seen = rechecked(records, labeler_id)
    pending = tuple(t for t in listed if t not in seen)
    return RecheckQueue(tuple(listed), pending, len(listed) - len(pending))


# --------------------------------------------------------------------------------------
# Retest and adjudication
# --------------------------------------------------------------------------------------


def _key(target: Target) -> str:
    return "/".join(target)


def retest_sample(order: Sequence[Target]) -> set[Target]:
    """One target out of every five consecutive targets of the labelling order: 20%.

    Inside each group of five the one with the smallest hash is taken. Because the groups follow
    the labelling order, any stretch of 5, 10, 15... labelled items holds exactly one fifth
    retest items, and an item's membership never changes as labelling goes on. A last group of
    fewer than five gives none.
    """
    chosen: set[Target] = set()
    for start in range(0, len(order) - RETEST_ONE_IN + 1, RETEST_ONE_IN):
        group = order[start : start + RETEST_ONE_IN]
        chosen.add(min(group, key=lambda t: (hash_key(RETEST_SEED, "retest", _key(t)), t)))
    return chosen


@dataclass(frozen=True)
class RetestQueue:
    due: tuple[Target, ...]  # ready now, in an order of their own (not the first-pass order)
    waiting: int  # in the sample and labelled, but less than seven days ago
    next_due_at: datetime | None  # when the earliest waiting one becomes due
    done: int  # already retested
    sample_size: int  # how many of the whole order are in the retest sample


def retest_queue(
    order: Sequence[Target], records: Sequence[LabelRecord], now: datetime
) -> RetestQueue:
    """Which sampled targets can be retested now.

    The seven days run from the live first-pass record, so a label corrected yesterday is not
    retested today: the point of the wait is that the first answer has been forgotten.
    """
    sample = retest_sample(order)
    resolved = resolve(records)
    due: list[Target] = []
    waiting: list[datetime] = []
    done = 0
    for target in order:
        r = resolved.get(target)
        if target not in sample or r is None or r.first is None:
            continue
        if r.retest is not None:
            done += 1
        elif now - r.first.created_at >= RETEST_WAIT:
            due.append(target)
        else:
            waiting.append(r.first.created_at + RETEST_WAIT)
    by_key = {_key(t): t for t in due}
    shuffled = tuple(by_key[k] for k in hash_order(by_key, RETEST_SEED, "retest-order"))
    return RetestQueue(shuffled, len(waiting), min(waiting, default=None), done, len(sample))


def disputed(order: Sequence[Target], records: Sequence[LabelRecord]) -> list[Resolved]:
    """Targets whose first pass and retest disagree and that have no adjudication yet."""
    resolved = resolve(records)
    return [
        resolved[t]
        for t in order
        if t in resolved and resolved[t].status is LabelStatus.expert_disputed
    ]


def describe_answer(record: LabelRecord) -> str:
    """One line for the adjudication screen: what was answered, why, when, and the note."""
    if isinstance(record, SupportLabelRecord):
        what = record.label.value + (f" ({record.reason.value})" if record.reason else "")
    else:
        what = f"grade {record.grade}"
    line = f"{what}, {record.created_at.date().isoformat()}"
    return line + (f', note: "{record.note}"' if record.note else "")


# --------------------------------------------------------------------------------------
# One object the page talks to
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Session:
    """The dataset folder plus who is labelling under which guide version."""

    dataset: Path
    labeler_id: str
    guide_version: str
    gate: Gate
    clock: Callable[[], datetime]

    def record(
        self,
        target: Target,
        answer: SupportLabel | int,
        *,
        label_pass: LabelPass = LabelPass.first,
        reason: ErrorReason | None = None,
        note: str = "",
        supersedes: str | None = None,
        recheck: bool = False,
    ) -> LabelRecord:
        """Build one record and append it. Refused while the guide is a draft (see the gate).

        `recheck=True` puts the recheck mark in front of the note.
        """
        if not self.gate.allowed:
            raise LabellingError(self.gate.message)
        if recheck:
            # The mark makes the note non-empty, so the schema's own rule ("the reason `other`
            # needs a note") would pass with nothing typed. Apply the rule to what was typed.
            if reason is ErrorReason.other and not note.strip():
                raise LabellingError("the reason 'other' needs a note saying what it was")
            note = recheck_note(note)
        record = make_record(
            target,
            answer,
            labeler_id=self.labeler_id,
            guide_version=self.guide_version,
            label_pass=label_pass,
            now=self.clock(),
            reason=reason,
            note=note,
            supersedes=supersedes,
        )
        # Try the new line against the file BEFORE writing it. `resolve` refuses a file that
        # contradicts itself (two live first-pass labels for one item, a retest with no first
        # pass, a correction of a line that is not there). A key pressed twice by accident
        # would cause exactly that, and a line once appended is never removed.
        model = SupportLabelRecord if target[0] == "support" else RelevanceLabelRecord
        existing = load_records(labels_path(self.dataset, target[0]), model)
        try:
            resolve([*existing, record])
        except LabelFileError as e:
            raise LabellingError(f"Not saved, the label file would contradict itself: {e}") from e
        save(self.dataset, record)
        return record

    def recheck(
        self,
        target: Target,
        answer: SupportLabel,
        *,
        reason: ErrorReason | None = None,
        note: str = "",
    ) -> LabelRecord:
        """Save a second look at an item this labeller already labelled.

        The new record is a first-pass record that names the labeller's current one in
        `supersedes`, so `resolve` takes the new label and still counts the item once. It is
        written even when the label is the same as before: a confirmation is a fact worth
        having on file. To change a recheck answer, use undo (a correction of the correction).
        """
        records = load_records(labels_path(self.dataset, "support"), SupportLabelRecord)
        if target in rechecked(records, self.labeler_id):
            raise LabellingError(
                "Not saved: this item already had its second look. Use undo to change that answer."
            )
        old = own_first(records, target, self.labeler_id)
        if old is None:
            raise LabellingError(
                "Not saved: there is no first-pass label of yours for this item to look at again."
            )
        return self.record(
            target,
            answer,
            label_pass=LabelPass.first,
            reason=reason,
            note=note,
            supersedes=old.record_id,
            recheck=True,
        )


def open_session(
    dataset: Path | str, env: Mapping[str, str], clock: Callable[[], datetime]
) -> Session:
    dataset = Path(dataset)
    guide_version = load_manifest(dataset).guide_version
    return Session(
        dataset, labeler_from_env(env), guide_version, recording_gate(guide_version, env), clock
    )
