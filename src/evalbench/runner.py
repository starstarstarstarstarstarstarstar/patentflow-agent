"""`evalbench validate` and `evalbench run`: the reproducible tier.

Reproducible means: no language model, no API key, no GPU. Given the same dataset files, the
same code commit and the same adapter, every field of the result is the same on any machine,
except `created_at` and `timing`.

Three rules shape the result file, and each is there to stop a false statement:

1. A score that cannot be computed is `null` and carries a reason. Today no expert label
   exists, so every performance field is null with the reason "awaiting expert labels".
   Null is not zero: zero would say "the system got everything wrong".
2. Scores on provisional AI labels live in their own section, flagged `provisional`. They are
   never added to, averaged with, or shown in place of expert scores.
3. Retrieval scores are *pooled* Recall@K with the share of the top K that has been judged.
   An unjudged document is unknown, not irrelevant.
"""

from __future__ import annotations

import json
import random
import subprocess
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from evalbench import __version__
from evalbench.adapters.base import Adapter, AdapterError, RetrieverSkipped, check_ranking
from evalbench.io import (
    MANIFEST_NAME,
    DatasetError,
    load_manifest,
    read_jsonl,
    sha256_file,
    verify_manifest,
)
from evalbench.judge import calibrate
from evalbench.judge_split import SPLIT_FILE, load_split
from evalbench.judge_v2 import calibrate_v2
from evalbench.label_facts import beside_the_score, load_facts
from evalbench.labelling import (
    QUESTIONS_FILE,
    RELEVANCE_LABELS_FILE,
    SUPPORT_DRAW_FILE,
    SUPPORT_LABELS_FILE,
)
from evalbench.labels import LabelFileError, LabelStatus, expert_only, resolve, retest_pairs
from evalbench.metrics import (
    accuracy,
    cohen_kappa,
    confusion_matrix,
    gate_scores,
    per_label_scores,
    pooled_recall_at_k,
    summarise_recall,
    wilson_interval,
)
from evalbench.pools import (
    CORPUS_FILE,
    DEFAULT_K,
    DRAFT_QUESTIONS,
    check_pools,
    coverage_text,
    is_partial,
    load_pool,
    questions_state,
    read_index,
)
from evalbench.questions import check_questions
from evalbench.relevance_judge import NO_CALIBRATION
from evalbench.schema import (
    CorpusDocument,
    DatasetManifest,
    ErrorReason,
    LabelerKind,
    QuestionItem,
    RelevanceLabelRecord,
    SupportItem,
    SupportLabel,
    SupportLabelRecord,
    reason_mismatch,
)

RESULT_SCHEMA = "evalbench.result/1"
AWAITING = "awaiting expert labels"
SUPPORT_ITEMS_FILE = "support_items.jsonl"
PROVISIONAL_SUPPORT_FILE = "provisional/support_ai_labels.jsonl"
# The LLM judge's labels (see `evalbench.judge`). A file of its own, on purpose: the judge is
# a second AI labeller, and an item may hold one live AI record per file, not two in one.
JUDGE_SUPPORT_FILE = "provisional/support_judge_labels.jsonl"
# Version 2 of that judge (see `evalbench.judge_v2`). Its own file: the version 1 labels stay
# exactly as they were published, and the two are measured by two different rules.
JUDGE_V2_SUPPORT_FILE = "provisional/support_judge_labels_v2.jsonl"
# The relevance judge's grades (see `evalbench.relevance_judge`). AI records only. They feed
# the block `retrieval_provisional` and nothing else: the expert block `retrieval` reads
# `labels/relevance.jsonl` and never this file.
RELEVANCE_JUDGE_FILE = "provisional/relevance_judge_labels.jsonl"
# Folders the manifest does not pin: labels grow with every judgment, drafts are not released.
UNPINNED_DIRS = ("labels", "drafts")
SUPPORT_LABELS = [label.value for label in SupportLabel]
UNLABELLED = "unlabelled"
# The moment the reason/label rule came into force (see `schema.reason_mismatch`). A record
# made before it with a pair that does not fit is history: it is listed as a NOTE and left
# alone, because a label file is append-only. A record made after it could not have come
# from the labelling page, which refuses such a pair, so it is a PROBLEM.
REASON_RULE_SINCE = datetime(2026, 11, 26, 6, 0, tzinfo=UTC)


class RunError(RuntimeError):
    """The run cannot produce an honest result. The message says why."""


# ---------------------------------------------------------------------------------------
# Loading and validating
# ---------------------------------------------------------------------------------------


@dataclass
class Loaded:
    """A dataset read from disk, with everything that was found wrong with it."""

    folder: Path
    manifest: DatasetManifest | None = None
    corpus: list[CorpusDocument] = field(default_factory=list)
    items: list[SupportItem] = field(default_factory=list)
    questions: list[QuestionItem] = field(default_factory=list)
    questions_state: str = "none"
    current_pools: tuple[str, ...] = ()
    partial_pools: int = 0  # current pools built from fewer retrievers than planned
    drafts: int = 0
    expert_support: list[SupportLabelRecord] = field(default_factory=list)
    provisional_support: list[SupportLabelRecord] = field(default_factory=list)
    judge_support: list[SupportLabelRecord] = field(default_factory=list)
    judge_support_v2: list[SupportLabelRecord] = field(default_factory=list)
    relevance: list[RelevanceLabelRecord] = field(default_factory=list)
    judge_relevance: list[RelevanceLabelRecord] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _read(loaded: Loaded, rel: str, model: type) -> list:
    """Read one record file if it exists; a malformed file becomes a problem, not a crash."""
    path = loaded.folder / rel
    if not path.is_file():
        return []
    try:
        records = read_jsonl(path, model)
    except DatasetError as e:
        loaded.problems.append(str(e))
        return []
    pinned = loaded.manifest.files.get(rel) if loaded.manifest else None
    if pinned is not None and pinned.records is not None and pinned.records != len(records):
        loaded.problems.append(
            f"{rel}: the manifest says {pinned.records} records, the file has {len(records)}"
        )
    return records


