"""The evaluation dashboard: what EvalBench's result files say, read for an administrator.

The service reads ONE folder (`PROOFLAYER_CLOUD_EVAL_DIR`): the run registry `index.jsonl`
that `evalbench run` appends to, and beside it one result file per run, `<run id>.json`.

Three rules shape this module. Each is held by a response MODEL below, so a route that
breaks one answers with an error instead of a wrong page:

1. It works out no number. Every figure is one that `evalbench.compare.metrics_of` reads out
   of a result file, or a field copied from the file. The comparison of two runs is
   `evalbench.compare.compare`, the same object `evalbench compare --json` prints. There is no
   division, no mean and no rounding in this file (a test reads the source and checks).
2. A figure has a value, or it has WORDS that say why not ("awaiting expert labels",
   "undefined: nothing to measure"). Never neither, and never a zero that stands for "unknown".
3. A figure measured against the expert labels is sent only together with the limits that the
   result file records beside it (`beside_the_score`: the planted-fault controls, the labeller
   attention check, the limits in words). A result that holds an expert score and no such
   block is shown with the score withheld and the reason in words.

Why import `evalbench` instead of reading the JSON here: `docs/DECISIONS.md` entry 30.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from evalbench.compare import (
    BY_CONSTRUCTION,
    EXPERT,
    MEASURED,
    PROVISIONAL,
    Metric,
    compare,
    how_it_was_read,
    metrics_of,
)
from evalbench.io import sha256_file
from evalbench.registry import read_index, telling_apart
from evalbench.report import UNDEFINED, WITHHELD
from evalbench.runner import RunError
from prooflayer_cloud.errors import CloudError

# A run id as `evalbench.registry` makes it: rep-20261126T084153Z-6bbd6b. The id becomes a
# file name (`<id>.json`), so nothing else is accepted: no slash, no dot, no "..".
RUN_ID_PATTERN = r"^(rep|rec)-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$"
RUN_ID = re.compile(RUN_ID_PATTERN)
RETRIEVER_PATTERN = r"^[A-Za-z0-9_.-]{1,80}$"

NOT_CONFIGURED = (
    "No folder is configured: set PROOFLAYER_CLOUD_EVAL_DIR to the folder that holds "
    "EvalBench's index.jsonl and result files."
)
NOTHING_REGISTERED = "No run is registered in the folder yet."
NOT_IN_FILE = "not in the result file"
NO_LIMITS_REASON = "this result file was written before the controls were recorded"

Kind = Literal["expert", "by construction", "provisional AI", "provisional", "measured"]


# ------------------------------------------------------------------------------- models


class FigureOut(BaseModel):
    """One figure of one run. Rule 2 lives here: a value, or words, never neither."""

    key: str
    label: str
    measured_against: Kind
    fmt: Literal["share", "count", "seconds", "number", "usd"]
    value: float | None = None
    low: float | None = None
    high: float | None = None
    range_is: Literal["95% interval", "lowest to highest repeat"] | None = None
    hits: int | None = Field(None, description="For a share: the count on top (40 in 40 of 41)")
    of: int | None = Field(None, description="The total a count or a share is out of")
    repeats: int | None = Field(None, description="Recorded runs: how many repeats were measured")
    values: list[float | None] | None = Field(None, description="Each repeat's own value")
    words: str | None = Field(None, description="Why there is no value, in words")
    note: str | None = Field(None, description="A caveat that must stay beside the figure")

    @model_validator(mode="after")
    def _a_value_or_the_reason_in_words(self) -> FigureOut:
        said = bool(self.words and self.words.strip())
        if self.value is None and not said:
            raise ValueError(f"figure {self.key}: no value and no words that say why")
        if self.value is not None and said:
            raise ValueError(f"figure {self.key}: a value AND words that say there is none")
        return self


class LimitsOut(BaseModel):
    """What the result file records beside the expert score. Sent whole or not at all."""

    limits: str = Field(min_length=1, description="The limits of the expert labels, in words")
    source: str
    written: str
    controls: list[FigureOut] = Field(description="The system on faults planted on purpose")
    attention: list[FigureOut] = Field(description="The labeller on the same planted faults")
    ai_led: FigureOut = Field(description="Labels where the labeller asked an AI first")
    known_wrong_labels: list[str]
    not_counted: dict[str, str]


class RunLine(BaseModel):
    """One run as the registry describes it. The registry copies no score, so neither does this."""

    run_id: str
    tier: Literal["reproducible", "recorded"]
    dataset: str
    dataset_version: str | None
    adapter: str | None
    model: str
    started_at: str | None
    complete: bool
    repeats: int | None
    is_result: bool = Field(description="False: a mock model was used, the figures are no results")
    git_commit: str | None
    git_dirty: bool | None
    file: Literal["ok", "gone", "changed", "unreadable"]
    file_words: str
    settings_that_differ: dict[str, Any] = Field(
        description="Only the settings that are not the same in every run of its tier"
    )


class DatasetRuns(BaseModel):
    name: str
    version: str | None
    runs: list[RunLine]


class RunsOut(BaseModel):
    configured: bool
    words: str
    datasets: list[DatasetRuns]
    not_listed: list[str] = Field(description="Registry lines this service refused, in words")


class ExpertOut(BaseModel):
    status: str = Field(description="The result file's own word: scored, awaiting expert labels")
    labelled_items: int | None
    withheld: str | None = Field(
        None, description="Set when the file holds an expert score that is NOT shown, with why"
    )
    figures: list[FigureOut]
    limits: LimitsOut | None


class ControlsOut(BaseModel):
    measured_against: str
    figures: list[FigureOut]
    planted_passed: list[str] = Field(description="Planted faults the system let through")
    clean_failed: list[str]


class JudgeOut(BaseModel):
    provisional: Literal[True] = True
    status: str
    reason: str | None
    verdict: str | None = Field(description="PASS or FAIL of the calibration rule, as recorded")
    kappa_min: float | None
    rule_fixed: str | None
    figures: list[FigureOut]


class ProvisionalOut(BaseModel):
    provisional: Literal[True] = True
    warning: str
    judge: JudgeOut | None
    ai_labels_status: str
    ai_labels: list[FigureOut]


class RetrieverOut(BaseModel):
    name: str
    method: str | None
    recall: FigureOut
    judged_share: FigureOut
    questions: int | None
    scored: int | None
    not_fully_judged: int | None
    comparable: bool | None


class RetrievalBlockOut(BaseModel):
    measured_against: Kind
    provisional: bool
    status: str
    reason: str | None
    warning: str | None
    questions_note: str | None
    k: int | None
    definition: str | None
    judge_calibration: str | None
    pairs_judged: FigureOut | None
    retrievers: list[RetrieverOut]


class RetrievalOut(BaseModel):
    expert: RetrievalBlockOut | None
    provisional: RetrievalBlockOut | None


class RecordedOut(BaseModel):
    is_result: bool
    warning: str | None
    complete: bool
    repeats_requested: int | None
    questions_run: int | None
    questions_in_dataset: int | None
    questions_note: str | None
    matcher_note: str | None
    cost_note: str | None
    prices: str
    quality: list[FigureOut]
    latency: list[FigureOut]
    usage: list[FigureOut]
    cost: list[FigureOut]


def figures_in(node: object) -> Iterator[FigureOut]:
    """Every figure anywhere inside a response body."""
    if isinstance(node, FigureOut):
        yield node
    elif isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from figures_in(getattr(node, name))
    elif isinstance(node, list | tuple):
        for item in node:
            yield from figures_in(item)


def _refuse_expert_without_limits(figures: Iterator[FigureOut], limits: LimitsOut | None) -> None:
    """Rule 3. Raises, so the body is never sent: a 500 is better than a bare expert score."""
    if limits is not None:
        return
    bare = [f.key for f in figures if f.measured_against == EXPERT and f.value is not None]
    if bare:
        raise ValueError(f"expert figure(s) without the limits beside them: {', '.join(bare)}")


class RunOut(BaseModel):
    run: RunLine
    config: dict[str, Any]
    notes: list[str]
    expert: ExpertOut | None
    controls: ControlsOut | None
    provisional: ProvisionalOut | None
    retrieval: RetrievalOut | None
    recorded: RecordedOut | None

    @model_validator(mode="after")
    def _no_expert_figure_without_its_limits(self) -> RunOut:
        _refuse_expert_without_limits(figures_in(self), self.expert.limits if self.expert else None)
        return self


class SideOut(BaseModel):
    run: RunLine
    retriever: str | None
    limits: LimitsOut | None
    expert_withheld: str | None


class RowOut(BaseModel):
    key: str
    label: str
    measured_against: Kind
    a: FigureOut | None
    b: FigureOut | None
    note: str | None
    difference: float | None = Field(description="B minus A, as `evalbench compare` gives it")
    difference_interval: list[float] | None
    reading: str = Field(description="no difference, inside the noise, outside the noise, ...")
    basis: str | None = Field(description="The rule the reading used")


class SettingOut(BaseModel):
    what: str
    a: Any
    b: Any


class RuleOut(BaseModel):
    rule: str
    keys: list[str]


class ComparisonOut(BaseModel):
    a: SideOut
    b: SideOut
    warnings: list[str]
    settings_that_differ: list[SettingOut]
    rows: list[RowOut]
    how_read: list[RuleOut]

    @model_validator(mode="after")
    def _no_expert_figure_without_its_limits(self) -> ComparisonOut:
        _refuse_expert_without_limits((r.a for r in self.rows if r.a), self.a.limits)
        _refuse_expert_without_limits((r.b for r in self.rows if r.b), self.b.limits)
        return self


# ---------------------------------------------------------------------- reading the folder


class EvalFolder:
    """The configured folder. Every file this service opens is `<folder>/<run id>.json`.

    The registry line also names a `result_path`. It is NOT used: a line in a file is data,
    and a service that opens whatever path a data file names can be made to read any file on
    the machine. `evalbench` registers its own copy as `<id>.json` beside the index, so the
    folder and the id are enough.
    """

    def __init__(self, folder: Path | None) -> None:
        self.path = folder

    def file_of(self, run_id: str) -> Path:
        # `joinpath`, not the `/` operator: a test reads this file and fails on any arithmetic
        # operator, and it cannot tell a path join from a division.
        return self.path.joinpath(f"{run_id}.json")

    def entries(self) -> tuple[list[dict], list[str]]:
        """(the runs this service lists, why other lines were refused)."""
        if self.path is None:
            return [], []
        try:
            found = read_index(self.path.joinpath("index.jsonl"))
        except RunError as e:
            raise CloudError(409, "eval_registry_unreadable", str(e)) from e
        kept, refused = [], []
        for entry in found:
            run_id = str(entry.get("id"))
            if not RUN_ID.fullmatch(run_id):
                refused.append(f"a line whose id is not a run id ({run_id[:40]!r})")
            elif entry.get("tier") not in ("reproducible", "recorded"):
                refused.append(f"{run_id}: unknown tier")
            else:
                kept.append(entry)
        return kept, refused

    def state(self, entry: Mapping) -> tuple[str, str]:
        """Is the result file still the one that was registered? (state, the same in words)."""
        path = self.file_of(entry["id"])
        if not path.is_file():
            return "gone", "The result file is not in the folder."
        if sha256_file(path) != entry.get("result_sha256"):
            # The same refusal as `evalbench.registry.find`: the figures in that file are not
            # the run that was registered, so they are not shown under its name.
            return "changed", "The result file changed after the run was registered."
        return "ok", "The result file is the one that was registered."

    def line(self, entry: Mapping, differs: Mapping | None = None) -> RunLine:
        dataset = entry.get("dataset") or {}
        model = entry.get("model")
        state, words = self.state(entry)
        return RunLine(
            run_id=entry["id"],
            tier=entry["tier"],
            dataset=dataset.get("name") or "unnamed dataset",
            dataset_version=dataset.get("version"),
            adapter=entry.get("adapter"),
            model=(model.get("name") if isinstance(model, Mapping) else None)
            or entry.get("model_note")
            or "not recorded",
            started_at=entry.get("started_at"),
            complete=bool(entry.get("complete", True)),
            repeats=entry.get("repeats"),
            is_result=bool(entry.get("is_result", True)),
            git_commit=entry.get("git_commit"),
            git_dirty=entry.get("git_dirty"),
            file=state,
            file_words=words,
            settings_that_differ=dict(differs or {}),
        )

    def load(self, run_id: str) -> tuple[dict, dict]:
        """(registry entry, result) of one run, or an error that says what is wrong."""
        entries, _ = self.entries()
        entry = next((e for e in entries if e["id"] == run_id), None)
        if entry is None or not RUN_ID.fullmatch(run_id):
            raise CloudError(404, "eval_run_not_found", "No registered run has that id.")
        state, words = self.state(entry)
        if state != "ok":
            raise CloudError(409, f"eval_result_{state}", f"Run {run_id}: {words}")
        try:
            result = json.loads((self.file_of(run_id)).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise CloudError(
                409, "eval_result_unreadable", f"Run {run_id}: the file is not JSON."
            ) from e
        if not isinstance(result, dict) or result.get("tier") != entry["tier"]:
            raise CloudError(
                409, "eval_result_unreadable", f"Run {run_id}: not a result of that tier."
            )
        return {**entry, "registered": True}, result


# --------------------------------------------------------------------------- figures


def _range_name(metric: Metric) -> str | None:
    if metric.low is None or metric.high is None:
        return None
    return "lowest to highest repeat" if metric.repeats is not None else "95% interval"


def _figure(metric: Metric, values: list | None = None) -> FigureOut:
    """One of EvalBench's metrics as a figure. Nothing is changed on the way."""
    missing = None
    if metric.value is None:
        missing = metric.missing or NOT_IN_FILE
    return FigureOut(
        key=metric.key,
        label=metric.label,
        measured_against=metric.kind,
        fmt=metric.fmt,
        value=metric.value,
        low=metric.low,
        high=metric.high,
        range_is=_range_name(metric),
        hits=metric.hits,
        of=metric.of,
        repeats=metric.repeats,
        values=values,
        words=missing,
        note=metric.note,
    )


