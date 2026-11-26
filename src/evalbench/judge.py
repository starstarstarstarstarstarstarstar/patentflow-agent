"""An LLM judge for support items, and the test it has to pass before anyone may lean on it.

What the judge sees: the labelling guide, and for one item its statement, its quote and the
cited passage. That is all. It never sees the checker's verdict and never sees a human label:
`judge_item` takes a `SupportItem`, and a `SupportItem` carries neither.

How it decides, in the guide's own order:

1. "Is the quote in the cited passage?" is answered by CODE (`quote_in_passage`), not by the
   model. WHY: a small language model is bad at checking that one string sits inside another,
   and code is perfect at it. The guide says spacing, line breaks and curly or straight
   quotation marks do not count, so those are evened out first. No passage, or a quote that is
   not there, is `invalid_citation` and the model is never asked.
2. "Does the quote back the whole statement?" is answered by the model, which returns one
   label and one reason in a fixed JSON shape (`JudgeAnswer`).

Its judgments are stored as `labeler_kind: ai` records. They are provisional AI labels: never
a headline, never mixed into an expert score.

THE PASS RULE WAS FIXED BEFORE THE JUDGE SAW ANY ITEM (2026-11-26, SPEC decision 7):

  C1. Cohen's kappa between the judge and the expert, over the four labels, is at least
      `KAPPA_MIN` (0.70). It must hold on all expert-labelled items AND on the items whose
      label was not led by an AI, so the AI-led labels cannot carry a pass by themselves.
  C2. The judge's kappa is at most `GAP_MAX` (0.10) below the expert's own retest kappa.
      When no retest exists, C2 is "not measurable"; it is then neither met nor failed, and
      the verdict says so in words.
  An item the judge could not answer counts as a disagreement.

  PASS = C1 holds in both groups, and C2 is met or not measurable. Anything else is FAIL.
  A failed judge is shown as failed, and its labels score nothing.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from evalbench.llm import ChatClient, LLMError
from evalbench.metrics import cohen_kappa, confusion_matrix, wilson_interval
from evalbench.schema import (
    ErrorReason,
    LabelerKind,
    LabelPass,
    SupportItem,
    SupportLabel,
    SupportLabelRecord,
)

JUDGE_PROMPT_VERSION = 1
KAPPA_MIN = 0.70
GAP_MAX = 0.10
NO_ANSWER = "no_answer"  # the judge gave nothing usable for this item
BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 20261126
SUPPORT_LABELS = [label.value for label in SupportLabel]
MODEL_CALL = "model"
ADDRESS_CHECK = "address_check"


class JudgeAnswer(BaseModel):
    """What the model must return. Field order matters: it writes `because` first, so it has
    to say what it compared before it commits to a label.

    No `maxLength` and no `pattern` anywhere: with local Qwen either one silently turns the
    whole schema off (`evalbench.llm.answer_schema` refuses them).
    """

    model_config = ConfigDict(extra="forbid")

    because: str
    label: Literal["supported", "partial", "unsupported", "invalid_citation"]
    reason: Literal[
        "none",
        "negation",
        "background_art",
        "wrong_entity",
        "wrong_number",
        "over_generalised",
        "quote_not_in_passage",
        "other",
    ]


@dataclass(frozen=True)
class Judgment:
    """The judge's answer for one item, already made consistent (see `_tidy`)."""

    item_id: str
    label: SupportLabel
    reason: ErrorReason | None
    note: str
    decided_by: str  # MODEL_CALL or ADDRESS_CHECK


# ---------------------------------------------------------------------------------------
# Step 1: is the quote in the passage? Done by code.
# ---------------------------------------------------------------------------------------

_QUOTE_MARKS = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "`": "'"})


def _even_out(text: str) -> str:
    """Remove the differences the guide says do not count: spacing, line breaks, quote marks."""
    return re.sub(r"\s+", " ", text.translate(_QUOTE_MARKS)).strip()


def quote_in_passage(quote: str, passage_text: str | None) -> bool:
    """Guide, question 1. A changed word, number or unit makes this False; spacing does not."""
    if passage_text is None:
        return False
    return _even_out(quote) in _even_out(passage_text)