def _repeats(ids: Sequence[str]) -> list[str]:
    return sorted(i for i, n in Counter(ids).items() if n > 1)


def _check_label_file(
    loaded: Loaded, rel: str, records: Sequence, want: LabelerKind, known_targets: set | None
) -> None:
    """One label file must hold one kind of labeller, name real targets, and not contradict itself."""
    wrong_kind = [r.record_id for r in records if r.labeler_kind is not want]
    if wrong_kind:
        loaded.problems.append(
            f"{rel}: {len(wrong_kind)} records are not '{want.value}' labels (first: {wrong_kind[0]}). "
            "Expert and AI labels are kept in separate files and never mixed."
        )
    if want is LabelerKind.expert:
        drafts = [r.record_id for r in records if r.guide_version.endswith("-draft")]
        if drafts:
            loaded.problems.append(
                f"{rel}: {len(drafts)} expert labels were recorded under a draft guide "
                f"(first: {drafts[0]}). The guide must be final before judgments are collected."
            )
    _check_reason_pairs(loaded, rel, records)
    try:
        resolved = resolve(records)
    except LabelFileError as e:
        loaded.problems.append(f"{rel}: {e}")
        return
    if known_targets is not None:
        unknown = sorted(t for t in resolved if t not in known_targets)
        if unknown:
            loaded.problems.append(
                f"{rel}: {len(unknown)} labelled targets do not exist in the dataset "
                f"(first: {'/'.join(unknown[0][1:])})"
            )


def _check_reason_pairs(loaded: Loaded, rel: str, records: Sequence) -> None:
    """A reason must belong to its label. New records: a problem. Old records: one note."""
    old: list[str] = []
    for r in records:
        if not isinstance(r, SupportLabelRecord):
            continue  # relevance grades have no reason
        mismatch = reason_mismatch(r.label, r.reason)
        if mismatch is None:
            continue
        if r.created_at >= REASON_RULE_SINCE:
            loaded.problems.append(
                f"{rel}: record {r.record_id} (item {r.item_id}): {mismatch}. "
                "The labelling page refuses this pair, so this line was not made by it."
            )
        else:
            old.append(f"{r.item_id} {r.label.value} + {r.reason.value}")
    if old:
        loaded.notes.append(
            f"{rel}: {len(old)} records made before the reason rule of "
            f"{REASON_RULE_SINCE:%Y-%m-%d %H:%M} UTC pair a label with a reason that does not "
            "belong to it. They are kept as recorded "
            f"(the file is append-only): {'; '.join(old)}"
        )