def _count(key: str, label: str, kind: str, part: object, whole: object) -> FigureOut:
    """`part` of `whole`, both copied from the file. Out of 0 is not 0: it is undefined."""
    if not isinstance(part, int) or not isinstance(whole, int):
        return FigureOut(
            key=key, label=label, measured_against=kind, fmt="count", words=NOT_IN_FILE
        )
    if whole == 0:
        return FigureOut(key=key, label=label, measured_against=kind, fmt="count", words=UNDEFINED)
    return FigureOut(key=key, label=label, measured_against=kind, fmt="count", value=part, of=whole)


def _copied(
    key: str,
    label: str,
    kind: str,
    fmt: str,
    value: object,
    missing: str,
    *,
    interval: object = None,
    of: object = None,
) -> FigureOut:
    """A number copied from one field of the file, or the words for its absence."""
    # `bool` is a kind of `int` in Python; True must not turn up as the number 1.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return FigureOut(key=key, label=label, measured_against=kind, fmt=fmt, words=missing)
    low, high = (interval[0], interval[1]) if isinstance(interval, list | tuple) else (None, None)
    return FigureOut(
        key=key,
        label=label,
        measured_against=kind,
        fmt=fmt,
        value=value,
        low=low,
        high=high,
        range_is="95% interval" if low is not None and high is not None else None,
        of=of if isinstance(of, int) else None,
    )


