"""Turn an append-only file of label records into one answer per item.

This is the only place that decides what counts as an expert-verified label, so the rule
"never mix provisional AI labels with human-verified scores" has a single home.

Rules, applied per target (a support item, or a question-document pair):

1. A record named in another record's `supersedes` is a corrected mistake. It stays in the
   file but is ignored here.
2. Expert records win over AI records. With any expert record present, AI records are ignored.
3. Among expert records:
   - an adjudication settles it                      -> expert_adjudicated
   - a first pass alone, or a retest that agrees     -> expert_verified
   - a retest that disagrees, not yet adjudicated    -> expert_disputed (no usable label)
4. With only an AI record                            -> provisional_ai

Anything ambiguous (two live first-pass labels for one item, a retest with no first pass,
a correction that points at a different item) is an error, not a guess.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from evalbench.schema import (
    LabelerKind,
    LabelPass,
    RelevanceLabelRecord,
    SupportLabelRecord,
)

LabelRecord = SupportLabelRecord | RelevanceLabelRecord
Target = tuple[str, ...]


class LabelStatus(str, Enum):
    provisional_ai = "provisional_ai"
    expert_verified = "expert_verified"
    expert_adjudicated = "expert_adjudicated"
    expert_disputed = "expert_disputed"


EXPERT_USABLE = frozenset({LabelStatus.expert_verified, LabelStatus.expert_adjudicated})


class LabelFileError(ValueError):
    """The label file contradicts itself. The message names the records involved."""


@dataclass(frozen=True)
class Resolved:
    target: Target
    status: LabelStatus
    value: str | int | None  # None only when the status is expert_disputed
    first: LabelRecord | None  # the live first-pass expert record, if any
    retest: LabelRecord | None
    deciding: LabelRecord | None  # the record the value was taken from


def target_of(record: LabelRecord) -> Target:
    if isinstance(record, SupportLabelRecord):
        return ("support", record.item_id)
    return ("relevance", record.question_id, record.doc_id)


def value_of(record: LabelRecord) -> str | int:
    if isinstance(record, SupportLabelRecord):
        return record.label.value
    return record.grade


def _live_records(records: list[LabelRecord]) -> list[LabelRecord]:
    by_id: dict[str, LabelRecord] = {}
    for r in records:
        if r.record_id in by_id:
            raise LabelFileError(f"record_id {r.record_id} appears more than once")
        by_id[r.record_id] = r

    replaced: set[str] = set()
    for r in records:
        if r.supersedes is None:
            continue
        old = by_id.get(r.supersedes)
        if old is None:
            raise LabelFileError(
                f"{r.record_id} supersedes {r.supersedes}, which is not in the file"
            )
        same = (
            target_of(old) == target_of(r)
            and old.label_pass is r.label_pass
            and old.labeler_kind is r.labeler_kind
        )
        if not same:
            raise LabelFileError(
                f"{r.record_id} supersedes {old.record_id} but they differ in item, pass or labeler kind"
            )
        if old.record_id in replaced:
            raise LabelFileError(f"{old.record_id} is superseded by more than one record")
        replaced.add(old.record_id)
    return [r for r in records if r.record_id not in replaced]


def _only(records: list[LabelRecord], what: str, target: Target) -> LabelRecord | None:
    if len(records) > 1:
        ids = ", ".join(r.record_id for r in records)
        raise LabelFileError(
            f"{target} has {len(records)} live {what} records ({ids}); expected one"
        )
    return records[0] if records else None


def resolve(records: Iterable[LabelRecord]) -> dict[Target, Resolved]:
    """One `Resolved` per target that has at least one live record."""
    grouped: dict[Target, list[LabelRecord]] = defaultdict(list)
    for r in _live_records(list(records)):
        grouped[target_of(r)].append(r)

    out: dict[Target, Resolved] = {}
    for target, group in grouped.items():
        experts = [r for r in group if r.labeler_kind is LabelerKind.expert]
        if not experts:
            ai = _only(group, "AI", target)
            assert ai is not None
            out[target] = Resolved(target, LabelStatus.provisional_ai, value_of(ai), None, None, ai)
            continue

        def of_pass(p: LabelPass, experts: list[LabelRecord] = experts) -> list[LabelRecord]:
            return [r for r in experts if r.label_pass is p]

        first = _only(of_pass(LabelPass.first), "first-pass expert", target)
        retest = _only(of_pass(LabelPass.retest), "retest expert", target)
        final = _only(of_pass(LabelPass.adjudication), "adjudication", target)
        if first is None:
            raise LabelFileError(f"{target} has a retest or adjudication but no first-pass label")

        if final is not None:
            out[target] = Resolved(
                target, LabelStatus.expert_adjudicated, value_of(final), first, retest, final
            )
        elif retest is not None and value_of(retest) != value_of(first):
            out[target] = Resolved(target, LabelStatus.expert_disputed, None, first, retest, None)
        else:
            out[target] = Resolved(
                target, LabelStatus.expert_verified, value_of(first), first, retest, first
            )
    return out


def expert_only(resolved: dict[Target, Resolved]) -> dict[Target, Resolved]:
    """The labels a headline score may use: verified or adjudicated by the expert."""
    return {t: r for t, r in resolved.items() if r.status in EXPERT_USABLE}


def retest_pairs(resolved: dict[Target, Resolved]) -> list[tuple[str | int, str | int]]:
    """(first, retest) values for every target the expert judged twice. Input to Cohen's kappa."""
    return [
        (value_of(r.first), value_of(r.retest))
        for r in resolved.values()
        if r.first is not None and r.retest is not None
    ]