def load_dataset(folder: Path | str) -> Loaded:
    """Read a dataset folder and collect every problem in it. Never raises for a bad file."""
    folder = Path(folder)
    loaded = Loaded(folder=folder)
    try:
        loaded.manifest = load_manifest(folder)
    except (DatasetError, FileNotFoundError) as e:
        loaded.problems.append(f"{MANIFEST_NAME}: cannot be read ({e})")
        return loaded

    # 1. Checksums: is every pinned file exactly what was released?
    loaded.problems.extend(verify_manifest(folder))
    # 2. Is there a file the manifest does not know about? It would be unversioned content.
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if not path.is_file() or rel.name == MANIFEST_NAME or rel.parts[0] in UNPINNED_DIRS:
            continue
        if rel.as_posix() not in loaded.manifest.files:
            loaded.problems.append(
                f"{rel.as_posix()}: in the dataset folder but not in the manifest"
            )

    # 3. Schema of every record file.
    loaded.corpus = _read(loaded, CORPUS_FILE, CorpusDocument)
    for doc_id in _repeats([d.doc_id for d in loaded.corpus]):
        loaded.problems.append(f"{CORPUS_FILE}: doc_id {doc_id} appears more than once")
    loaded.items = _read(loaded, SUPPORT_ITEMS_FILE, SupportItem)
    for item_id in _repeats([i.item_id for i in loaded.items]):
        loaded.problems.append(f"{SUPPORT_ITEMS_FILE}: item_id {item_id} appears more than once")
    item_targets = {("support", i.item_id) for i in loaded.items}

    draw = folder / SUPPORT_DRAW_FILE
    if draw.is_file():
        order = json.loads(draw.read_text(encoding="utf-8")).get("order", [])
        if set(order) != {i.item_id for i in loaded.items}:
            loaded.problems.append(
                f"{SUPPORT_DRAW_FILE}: its labelling order does not name the same items as "
                f"{SUPPORT_ITEMS_FILE}"
            )

    # 4. Questions and pools.
    loaded.questions_state, why = questions_state(folder)
    doc_ids = {d.doc_id for d in loaded.corpus}
    pool_targets: set = set()
    if loaded.questions_state == "broken":
        loaded.problems.append(f"{QUESTIONS_FILE}: {why}")
    elif loaded.questions_state == "frozen":
        loaded.questions = _read(loaded, QUESTIONS_FILE, QuestionItem)
        loaded.problems.extend(
            f"{QUESTIONS_FILE}: {p}"
            for p in check_questions(
                loaded.questions, loaded.corpus, corpus_id=loaded.manifest.name
            )
        )
    try:
        pools = check_pools(folder, loaded.questions, doc_ids)
    except DatasetError as e:
        loaded.problems.append(str(e))
    else:
        loaded.problems.extend(f"pools: {p}" for p in pools.problems)
        loaded.notes.extend(f"pools: {n}" for n in pools.notes)
        loaded.current_pools = pools.current
        tagged = read_index(folder).get("pools", {})
        loaded.partial_pools = sum(1 for qid in pools.current if is_partial(tagged.get(qid, {})))
        for qid in pools.current:
            pool_targets |= {("relevance", qid, e.doc_id) for e in load_pool(folder, qid)}
    if loaded.questions_state == "none":
        loaded.notes.append(f"{QUESTIONS_FILE}: {why}; retrieval is not scored")
    drafts = folder / DRAFT_QUESTIONS
    # Drafts only "wait" while nothing is frozen. After freezing, the drafts file is just the
    # source the frozen file was copied from, and counting it again would mislead.
    if drafts.is_file() and loaded.questions_state == "none":
        text = drafts.read_text(encoding="utf-8")
        loaded.drafts = sum(1 for line in text.splitlines() if line.strip())
        loaded.notes.append(
            f"{DRAFT_QUESTIONS}: {loaded.drafts} draft questions wait for the owner; "
            "drafts are not part of the release and are never scored"
        )

    # 5. Label files: consistent with themselves and with the items they name.
    loaded.expert_support = _read(loaded, SUPPORT_LABELS_FILE, SupportLabelRecord)
    _check_label_file(
        loaded, SUPPORT_LABELS_FILE, loaded.expert_support, LabelerKind.expert, item_targets
    )
    loaded.provisional_support = _read(loaded, PROVISIONAL_SUPPORT_FILE, SupportLabelRecord)
    _check_label_file(
        loaded, PROVISIONAL_SUPPORT_FILE, loaded.provisional_support, LabelerKind.ai, item_targets
    )
    loaded.judge_support = _read(loaded, JUDGE_SUPPORT_FILE, SupportLabelRecord)
    _check_label_file(
        loaded, JUDGE_SUPPORT_FILE, loaded.judge_support, LabelerKind.ai, item_targets
    )
    loaded.judge_support_v2 = _read(loaded, JUDGE_V2_SUPPORT_FILE, SupportLabelRecord)
    _check_label_file(
        loaded, JUDGE_V2_SUPPORT_FILE, loaded.judge_support_v2, LabelerKind.ai, item_targets
    )
    loaded.relevance = _read(loaded, RELEVANCE_LABELS_FILE, RelevanceLabelRecord)
    _check_label_file(
        loaded, RELEVANCE_LABELS_FILE, loaded.relevance, LabelerKind.expert, pool_targets
    )
    loaded.judge_relevance = _read(loaded, RELEVANCE_JUDGE_FILE, RelevanceLabelRecord)
    _check_label_file(
        loaded, RELEVANCE_JUDGE_FILE, loaded.judge_relevance, LabelerKind.ai, pool_targets
    )
    try:
        resolve([*loaded.relevance, *loaded.judge_relevance])
    except LabelFileError as e:
        loaded.problems.append(f"{RELEVANCE_LABELS_FILE} + {RELEVANCE_JUDGE_FILE}: {e}")
    try:
        # Read together as well: a record id used in both files would make one item ambiguous.
        resolve([*loaded.expert_support, *loaded.provisional_support])
    except LabelFileError as e:
        loaded.problems.append(f"{SUPPORT_LABELS_FILE} + {PROVISIONAL_SUPPORT_FILE}: {e}")
    try:
        resolve([*loaded.expert_support, *loaded.judge_support])
    except LabelFileError as e:
        loaded.problems.append(f"{SUPPORT_LABELS_FILE} + {JUDGE_SUPPORT_FILE}: {e}")
    try:
        resolve([*loaded.expert_support, *loaded.judge_support_v2])
    except LabelFileError as e:
        loaded.problems.append(f"{SUPPORT_LABELS_FILE} + {JUDGE_V2_SUPPORT_FILE}: {e}")
    if not loaded.expert_support and not loaded.relevance:
        loaded.notes.append("labels: no expert label exists yet")
    return loaded


@dataclass(frozen=True)
class Validation:
    problems: tuple[str, ...]
    notes: tuple[str, ...]
    counts: dict[str, int]
    # Current pools built from fewer retrievers than planned. Kept beside `counts`, not in it:
    # it is a warning about how the pools were made, not a count of what the dataset holds.
    partial_pools: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems


def _counts(loaded: Loaded) -> dict[str, int]:
    return {
        "corpus_documents": len(loaded.corpus),
        "support_items": len(loaded.items),
        "frozen_questions": len(loaded.questions),
        "draft_questions": loaded.drafts,
        "pools_current": len(loaded.current_pools),
        "expert_support_records": len(loaded.expert_support),
        "provisional_support_records": len(loaded.provisional_support),
        "judge_support_records": len(loaded.judge_support),
        "expert_relevance_records": len(loaded.relevance),
        "judge_relevance_records": len(loaded.judge_relevance),
    }


def validate(folder: Path | str) -> Validation:
    """Schema, checksums, label-file consistency and stale pools, as one list of problems."""
    loaded = load_dataset(folder)
    return Validation(
        tuple(loaded.problems), tuple(loaded.notes), _counts(loaded), loaded.partial_pools
    )


# ---------------------------------------------------------------------------------------
# Scoring the support judge
# ---------------------------------------------------------------------------------------

INTERVAL_METHOD = (
    "Wilson 95% interval; every item counted once and treated as independent. Not weighted "
    "back to the population the items were drawn from, and not adjusted for several items "
    "coming from one document."
)


def _interval(pair: tuple[float, float] | None) -> list[float] | None:
    return list(pair) if pair is not None else None