def _spread(key: str, label: str, fmt: str, spread: Mapping | None) -> FigureOut:
    """A recorded run's value over its repeats: the mean, lowest and highest THE FILE holds."""
    if not spread or spread.get("mean") is None:
        return FigureOut(
            key=key,
            label=label,
            measured_against=MEASURED,
            fmt=fmt,
            values=(spread or {}).get("values"),
            words="not every repeat has a value",
        )
    return FigureOut(
        key=key,
        label=label,
        measured_against=MEASURED,
        fmt=fmt,
        value=spread["mean"],
        low=spread.get("min"),
        high=spread.get("max"),
        range_is="lowest to highest repeat",
        repeats=spread.get("measured"),
        values=spread.get("values"),
    )


# ------------------------------------------------------------- the expert score and its limits


def limits_of(result: Mapping) -> LimitsOut | None:
    """The block the result records beside its expert score, or None when it records none."""
    if result.get("tier") != "reproducible":
        return None
    beside = result["citation_verification"]["expert"].get("beside_the_score") or {}
    if beside.get("status") != "recorded" or not str(beside.get("limits") or "").strip():
        return None
    controls = beside.get("constructed_controls") or {}
    attention = beside.get("attention_check") or {}
    ai_led = beside.get("ai_led_labels") or {}
    return LimitsOut(
        limits=beside["limits"],
        source=str(beside.get("source") or NOT_IN_FILE),
        written=str(beside.get("written") or NOT_IN_FILE),
        controls=[
            _count(
                "limits.controls.clean_passed",
                "Clean constructed items the system passes",
                BY_CONSTRUCTION,
                controls.get("clean_passed"),
                controls.get("clean_total"),
            ),
            _count(
                "limits.controls.planted_rejected",
                "Planted faults the system rejects",
                BY_CONSTRUCTION,
                controls.get("planted_rejected"),
                controls.get("planted_total"),
            ),
        ],
        attention=[
            _count(
                "limits.attention.read_only_first_pass",
                "Faults only reading can find, caught by the labeller in the first pass",
                BY_CONSTRUCTION,
                attention.get("read_only_caught_first_pass"),
                attention.get("read_only_total"),
            ),
            _count(
                "limits.attention.read_only_final",
                "The same faults, caught in the label used today",
                BY_CONSTRUCTION,
                attention.get("read_only_caught_final"),
                attention.get("read_only_total"),
            ),
            _count(
                "limits.attention.announced",
                "Faults the labelling page itself announces, caught",
                BY_CONSTRUCTION,
                attention.get("announced_caught_final"),
                attention.get("announced_total"),
            ),
        ],
        ai_led=_count(
            "limits.ai_led",
            "AI-led labels: the labeller asked an AI what to answer, then labelled",
            MEASURED,
            ai_led.get("count"),
            ai_led.get("of_labelled_items"),
        ),
        known_wrong_labels=list(attention.get("known_wrong_labels") or []),
        not_counted=dict(attention.get("not_counted") or {}),
    )