# ---------------------------------------------------------------------------------------
# Step 2: does the quote back the statement? Asked of the model.
# ---------------------------------------------------------------------------------------

SYSTEM_INTRO = (
    "You are a careful labeller. You apply the labelling guide below to ONE support item and "
    "answer in JSON. Follow the guide exactly; its owner rulings are binding. Judge only the "
    "statement, the quote and the cited passage you are given.\n\n"
    "The quote has already been checked by a program and IS in the cited passage, so question 1 "
    "of the guide is settled: do not answer invalid_citation. Answer question 2.\n\n"
    "Write `because` first: one short sentence (at most 30 words) naming what in the statement "
    "the quote does or does not carry. Then `label`, then `reason`. A `supported` label takes "
    "the reason `none`. Every other label takes exactly one reason: the first that applies in "
    "the guide's table, top to bottom.\n\n"
    "===== LABELLING GUIDE =====\n"
)


def build_messages(item: SupportItem, guide_text: str) -> tuple[str, str]:
    """(system text, user text). The system text is the same for every item on purpose: the
    server keeps the guide in its cache, so only the short item text is read each time."""
    system = SYSTEM_INTRO + guide_text.strip() + "\n===== END OF GUIDE ====="
    user = (
        "Support item to label.\n\n"
        f"CITED PASSAGE ({item.passage_id}):\n{item.passage_text}\n\n"
        f"QUOTE:\n{item.quote}\n\n"
        f"STATEMENT:\n{item.statement}\n\n"
        "Does the quote, read where it stands in the passage, back the whole statement?"
    )
    return system, user


def _tidy(item_id: str, answer: JudgeAnswer) -> Judgment:
    """Make the model's label and reason a pair the schema accepts, without changing the label.

    The label is the judgment and is never touched. Only an impossible reason is dropped, and
    the note says that it was.
    """
    label = SupportLabel(answer.label)
    note = answer.because.strip()
    if label is SupportLabel.supported:
        reason = None
    elif label is SupportLabel.invalid_citation:
        reason = ErrorReason.quote_not_in_passage
    elif answer.reason in ("none", ErrorReason.quote_not_in_passage.value):
        # "partial" with no reason, or with a reason that belongs to invalid_citation only.
        reason = None
        note = f"{note} [judge gave reason '{answer.reason}', which does not fit; left empty]"
    else:
        reason = ErrorReason(answer.reason)
    if reason is ErrorReason.other and not note:
        note = "the judge gave the reason 'other' and no explanation"
    return Judgment(item_id, label, reason, note, MODEL_CALL)


def judge_item(
    item: SupportItem, guide_text: str, client: ChatClient, *, max_tokens: int = 200
) -> Judgment:
    """Judge one item. Raises `LLMError` when the model gives nothing usable twice."""
    if item.passage_text is None:
        return Judgment(
            item.item_id,
            SupportLabel.invalid_citation,
            ErrorReason.quote_not_in_passage,
            "address check: there is no passage at the cited address; the model was not asked",
            ADDRESS_CHECK,
        )
    if not quote_in_passage(item.quote, item.passage_text):
        return Judgment(
            item.item_id,
            SupportLabel.invalid_citation,
            ErrorReason.quote_not_in_passage,
            "address check: the quote is not in the cited passage; the model was not asked",
            ADDRESS_CHECK,
        )
    system, user = build_messages(item, guide_text)
    try:
        answer = client.complete(system, user, JudgeAnswer, max_tokens)
    except LLMError:
        # One more try with room to finish: the usual cause is an answer cut off mid-sentence.
        answer = client.complete(system, user, JudgeAnswer, max_tokens * 3)
    return _tidy(item.item_id, answer)


def to_record(
    judgment: Judgment,
    *,
    labeler_id: str,
    guide_version: str,
    now: datetime | None = None,
) -> SupportLabelRecord:
    """A judgment as a label record. `labeler_kind` is always `ai`: provisional, never expert."""
    return SupportLabelRecord(
        record_id=f"judge-p{JUDGE_PROMPT_VERSION}-{judgment.item_id}",
        labeler_id=labeler_id,
        labeler_kind=LabelerKind.ai,
        label_pass=LabelPass.first,
        guide_version=guide_version,
        created_at=now or datetime.now(UTC),
        note=judgment.note,
        item_id=judgment.item_id,
        label=judgment.label,
        reason=judgment.reason,
    )