def _score_block(gold: Sequence[str], predicted: Sequence[str]) -> dict:
    """Confusion matrix and scores for one group of items. `gold` must not be empty."""
    matrix = confusion_matrix(gold, predicted, SUPPORT_LABELS)
    correct = sum(matrix[label][label] for label in matrix)
    return {
        "n": len(gold),
        "confusion_matrix": matrix,  # matrix[expert label][system verdict]
        "accuracy": accuracy(matrix),
        "accuracy_interval": _interval(wilson_interval(correct, len(gold))),
        "per_label": {k: asdict(v) for k, v in per_label_scores(matrix).items()},
        # "supported" against everything else: of the claims the system would let into a
        # report, how many does the labeller agree are supported (precision), and how many
        # of the truly supported ones does it let through (recall).
        "supported_gate": asdict(gate_scores(gold, predicted, SupportLabel.supported.value)),
    }


_EMPTY_BLOCK = {
    "n": 0,
    "confusion_matrix": None,
    "accuracy": None,
    "accuracy_interval": None,
    "per_label": None,
    "supported_gate": None,
}


def score_support(
    items: Sequence[SupportItem],
    predicted: Mapping[str, str],
    gold: Mapping[str, str],
    *,
    empty_reason: str,
) -> dict:
    """Score the system's verdicts against one set of labels, overall and by origin kind.

    Only items that have a label in `gold` are scored. With none, every score is None and
    `reason` says why: nothing was measured, which is not the same as a score of zero.
    """
    scored = [i for i in items if i.item_id in gold]
    if not scored:
        return {
            "status": empty_reason,
            "reason": empty_reason,
            **_EMPTY_BLOCK,
            "by_origin_kind": None,
        }
    out = {
        "status": "scored",
        "reason": None,
        **_score_block([gold[i.item_id] for i in scored], [predicted[i.item_id] for i in scored]),
    }
    # A constructed probe and a real system output are different populations. Every report
    # shows them apart, so an easy hand-written set can never lift a number unnoticed.
    by_kind: dict[str, dict] = {}
    for kind in sorted({i.origin.kind for i in scored}):
        group = [i for i in scored if i.origin.kind == kind]
        by_kind[kind] = _score_block(
            [gold[i.item_id] for i in group], [predicted[i.item_id] for i in group]
        )
    out["by_origin_kind"] = by_kind
    out["interval_method"] = INTERVAL_METHOD
    # Item by item: does the system's verdict equal the label? Two runs on the same items can
    # then be compared item by item (`evalbench compare`), which is sharper than holding two
    # intervals against each other. It repeats no label: only "agrees" or "does not".
    out["agrees_per_item"] = {i.item_id: predicted[i.item_id] == gold[i.item_id] for i in scored}
    return out


def _support_gold(records: Sequence[SupportLabelRecord], expert: bool) -> dict[str, str]:
    """item id -> label, from one file's records. Expert gold keeps only usable labels."""
    resolved = resolve(records)
    if expert:
        resolved = expert_only(resolved)
    return {target[1]: str(r.value) for target, r in resolved.items() if r.value is not None}


def error_reasons(records: Sequence[SupportLabelRecord]) -> dict:
    """Why the expert said "not supported", counted over the labels a headline score may use.

    Every non-supported expert label carries exactly one reason (the schema enforces it), so
    the counts add up to the number of usable labels that are not "supported".
    """
    counts = dict.fromkeys((reason.value for reason in ErrorReason), 0)
    by_label: dict[str, dict[str, int]] = {}
    for r in expert_only(resolve(records)).values():
        record = r.deciding
        if not isinstance(record, SupportLabelRecord) or record.reason is None:
            continue
        counts[record.reason.value] += 1
        row = by_label.setdefault(record.label.value, dict.fromkeys(counts, 0))
        row[record.reason.value] += 1
    return {"n_not_supported": sum(counts.values()), "counts": counts, "by_label": by_label}


# Under this many pairs a kappa swings too much from one disagreement to be read as a level.
RETEST_MIN_PAIRS = 30


def retest_agreement(records: Sequence[SupportLabelRecord]) -> dict:
    """Does the expert give the same label twice? First pass against the blind retest.

    A pair that was later adjudicated still counts here: the question is how often the two
    blind answers agreed, not what the final label became.
    """
    pairs = retest_pairs(resolve(records))
    agreement = cohen_kappa([first for first, _ in pairs], [second for _, second in pairs])
    if agreement.n == 0:
        why = "no item has been labelled twice yet"
    elif agreement.kappa is None:
        why = "kappa is undefined: both passes used one single label, so chance agreement is total"
    else:
        why = None
    return {
        "status": "scored" if agreement.n else "no retest pair yet",
        "pairs": agreement.n,
        "minimum_pairs_to_interpret": RETEST_MIN_PAIRS,
        "too_small_to_interpret": agreement.n < RETEST_MIN_PAIRS,
        "raw_agreement": agreement.raw_agreement,
        "expected_agreement": agreement.expected_agreement,
        "kappa": agreement.kappa,
        "kappa_reason": why,
        # JSON has no tuple keys, so each kind of disagreement becomes one small record.
        "disagreements": [
            {"first": first, "retest": second, "count": n}
            for (first, second), n in sorted(agreement.disagreements.items())
        ],
    }