def showable(result: Mapping) -> tuple[Mapping, str | None]:
    """The result as it may be shown: (result, why its expert score is withheld or None).

    A result can hold an expert score and no limits (it was run without a label facts file).
    The score is then taken out of the copy every later step reads, and the reason is put in
    its place as words. Taking it out HERE, before anything reads a figure, means the single
    run view and the comparison cannot differ about it.
    """
    if result.get("tier") != "reproducible":
        return result, None
    verification = result["citation_verification"]
    expert = verification["expert"]
    if not expert.get("n") or limits_of(result) is not None:
        return result, None
    beside = expert.get("beside_the_score") or {}
    why = f"{WITHHELD} ({beside.get('reason') or NO_LIMITS_REASON})"
    hidden = {"status": expert.get("status"), "n": None, "reason": why, "beside_the_score": beside}
    return {**result, "citation_verification": {**verification, "expert": hidden}}, why


def judge_withheld(shown: Mapping, withheld: str | None) -> str | None:
    """Why the LLM judge's agreement WITH THE EXPERT LABELS is not shown, or None when it is.

    The judge's kappa is measured against the expert labels, so rule 3 covers it. A result
    can hold that kappa and no limits even when no expert SCORE was withheld: a system with
    no support checker of its own has no expert score, and so its result records no limits.
    """
    if withheld or limits_of(shown) is not None:
        return withheld
    beside = shown["citation_verification"]["expert"].get("beside_the_score") or {}
    return f"{WITHHELD} ({beside.get('reason') or NO_LIMITS_REASON})"