def judge_labeler_id(model: str) -> str:
    """An id with no spaces that names the model and the prompt version."""
    return f"judge-{re.sub(r'[^A-Za-z0-9.]+', '-', model).strip('-')}-prompt{JUDGE_PROMPT_VERSION}"


# ---------------------------------------------------------------------------------------
# Calibration: how well does the judge agree with the expert?
# ---------------------------------------------------------------------------------------


def _kappa_interval(
    pairs: Sequence[tuple[str, str]], resamples: int = BOOTSTRAP_RESAMPLES
) -> list[float] | None:
    """A 95% interval for kappa by bootstrap: draw the same number of pairs again and again,
    with replacement, and see how far kappa moves. The seed is fixed so the interval is the
    same on every run. None when there is nothing to resample."""
    if len(pairs) < 2:
        return None
    rng = random.Random(BOOTSTRAP_SEED)
    values: list[float] = []
    for _ in range(resamples):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        kappa = cohen_kappa([a for a, _ in sample], [b for _, b in sample]).kappa
        if kappa is not None:  # undefined when a resample holds one label only
            values.append(kappa)
    if not values:
        return None
    values.sort()
    low = values[int(0.025 * (len(values) - 1))]
    high = values[int(0.975 * (len(values) - 1))]
    return [low, high]


def agreement_block(
    item_ids: Sequence[str], expert: Mapping[str, str], judge: Mapping[str, str]
) -> dict:
    """Judge against expert on one group of items. A missing judge answer is a disagreement."""
    ids = [i for i in item_ids if i in expert]
    gold = [expert[i] for i in ids]
    said = [judge.get(i, NO_ANSWER) for i in ids]
    if not ids:
        return {"n": 0, "kappa": None, "raw_agreement": None, "confusion_matrix": None}
    agreement = cohen_kappa(gold, said)
    same = sum(1 for g, s in zip(gold, said, strict=True) if g == s)
    labels = [*SUPPORT_LABELS, NO_ANSWER] if NO_ANSWER in said else SUPPORT_LABELS
    supported = SupportLabel.supported.value
    gate = cohen_kappa([g == supported for g in gold], [s == supported for s in said])
    return {
        "n": len(ids),
        "no_answer": said.count(NO_ANSWER),
        "kappa": agreement.kappa,
        "kappa_interval": _kappa_interval(list(zip(gold, said, strict=True))),
        "raw_agreement": agreement.raw_agreement,
        "raw_agreement_interval": list(wilson_interval(same, len(ids)) or ()) or None,
        "expected_agreement": agreement.expected_agreement,
        # matrix[expert label][judge label]
        "confusion_matrix": confusion_matrix(gold, said, labels),
        # The same comparison with the four labels folded into two: supported or not.
        "supported_or_not_kappa": gate.kappa,
        "supported_or_not_agreement": gate.raw_agreement,
        "disagreements": sorted(i for i, g, s in zip(ids, gold, said, strict=True) if g != s),
    }


def construction_block(
    clean: Sequence[str], planted: Sequence[str], judge: Mapping[str, str]
) -> dict:
    """The judge on items whose answer is known by construction. No human label is used."""
    supported = SupportLabel.supported.value
    passed = [i for i in clean if judge.get(i) == supported]
    rejected = [i for i in planted if judge.get(i, NO_ANSWER) not in (supported, NO_ANSWER)]
    return {
        "measured_against": "by construction",
        "clean_n": len(clean),
        "clean_passed": len(passed),
        "clean_passed_interval": list(wilson_interval(len(passed), len(clean)) or ()) or None,
        "clean_refused": sorted(set(clean) - set(passed)),
        "planted_n": len(planted),
        "planted_rejected": len(rejected),
        "planted_rejected_interval": list(wilson_interval(len(rejected), len(planted)) or ())
        or None,
        "planted_let_through": sorted(set(planted) - set(rejected)),
    }