def judge_calibration(loaded: Loaded, facts_path: Path | str | None) -> dict:
    """The LLM judge against the expert labels, or the reason it could not be measured.

    The judge's labels are never used as gold anywhere in a run. This block only answers "may
    this judge be leaned on?", and the answer is PASS or FAIL by the rule in `evalbench.judge`.
    Never raises for a missing facts file: the result is still written, with the reason.
    """

    def unmeasured(status: str, reason: str) -> dict:
        return {
            "status": status,
            "reason": reason,
            "verdict": None,
            "label_file": JUDGE_SUPPORT_FILE,
            "provisional": True,
        }

    assert loaded.manifest is not None
    if not loaded.judge_support:
        return unmeasured("no judge labels", "no LLM judge has been run on this dataset")
    expert_gold = _support_gold(loaded.expert_support, expert=True)
    if not expert_gold:
        return unmeasured("not calibrated", "there is no expert label to calibrate against")
    if facts_path is None or not Path(facts_path).is_file():
        return unmeasured(
            "not calibrated",
            "no label facts file was given, so the AI-led labels and the planted faults are "
            "not known to this run",
        )
    try:
        facts = load_facts(facts_path)
    except ValueError as e:
        return unmeasured("not calibrated", str(e))
    if (facts.dataset_name, facts.dataset_version) != (
        loaded.manifest.name,
        loaded.manifest.version,
    ):
        return unmeasured(
            "not calibrated",
            f"the label facts file is about {facts.dataset_name} {facts.dataset_version}, "
            f"not about {loaded.manifest.name} {loaded.manifest.version}",
        )
    retest = retest_agreement(loaded.expert_support)
    # A retest kappa from a handful of pairs is not a reference worth comparing against.
    retest_kappa = None if retest["too_small_to_interpret"] else retest["kappa"]
    return {
        "label_file": JUDGE_SUPPORT_FILE,
        "reason": None,
        **calibrate(
            loaded.items,
            # Live records only: a corrected judge record stays in the file but is not used.
            [r.deciding for r in resolve(loaded.judge_support).values() if r.deciding],
            expert_gold,
            ai_led=facts.ai_led_items,
            clean=facts.clean_items,
            planted=facts.planted_fault_items,
            retest_kappa=retest_kappa,
        ),
    }


def judge_v2_calibration(loaded: Loaded, facts_path: Path | str | None) -> dict:
    """Version 2 of the LLM judge, measured on the held-out half only.

    The same care as `judge_calibration`: the judge's labels are never gold, and a missing
    file gives a reason, not an error. The difference is the rule. Version 2 was shaped on the
    development half of `sampling/judge_split_2.json`, so only the held-out half decides.
    """

    def unmeasured(status: str, reason: str) -> dict:
        return {
            "status": status,
            "reason": reason,
            "verdict": None,
            "label_file": JUDGE_V2_SUPPORT_FILE,
            "provisional": True,
        }

    assert loaded.manifest is not None
    if not loaded.judge_support_v2:
        return unmeasured("no judge labels", "version 2 of the judge has not been run here")
    expert_gold = _support_gold(loaded.expert_support, expert=True)
    if not expert_gold:
        return unmeasured("not calibrated", "there is no expert label to calibrate against")
    try:
        split = load_split(loaded.folder)
    except ValueError as e:
        # Without the split nobody can say which items the judge was shaped on, and a score
        # over all items would count those as if they were a test.
        return unmeasured("not calibrated", f"no usable split into halves ({e})")
    if facts_path is None or not Path(facts_path).is_file():
        return unmeasured(
            "not calibrated",
            "no label facts file was given, so the AI-led labels and the planted faults are "
            "not known to this run",
        )
    try:
        facts = load_facts(facts_path)
    except ValueError as e:
        return unmeasured("not calibrated", str(e))
    if (facts.dataset_name, facts.dataset_version) != (
        loaded.manifest.name,
        loaded.manifest.version,
    ):
        return unmeasured(
            "not calibrated",
            f"the label facts file is about {facts.dataset_name} {facts.dataset_version}, "
            f"not about {loaded.manifest.name} {loaded.manifest.version}",
        )
    return {
        "label_file": JUDGE_V2_SUPPORT_FILE,
        "split_file": SPLIT_FILE,
        "reason": None,
        **calibrate_v2(
            loaded.items,
            [r.deciding for r in resolve(loaded.judge_support_v2).values() if r.deciding],
            expert_gold,
            split,
            ai_led=facts.ai_led_items,
            clean=facts.clean_items,
            planted=facts.planted_fault_items,
        ),
    }


def _item_counts(loaded: Loaded) -> dict:
    """How many items there are, by where they came from and by how far their labelling got."""
    # Both files together: `resolve` lets an expert label win over an AI label for one item.
    resolved = resolve([*loaded.expert_support, *loaded.provisional_support])
    statuses = [UNLABELLED, *(s.value for s in LabelStatus)]
    by_status = dict.fromkeys(statuses, 0)
    kinds = sorted({i.origin.kind for i in loaded.items})
    table = {kind: dict.fromkeys(statuses, 0) for kind in kinds}
    for item in loaded.items:
        r = resolved.get(("support", item.item_id))
        status = r.status.value if r else UNLABELLED
        by_status[status] += 1
        table[item.origin.kind][status] += 1
    return {
        "total": len(loaded.items),
        "by_origin_kind": {kind: sum(table[kind].values()) for kind in kinds},
        "by_label_status": by_status,
        "by_origin_kind_and_label_status": table,
    }


# ---------------------------------------------------------------------------------------
# Scoring retrieval
# ---------------------------------------------------------------------------------------

RECALL_DEFINITION = (
    "Pooled Recall@K = grade-2 documents in the top K / grade-2 documents known in the judged "
    "pool. It is NOT exhaustive corpus recall: a relevant document nobody nominated is "
    "invisible to it. A system whose top K holds an unjudged document is not comparable yet."
)