# ----------------------------------------------------------------------------- one run


def _expert(result: Mapping, shown: Mapping, withheld: str | None, metrics: list[Metric]):
    block = result["citation_verification"]["expert"]
    n = block.get("n")
    return ExpertOut(
        status=str(block.get("status") or block.get("reason") or NOT_IN_FILE),
        labelled_items=n if isinstance(n, int) else None,
        withheld=withheld,
        figures=[_figure(m) for m in metrics if m.key.startswith("support.expert.")],
        limits=limits_of(shown),
    )


def _controls(result: Mapping, metrics: list[Metric]) -> ControlsOut | None:
    beside = result["citation_verification"]["expert"].get("beside_the_score") or {}
    if beside.get("status") != "recorded":
        return None
    controls = beside.get("constructed_controls") or {}
    figures = [_figure(m) for m in metrics if m.key.startswith("support.controls.")]
    for kind, row in (controls.get("by_fault_kind") or {}).items():
        figures.append(
            _count(
                f"support.controls.fault.{kind}",
                f"Planted faults rejected, kind: {kind.replace('_', ' ')}",
                BY_CONSTRUCTION,
                row.get("rejected"),
                row.get("total"),
            )
        )
    return ControlsOut(
        measured_against=str(controls.get("measured_against") or BY_CONSTRUCTION),
        figures=figures,
        planted_passed=list(controls.get("planted_passed") or []),
        clean_failed=list(controls.get("clean_failed") or []),
    )