def verdict(
    kappa_all: float | None, kappa_not_ai_led: float | None, retest_kappa: float | None
) -> dict:
    """Apply the pass rule written at the top of this file. Returns the verdict and the reasons."""
    c1_all = kappa_all is not None and kappa_all >= KAPPA_MIN
    c1_alone = kappa_not_ai_led is not None and kappa_not_ai_led >= KAPPA_MIN
    if retest_kappa is None or kappa_all is None:
        c2 = "not measurable"
    else:
        c2 = "met" if retest_kappa - kappa_all <= GAP_MAX else "failed"
    passed = c1_all and c1_alone and c2 != "failed"
    return {
        "verdict": "PASS" if passed else "FAIL",
        "kappa_min": KAPPA_MIN,
        "gap_max": GAP_MAX,
        "c1_all_labels": c1_all,
        "c1_labels_not_ai_led": c1_alone,
        "c2_gap_to_retest": c2,
        "retest_kappa": retest_kappa,
        "rule_fixed": "2026-11-26, before the judge saw any item (SPEC decision 7)",
    }


def calibrate(
    items: Sequence[SupportItem],
    judge_records: Sequence[SupportLabelRecord],
    expert_gold: Mapping[str, str],
    *,
    ai_led: Sequence[str],
    clean: Sequence[str],
    planted: Sequence[str],
    retest_kappa: float | None,
) -> dict:
    """Everything the report says about the judge. Pure: reads no file and calls no model."""
    judge = {r.item_id: r.label.value for r in judge_records}
    by_check = sorted(r.item_id for r in judge_records if r.note.startswith("address check:"))
    labelled = [i.item_id for i in items if i.item_id in expert_gold]
    led = set(ai_led)
    kind = {i.item_id: i.origin.kind for i in items}
    groups = {
        "all_expert_labels": agreement_block(labelled, expert_gold, judge),
        "not_ai_led": agreement_block([i for i in labelled if i not in led], expert_gold, judge),
        "system_outputs_only": agreement_block(
            [i for i in labelled if kind[i] == "system_output"], expert_gold, judge
        ),
    }
    counts: dict[str, int] = {}
    for label in judge.values():
        counts[label] = counts.get(label, 0) + 1
    return {
        "status": "calibrated",
        "provisional": True,
        "measured_against": "expert (limits in docs/evalbench/LABEL-LOG.md)",
        "prompt_version": JUDGE_PROMPT_VERSION,
        "labeler_ids": sorted({r.labeler_id for r in judge_records}),
        "items_total": len(items),
        "items_judged": len(judge),
        "decided_by_address_check": len(by_check),
        "judge_label_counts": dict(sorted(counts.items())),
        "kappa_interval_method": (
            f"percentile bootstrap, {BOOTSTRAP_RESAMPLES} resamples of the items, fixed seed"
        ),
        "groups": groups,
        "constructed": construction_block(clean, planted, judge),
        **verdict(
            groups["all_expert_labels"]["kappa"], groups["not_ai_led"]["kappa"], retest_kappa
        ),
    }


# ---------------------------------------------------------------------------------------
# Running the judge over many items
# ---------------------------------------------------------------------------------------


def run_judge(
    items: Sequence[SupportItem],
    guide_text: str,
    client: ChatClient,
    *,
    guide_version: str,
    done: Sequence[str] = (),
    on_record: Callable[[SupportLabelRecord], None],
    on_failure: Callable[[str, str], None] = lambda item_id, why: None,
    workers: int = 1,
) -> int:
    """Judge every item not in `done`; hand each record to `on_record` as soon as it exists.

    Records are handed over one by one so a run that is stopped half way loses nothing and can
    be started again with `done` set to what is already on disk. Returns how many were judged.
    """
    from concurrent.futures import ThreadPoolExecutor

    todo = [i for i in items if i.item_id not in set(done)]
    labeler_id = judge_labeler_id(client.model)

    def one(item: SupportItem) -> SupportLabelRecord | None:
        try:
            judgment = judge_item(item, guide_text, client)
        except LLMError as e:
            on_failure(item.item_id, str(e))
            return None
        return to_record(judgment, labeler_id=labeler_id, guide_version=guide_version)

    judged = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        # `map` gives results back in the order of `todo`, so the file is written in a
        # stable order even when several items are judged at once.
        for record in pool.map(one, todo):
            if record is not None:
                on_record(record)
                judged += 1
    return judged