class _Rankings:
    """Each retriever's top k for each question, fetched once and kept.

    WHY a class: the expert block and the provisional block score the SAME rankings against
    two different sets of grades. Fetching them once makes that plain, and saves the time.
    """

    def __init__(self, loaded: Loaded, adapter: Adapter, k: int) -> None:
        self._loaded, self._adapter, self._k = loaded, adapter, k
        self._known = {d.doc_id for d in loaded.corpus}
        self._kept: dict[tuple[str, str], object] = {}

    def get(self, question: QuestionItem, retriever: str):
        """The ranking, or the `RetrieverSkipped` that says why there is none."""
        key = (retriever, question.item_id)
        if key not in self._kept:
            try:
                ranked = self._adapter.retrieve(question, retriever, self._k)
            except RetrieverSkipped as e:
                self._kept[key] = e
            else:
                problems = check_ranking(ranked, self._known, self._k)
                if problems:
                    raise RunError("; ".join(problems))
                self._kept[key] = ranked
        return self._kept[key]


def _retriever_blocks(
    loaded: Loaded,
    adapter: Adapter,
    k: int,
    rankings: _Rankings,
    grades_by_question: Mapping[str, Mapping[str, int]],
    *,
    unscored: str,
) -> tuple[dict[str, dict], dict[str, list]]:
    """Pooled Recall@K of every retriever against ONE set of grades.

    The caller chooses the grades: the expert's, or the AI judge's. This function cannot
    mix them because it is handed one mapping. Returns the blocks for the result, and the
    raw per-question scores for a caller that wants to add an interval.
    """
    current = set(loaded.current_pools)
    retrievers: dict[str, dict] = {}
    raw: dict[str, list] = {}
    for name in adapter.retrievers():
        per_question = []
        scores = []
        for q in loaded.questions:
            if q.item_id not in current:
                per_question.append(
                    {"question_id": q.item_id, "status": "no current pool", "recall": None}
                )
                continue
            ranked = rankings.get(q, name)
            if isinstance(ranked, RetrieverSkipped):
                # Not scored for this question, and not counted as a zero either.
                per_question.append(
                    {
                        "question_id": q.item_id,
                        "status": "retriever skipped",
                        "reason": str(ranked),
                        "recall": None,
                    }
                )
                continue
            grades = grades_by_question.get(q.item_id, {})
            score = pooled_recall_at_k(ranked.doc_ids, grades, k)
            scores.append(score)
            per_question.append(
                {
                    "question_id": q.item_id,
                    "status": "scored" if score.recall is not None else unscored,
                    "pool_size": len(load_pool(loaded.folder, q.item_id)),
                    "judged_in_pool": len(grades),
                    **asdict(score),
                }
            )
        retrievers[name] = {
            "config": adapter.retriever_config(name),
            "summary": asdict(summarise_recall(scores)),
            "per_question": per_question,
        }
        raw[name] = scores
    return retrievers, raw


def score_retrieval(
    loaded: Loaded, adapter: Adapter, k: int, rankings: _Rankings | None = None
) -> dict:
    """The EXPERT retrieval block. Reads expert relevance labels and nothing else."""
    out: dict = {"k": k, "definition": RECALL_DEFINITION, "retrievers_not_built": {}}
    if loaded.questions_state != "frozen":
        return {
            **out,
            "status": "no frozen questions",
            "reason": f"no question has been frozen; {loaded.drafts} drafts are not scored",
            "questions": 0,
            "retrievers": None,
        }
    out["retrievers_not_built"] = adapter.retrievers_not_built()
    grades_by_question: dict[str, dict[str, int]] = {}
    for target, r in expert_only(resolve(loaded.relevance)).items():
        grades_by_question.setdefault(target[1], {})[target[2]] = int(r.value)

    rankings = rankings or _Rankings(loaded, adapter, k)
    retrievers, _ = _retriever_blocks(
        loaded, adapter, k, rankings, grades_by_question, unscored=AWAITING
    )
    any_grade = any(grades_by_question.values())
    return {
        **out,
        "status": "scored" if any_grade else AWAITING,
        "reason": None if any_grade else "no expert relevance judgment exists yet",
        "questions": len(loaded.questions),
        "pools": pool_completeness(loaded),
        "retrievers": retrievers,
    }


# ---------------------------------------------------------------------------------------
# Retrieval against the AI judge's grades: provisional, and kept in a block of its own
# ---------------------------------------------------------------------------------------

PROVISIONAL_RETRIEVAL_WARNING = (
    "Scored against grades given by an LLM judge that nobody has checked, on AI-written, "
    "unreviewed questions. Never a headline result, never shown in the expert section, "
    "never mixed into an expert figure."
)
NO_GRADE_2 = "undefined: the judge graded no pooled document 2"
MEAN_INTERVAL_RESAMPLES = 2000
MEAN_INTERVAL_SEED = 20261126


def _mean_interval(values: Sequence[float]) -> list[float] | None:
    """A 95% interval for a mean over questions, by bootstrap: draw the same number of
    questions again and again, with replacement, and see how far the mean moves. The seed is
    fixed so the interval is the same on every run. None under two questions."""
    if len(values) < 2:
        return None
    rng = random.Random(MEAN_INTERVAL_SEED)
    means = sorted(
        sum(values[rng.randrange(len(values))] for _ in values) / len(values)
        for _ in range(MEAN_INTERVAL_RESAMPLES)
    )
    return [means[int(0.025 * (len(means) - 1))], means[int(0.975 * (len(means) - 1))]]