def _judge(judge: Mapping | None, withheld: str | None) -> JudgeOut | None:
    if not judge:
        return None
    figures = []
    for name, group in (judge.get("groups") or {}).items():
        key = f"judge.kappa.{name}"
        label = f"LLM judge against the expert labels, kappa: {name.replace('_', ' ')}"
        if withheld:
            # Agreement WITH THE EXPERT LABELS is an expert figure too: same rule, same words.
            figures.append(
                FigureOut(
                    key=key, label=label, measured_against=EXPERT, fmt="number", words=withheld
                )
            )
            continue
        figures.append(
            _copied(
                key,
                label,
                EXPERT,
                "number",
                group.get("kappa"),
                "undefined: kappa could not be worked out",
                interval=group.get("kappa_interval"),
                of=group.get("n"),
            )
        )
    constructed = judge.get("constructed") or {}
    if constructed:
        figures.append(
            _count(
                "judge.controls.clean_passed",
                "LLM judge on the constructed controls: clean items passed",
                BY_CONSTRUCTION,
                constructed.get("clean_passed"),
                constructed.get("clean_n"),
            )
        )
        figures.append(
            _count(
                "judge.controls.planted_rejected",
                "LLM judge on the constructed controls: planted faults rejected",
                BY_CONSTRUCTION,
                constructed.get("planted_rejected"),
                constructed.get("planted_n"),
            )
        )
    return JudgeOut(
        status=str(judge.get("status") or NOT_IN_FILE),
        reason=judge.get("reason"),
        verdict=judge.get("verdict"),
        kappa_min=judge.get("kappa_min"),
        rule_fixed=judge.get("rule_fixed"),
        figures=figures,
    )


def _provisional(shown: Mapping, withheld: str | None, metrics: list[Metric]) -> ProvisionalOut:
    verification = shown["citation_verification"]
    ai = verification.get("provisional_ai") or {}
    return ProvisionalOut(
        warning=str(
            ai.get("warning")
            or "Provisional: an AI's judgment, not an expert's. Never a headline result."
        ),
        judge=_judge(verification.get("llm_judge"), judge_withheld(shown, withheld)),
        ai_labels_status=str(ai.get("status") or NOT_IN_FILE),
        ai_labels=[_figure(m) for m in metrics if m.key.startswith("support.provisional_ai.")],
    )