def _evidence_check(loaded: Loaded, grades: Mapping[str, Mapping[str, int]]) -> dict:
    """What the judge gave the documents each question was WRITTEN from.

    Every required fact of a question quotes a document, so by the way the question was made
    that document should be a grade 2. The questions were written by an AI and no expert
    reviewed them, so this is one AI agreeing with another. It can show a judge that is
    plainly broken. It is not a calibration.
    """
    pairs = sorted(
        {
            (q.item_id, e.doc_id)
            for q in loaded.questions
            for f in q.required_facts
            for e in f.evidence
        }
    )
    graded = [(qid, doc, grades.get(qid, {}).get(doc)) for qid, doc in pairs]
    judged = [g for _, _, g in graded if g is not None]
    return {
        "what": (
            "grades the judge gave the documents the questions quote as evidence; agreement "
            "between two AIs, not a calibration"
        ),
        "evidence_pairs": len(pairs),
        "judged": len(judged),
        "without_a_grade": sorted(f"{qid}/{doc}" for qid, doc, g in graded if g is None),
        "graded_2": sum(1 for g in judged if g == 2),
        "graded_2_interval": _interval(
            wilson_interval(sum(1 for g in judged if g == 2), len(judged))
        ),
        "graded_1": sum(1 for g in judged if g == 1),
        "graded_0": sum(1 for g in judged if g == 0),
        "not_graded_2": sorted(
            f"{qid}/{doc}" for qid, doc, g in graded if g is not None and g != 2
        ),
    }


def score_retrieval_provisional(
    loaded: Loaded, adapter: Adapter, k: int, rankings: _Rankings | None = None
) -> dict:
    """Pooled Recall@K against the AI relevance judge's grades. Provisional, always.

    Reads `RELEVANCE_JUDGE_FILE` and no expert label. Its output goes under the result key
    `retrieval_provisional`; the expert block `retrieval` is built by `score_retrieval` from
    other records and is not touched here.
    """
    out: dict = {
        "provisional": True,
        "measured_against": "provisional AI",
        "warning": PROVISIONAL_RETRIEVAL_WARNING,
        "questions_note": "AI-written, unreviewed questions",
        "label_file": RELEVANCE_JUDGE_FILE,
        "k": k,
        "definition": RECALL_DEFINITION,
    }
    grades: dict[str, dict[str, int]] = {}
    live = [r.deciding for r in resolve(loaded.judge_relevance).values() if r.deciding]
    for record in live:
        grades.setdefault(record.question_id, {})[record.doc_id] = int(record.grade)
    if loaded.questions_state != "frozen" or not live:
        return {
            **out,
            "status": "no relevance judge grades",
            "reason": "no relevance judge has been run on this dataset's pools",
            "judge": None,
            "retrievers": None,
        }
    rankings = rankings or _Rankings(loaded, adapter, k)
    retrievers, raw = _retriever_blocks(loaded, adapter, k, rankings, grades, unscored=NO_GRADE_2)
    for name, scores in raw.items():
        summary = retrievers[name]["summary"]
        recalls = [s.recall for s in scores if s.recall is not None]
        hits = sum(s.hits for s in scores)
        known = sum(s.known_relevant for s in scores)
        summary["mean_recall_interval"] = _mean_interval(recalls)
        # The same thing counted over documents instead of averaged over questions.
        summary["hits"] = hits
        summary["known_relevant"] = known
        summary["micro_recall"] = hits / known if known else None
        summary["micro_recall_interval"] = _interval(wilson_interval(hits, known))
    in_pools = sum(len(load_pool(loaded.folder, qid)) for qid in loaded.current_pools)
    counts = Counter(g for by_doc in grades.values() for g in by_doc.values())
    return {
        **out,
        "status": "scored against provisional AI grades",
        "reason": None,
        "interval_method": (
            f"mean recall: percentile bootstrap over the questions, {MEAN_INTERVAL_RESAMPLES} "
            "resamples, fixed seed; counts: Wilson score interval"
        ),
        "judge": {
            "labeler_ids": sorted({r.labeler_id for r in live}),
            "calibration": {
                "status": "not calibrated",
                "possible": False,
                "reason": NO_CALIBRATION,
            },
            "pairs_in_pools": in_pools,
            "pairs_judged": len(live),
            "judged_share": len(live) / in_pools if in_pools else None,
            "grade_counts": {str(g): counts.get(g, 0) for g in (0, 1, 2)},
            "evidence_documents": _evidence_check(loaded, grades),
        },
        "questions": len(loaded.questions),
        "pools": pool_completeness(loaded),
        "retrievers": retrievers,
    }


PARTIAL_POOL_WARNING = (
    "A partial pool was built from fewer retrievers than planned. It holds fewer of the "
    "relevant documents, so pooled recall measured against it favours the retrievers that "
    "did contribute."
)


def pool_completeness(loaded: Loaded) -> dict:
    """Which current pools came from every planned retriever, and which are partial."""
    tagged = read_index(loaded.folder).get("pools", {})
    per_question = {}
    for qid in loaded.current_pools:
        tag = tagged.get(qid, {})
        per_question[qid] = {
            "status": coverage_text(tag),
            "partial": is_partial(tag),
            "contributed": tag.get("contributed"),
            "skipped": tag.get("skipped", {}),
        }
    partial = sum(1 for p in per_question.values() if p["partial"])
    return {
        "current": len(per_question),
        "partial": partial,
        "warning": PARTIAL_POOL_WARNING if partial else None,
        "per_question": per_question,
    }


# ---------------------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------------------


def git_state() -> dict[str, str | bool | None]:
    """The commit of the code that ran. None when git cannot say (a copy without history)."""
    here = Path(__file__).resolve().parent

    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(
                ["git", *args], cwd=here, capture_output=True, text=True, timeout=10, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    changed = git("status", "--porcelain", "--untracked-files=no")
    return {
        "git_commit": commit,
        # True = tracked files differ from that commit, so the commit alone does not name the code.
        "git_dirty": None if changed is None else bool(changed),
        "evalbench_version": __version__,
    }


def run(
    folder: Path | str,
    adapter: Adapter,
    *,
    k: int = DEFAULT_K,
    label_facts: Path | str | None = None,
) -> dict:
    """The reproducible tier, as one JSON-ready dictionary.

    `label_facts` is the small file that says which constructed items carry a planted fault
    and which labels were AI-led (see `evalbench.label_facts`). Without it the result still
    holds the expert score, but the report will not print that score: an expert figure is
    only shown with the controls beside it.
    """
    clock = time.perf_counter
    started = clock()
    loaded = load_dataset(folder)
    if loaded.problems:
        # A score computed on a dataset that fails its own checks would describe nothing.
        raise RunError(
            "the dataset does not validate; fix this first:\n  " + "\n  ".join(loaded.problems)
        )
    assert loaded.manifest is not None
    t_loaded = clock()

    # may_write=False: a scoring run reads what was recorded (for example a question's planned
    # search terms); it never writes into the dataset and never asks a model to fill a gap.
    adapter.use_dataset(loaded.folder, may_write=False)
    adapter.prepare(loaded.corpus)
    try:
        predicted = {i.item_id: adapter.judge_support(i).label.value for i in loaded.items}
        judge_error = None
    except AdapterError as e:
        predicted, judge_error = {}, str(e)
    t_judged = clock()

    if judge_error is None:
        expert = score_support(
            loaded.items,
            predicted,
            _support_gold(loaded.expert_support, expert=True),
            empty_reason=AWAITING,
        )
        provisional = score_support(
            loaded.items,
            predicted,
            _support_gold(loaded.provisional_support, expert=False),
            empty_reason="no provisional AI labels in this dataset",
        )
    else:
        blank = {"status": "not run", "reason": judge_error, **_EMPTY_BLOCK, "by_origin_kind": None}
        expert, provisional = dict(blank), dict(blank)
    disputed = sum(
        1
        for r in resolve(loaded.expert_support).values()
        if r.status is LabelStatus.expert_disputed
    )

    # One set of rankings, scored twice: against the expert's grades (the block `retrieval`)
    # and against the AI judge's grades (the block `retrieval_provisional`). Two blocks, so
    # a reader of the file can never take one for the other.
    rankings = _Rankings(loaded, adapter, k) if loaded.questions_state == "frozen" else None
    retrieval = score_retrieval(loaded, adapter, k, rankings)
    retrieval_provisional = score_retrieval_provisional(loaded, adapter, k, rankings)
    t_retrieved = clock()

    manifest = loaded.manifest
    result = {
        "schema": RESULT_SCHEMA,
        "tier": "reproducible",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "reproducibility": (
            "No model, no key, no GPU. Every field except created_at and timing follows from "
            "the dataset files, the code commit and the adapter."
        ),
        "dataset": {
            "name": manifest.name,
            "version": manifest.version,
            "guide_version": manifest.guide_version,
            "manifest_sha256": sha256_file(loaded.folder / MANIFEST_NAME),
            "files": {rel: entry.sha256 for rel, entry in sorted(manifest.files.items())},
            "notes": list(loaded.notes),
        },
        "code": git_state(),
        "adapter": adapter.describe(),
        "items": {
            "support": _item_counts(loaded),
            "questions": {"frozen": len(loaded.questions), "drafts_not_scored": loaded.drafts},
            "relevance_judgments": len(expert_only(resolve(loaded.relevance))),
        },
        "citation_verification": {
            "what": "the system's support verdict against the label, matrix[label][verdict]",
            # The system's verdicts on ALL items, labelled or not. A description of the
            # system's behaviour, not a score: it says nothing about who is right.
            "verdict_counts_all_items": (
                dict(Counter(predicted.values())) if judge_error is None else None
            ),
            "expert": {
                **expert,
                "disputed_items_left_out": disputed,
                "error_reasons": error_reasons(loaded.expert_support),
                "consistency_retest": retest_agreement(loaded.expert_support),
                # What the report prints next to every expert figure (and without which it
                # prints none): constructed controls, attention check, AI-led count, limits.
                "beside_the_score": beside_the_score(
                    label_facts,
                    dataset_name=loaded.manifest.name,
                    dataset_version=loaded.manifest.version,
                    items=loaded.items,
                    predicted=predicted,
                    expert_records=loaded.expert_support,
                ),
            },
            # The LLM judge, measured against the expert. Its labels score nothing above or
            # below: this block is about the judge itself.
            "llm_judge": judge_calibration(loaded, label_facts),
            # Version 2 of that judge, by its own rule (held-out half only). A second block,
            # so the version 1 measurement above stays exactly what it was.
            "llm_judge_v2": judge_v2_calibration(loaded, label_facts),
            "provisional_ai": {
                "provisional": True,
                "warning": (
                    "Scored against AI-written labels, not expert judgments. A change detector "
                    "only: never a headline result, never mixed with the expert section."
                ),
                "label_file": PROVISIONAL_SUPPORT_FILE,
                **provisional,
            },
        },
        "retrieval": retrieval,
        "retrieval_provisional": retrieval_provisional,
        "required_fact_recall": {
            "status": "not part of the reproducible tier",
            "reason": "needs a system's full answer to each question, which needs a model",
            "recall": None,
        },
        "timing": {
            "load_and_validate_s": round(t_loaded - started, 3),
            "support_judge_s": round(t_judged - t_loaded, 3),
            "retrieval_s": round(t_retrieved - t_judged, 3),
            "total_s": round(clock() - started, 3),
        },
    }
    # Through JSON and back: the caller gets exactly what a reader of the file will get
    # (lists, not tuples), and a NaN anywhere stops the run here instead of in the file.
    return json.loads(json.dumps(result, allow_nan=False))


def write_result(result: dict, path: Path | str) -> Path:
    """Write a result as JSON. `allow_nan=False` makes a stray NaN an error instead of a file
    that other JSON readers refuse."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")
    return path