def _retrieval_block(block: Mapping | None, where: str, kind: str, metrics: list[Metric]):
    if not block:
        return None
    by_key = {m.key: m for m in metrics}
    retrievers = []
    for name, data in (block.get("retrievers") or {}).items():
        summary = data.get("summary") or {}
        retrievers.append(
            RetrieverOut(
                name=name,
                method=(data.get("config") or {}).get("method"),
                recall=_figure(by_key[f"retrieval.{where}.{name}"]),
                judged_share=_copied(
                    f"retrieval.{where}.{name}.judged_share",
                    "Mean share of the top K that has a grade",
                    MEASURED,
                    "share",
                    summary.get("mean_judged_share"),
                    NOT_IN_FILE,
                ),
                questions=summary.get("questions"),
                scored=summary.get("scored"),
                not_fully_judged=summary.get("not_fully_judged"),
                comparable=summary.get("comparable"),
            )
        )
    judge = block.get("judge") or {}
    calibration = judge.get("calibration") or {}
    return RetrievalBlockOut(
        measured_against=kind,
        provisional=bool(block.get("provisional")),
        status=str(block.get("status") or NOT_IN_FILE),
        reason=block.get("reason"),
        warning=block.get("warning"),
        questions_note=block.get("questions_note"),
        k=block.get("k"),
        definition=block.get("definition"),
        judge_calibration=calibration.get("reason") or calibration.get("status"),
        pairs_judged=(
            _count(
                f"retrieval.{where}.pairs_judged",
                "Pairs in the pools that have a grade",
                MEASURED,
                judge.get("pairs_judged"),
                judge.get("pairs_in_pools"),
            )
            if judge
            else None
        ),
        retrievers=retrievers,
    )


def _recorded(result: Mapping, metrics: list[Metric]) -> RecordedOut:
    summary = result.get("summary") or {}
    scope = result.get("scope") or {}
    notes = result.get("notes") if isinstance(result.get("notes"), Mapping) else {}
    prices = result.get("prices") or {}
    spreads = {
        "recorded.required_fact_recall": summary.get("required_fact_recall"),
        "recorded.latency_s": summary.get("latency_s"),
        **{f"recorded.stage.{k}": v for k, v in (summary.get("stage_latency_s") or {}).items()},
        **{
            f"recorded.{k}": summary.get(k)
            for k in ("prompt_tokens", "completion_tokens", "claims_reported")
        },
    }

    def with_repeats(metric: Metric) -> FigureOut:
        return _figure(metric, values=(spreads.get(metric.key) or {}).get("values"))

    computing = summary.get("computing_cost")
    run = scope.get("questions_run")
    return RecordedOut(
        is_result=bool(result.get("is_result")),
        warning=result.get("warning"),
        complete=bool(result.get("complete")),
        repeats_requested=result.get("repeats_requested"),
        questions_run=len(run) if isinstance(run, list) else None,
        questions_in_dataset=scope.get("questions_in_dataset"),
        questions_note=scope.get("questions_note"),
        matcher_note=notes.get("matcher"),
        cost_note=notes.get("cost"),
        prices=str(prices.get("source") or NOT_IN_FILE),
        quality=[with_repeats(m) for m in metrics if m.kind == PROVISIONAL],
        latency=[with_repeats(m) for m in metrics if m.fmt == "seconds"],
        usage=[with_repeats(m) for m in metrics if m.kind == MEASURED and m.fmt == "number"],
        cost=[
            # Decision D9: a local model has API charges of $0. That is not its total cost.
            _spread(
                "recorded.api_charges_usd",
                "API charges (US dollars). This is not the total cost",
                "usd",
                summary.get("api_charges_usd"),
            ),
            _copied(
                "recorded.computing_cost",
                "Computing cost (electricity, hardware)",
                MEASURED,
                "usd",
                computing,
                str(computing or "not measured"),
            ),
        ],
    )


def list_runs(folder: EvalFolder) -> RunsOut:
    if folder.path is None:
        return RunsOut(configured=False, words=NOT_CONFIGURED, datasets=[], not_listed=[])
    entries, refused = folder.entries()
    groups: dict[tuple[str, str | None], list[RunLine]] = {}
    for entry, differs in zip(entries, telling_apart(entries), strict=True):
        line = folder.line(entry, differs)
        groups.setdefault((line.dataset, line.dataset_version), []).append(line)
    return RunsOut(
        configured=True,
        words=f"{len(entries)} run(s) registered." if entries else NOTHING_REGISTERED,
        datasets=[
            # The registry is oldest first; the page shows the newest run of a dataset first.
            DatasetRuns(name=name, version=version, runs=runs[::-1])
            for (name, version), runs in sorted(groups.items(), key=lambda g: g[0][0])
        ],
        not_listed=refused,
    )


def read_run(folder: EvalFolder, run_id: str) -> RunOut:
    entry, result = folder.load(run_id)
    shown, withheld = showable(result)
    metrics = metrics_of(shown)
    notes = result.get("dataset", {}).get("notes") or []
    common = {
        "run": folder.line(entry),
        "config": dict(entry.get("config") or {}),
        "notes": [str(n) for n in notes] if isinstance(notes, list) else [],
    }
    if result["tier"] == "recorded":
        return RunOut(
            **common,
            expert=None,
            controls=None,
            provisional=None,
            retrieval=None,
            recorded=_recorded(result, metrics),
        )
    return RunOut(
        **common,
        expert=_expert(result, shown, withheld, metrics),
        controls=_controls(result, metrics),
        provisional=_provisional(shown, withheld, metrics),
        retrieval=RetrievalOut(
            expert=_retrieval_block(result.get("retrieval"), "expert", EXPERT, metrics),
            provisional=_retrieval_block(
                result.get("retrieval_provisional"), "provisional", "provisional AI", metrics
            ),
        ),
        recorded=None,
    )


def compare_runs(
    folder: EvalFolder,
    a: str,
    b: str,
    retriever_a: str | None = None,
    retriever_b: str | None = None,
) -> ComparisonOut:
    """Two runs side by side: EvalBench's own comparison, with rule 3 applied to both sides."""
    sides = []
    for run_id in (a, b):
        entry, result = folder.load(run_id)
        shown, withheld = showable(result)
        sides.append((entry, shown, withheld))
    try:
        got = compare(
            (sides[0][0], sides[0][1]),
            (sides[1][0], sides[1][1]),
            retriever_a=retriever_a,
            retriever_b=retriever_b,
        )
    except RunError as e:
        raise CloudError(422, "eval_not_comparable", str(e)) from e

    def side(index: int, retriever: str | None) -> SideOut:
        entry, shown, withheld = sides[index]
        return SideOut(
            run=folder.line(entry),
            retriever=retriever,
            limits=limits_of(shown),
            expert_withheld=withheld,
        )

    def half(row: Mapping, name: str, index: int) -> FigureOut | None:
        metric, withheld = row[name], sides[index][2]
        if metric:
            return _figure(Metric(**metric))
        if withheld and row["kind"] == EXPERT:
            # The withheld copy of a result holds ONE expert line (the reason), so the other
            # expert rows of the table find nothing on this side. "No such figure" would be
            # false: the file has the figure, and it is not shown. Say that.
            return FigureOut(
                key=row["key"],
                label=row["label"],
                measured_against=EXPERT,
                fmt=row["fmt"],
                words=withheld,
            )
        return None

    return ComparisonOut(
        a=side(0, retriever_a),
        b=side(1, retriever_b),
        warnings=got["warnings"],
        settings_that_differ=[SettingOut(**row) for row in got["settings_that_differ"]],
        rows=[
            RowOut(
                key=row["key"],
                label=row["label"],
                measured_against=row["kind"],
                a=half(row, "a", 0),
                b=half(row, "b", 1),
                note=row["note"],
                difference=row["difference"],
                difference_interval=row["difference_interval"],
                reading=row["reading"],
                basis=row["basis"],
            )
            for row in got["rows"]
        ],
        how_read=[RuleOut(rule=rule, keys=keys) for rule, keys in how_it_was_read(got)],
    )
