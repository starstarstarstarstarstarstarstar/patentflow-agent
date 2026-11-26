"""Two runs side by side: what changed, and is the change bigger than the noise?

    evalbench compare RUN_A RUN_B
    evalbench compare RUN@keyword_question RUN@vector_search     two retrievers of one run

A comparison is built from two result files and nothing else. Every row says what the figure
was measured against (`expert`, `by construction`, `provisional AI`, `measured`), shows the
figure of each run with its interval, and gives a READING of the difference. The reading is
the point of this module: two numbers that differ are not yet two systems that differ.

What "noise" means depends on the figure, and each row names the rule it used:

1. Per-question values on both sides (two retrievers on the same questions): the difference
   is taken question by question, and a bootstrap over the questions gives its 95% interval.
   Inside the noise = the interval contains 0. This is the sharpest of the three rules,
   because a hard question is hard for both sides and cancels out.
2. Recorded runs (a model, repeated): inside the noise = the ranges of the repeats overlap.
   With 3 repeats a side, ranges that do NOT overlap still happen by chance 1 time in 10 when
   nothing changed (of the 20 ways to deal 6 values into two hands of 3, 2 put all the high
   ones in one hand). So "outside the noise of 3 repeats" is a hint, not a proof.
3. Reproducible figures (no model: same input, same output, so no run-to-run noise at all):
   the noise is the choice of items.
   a. Both runs judged the same items and the result says item by item whether the verdict
      equals the label: only the items where exactly one run agrees count, and the exact
      McNemar test says how likely so uneven a split is by chance. Outside the noise = under
      0.05. Five items better and none worse is 0.0625: still inside.
   b. Otherwise: inside the noise = the two 95% intervals overlap. This rule is cautious:
      it can call a real difference noise; it will rarely call noise a difference.

An exact count on fixed items (planted faults rejected: 18 of 20) has no interval. A change
there is real for those items and says little beyond them; the reading says "changed".

Nothing here turns a provisional figure into a result: the kind travels with every row.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass

from evalbench.metrics import mcnemar_exact
from evalbench.runner import RunError, _mean_interval

COMPARISON_SCHEMA = "evalbench.comparison/1"

EXPERT = "expert"
BY_CONSTRUCTION = "by construction"
PROVISIONAL_AI = "provisional AI"
PROVISIONAL = "provisional"
MEASURED = "measured"

SAME = "no difference"
INSIDE = "inside the noise"
OUTSIDE = "outside the noise"
CHANGED = "changed"
UNKNOWN = "noise not measured"
NOT_COMPARABLE = "not comparable"

RULE_PAIRED = (
    "difference per question, 95% bootstrap interval over the questions; inside the noise = "
    "the interval contains 0"
)
RULE_REPEATS = (
    "ranges of the repeats; with 3 repeats a side, ranges that do not overlap happen by chance "
    "1 time in 10 when nothing changed"
)
RULE_INTERVALS = (
    "the two 95% intervals overlap or not; both runs score the same items, so this is a "
    "cautious reading that can call a real difference noise"
)
RULE_ITEMS = (
    "the same items, item by item: only the items where exactly one run agrees with the "
    "label count (exact McNemar test); outside the noise = p under 0.05"
)
P_MAX = 0.05
RULE_COUNT = (
    "an exact count on fixed items: real for those items, no interval, says little beyond them"
)
MIN_REPEATS = 2  # under two repeats a run has no range, so its noise is unknown


@dataclass(frozen=True)
class Metric:
    """One figure of one run, with what is needed to compare it."""

    key: str  # the same key in two runs = the same measure
    label: str
    kind: str  # what it was measured against
    fmt: str  # "share", "count", "seconds" or "number": how to print it
    value: float | None = None
    low: float | None = None  # the interval, or the lowest repeat
    high: float | None = None
    hits: int | None = None  # for a share: the count on top (40 in "40 of 41")
    of: int | None = None  # for a count or a share: the total it is out of
    repeats: int | None = None  # recorded runs: how many repeats the range covers
    per_question: dict[str, float | None] | None = None
    per_item: dict[str, bool] | None = None  # item id -> does the verdict equal the label
    missing: str | None = None  # why there is no value, in the result's own words
    note: str | None = None  # a caveat that must stay beside the figure


def _pair(interval: Sequence[float] | None) -> tuple[float | None, float | None]:
    return (interval[0], interval[1]) if interval else (None, None)


def _support_metrics(result: Mapping) -> list[Metric]:
    cv = result["citation_verification"]
    out: list[Metric] = []
    expert = cv["expert"]
    if expert.get("n"):
        # The counts ("40 of 41") go into the Metric, not into the label: the label of a row
        # is shared by both runs, and the two runs have different counts.
        matrix = expert.get("confusion_matrix") or {}
        low, high = _pair(expert.get("accuracy_interval"))
        out.append(
            Metric(
                "support.expert.accuracy",
                "Support verdicts: accuracy against expert labels",
                EXPERT,
                "share",
                expert["accuracy"],
                low,
                high,
                hits=sum(matrix[label][label] for label in matrix),
                of=expert["n"],
                per_item=expert.get("agrees_per_item"),
            )
        )
        gate = expert.get("supported_gate") or {}
        for name, text, total, empty in (
            (
                "precision",
                "of the items it calls supported, how many the expert does",
                "predicted",
                "undefined: the system calls no item supported",
            ),
            (
                "recall",
                "of the items the expert calls supported, how many it lets through",
                "support",
                "undefined: the expert calls no item supported",
            ),
        ):
            low, high = _pair(gate.get(f"{name}_interval"))
            out.append(
                Metric(
                    f"support.expert.supported_{name}",
                    f"Support verdicts, 'supported' {name}: {text}",
                    EXPERT,
                    "share",
                    gate.get(name),
                    low,
                    high,
                    hits=gate.get("correct"),
                    of=gate.get(total),
                    missing=None if gate.get(name) is not None else empty,
                )
            )
    else:
        out.append(
            Metric(
                "support.expert.accuracy",
                "Support verdicts: accuracy against expert labels",
                EXPERT,
                "share",
                missing=expert.get("reason") or expert.get("status") or "no expert label",
            )
        )
    beside = expert.get("beside_the_score") or {}
    if beside.get("status") == "recorded":
        c = beside["constructed_controls"]
        out.append(
            Metric(
                "support.controls.clean_passed",
                "Constructed controls: clean items passed",
                BY_CONSTRUCTION,
                "count",
                c["clean_passed"],
                of=c["clean_total"],
            )
        )
        out.append(
            Metric(
                "support.controls.planted_rejected",
                "Constructed controls: planted faults rejected",
                BY_CONSTRUCTION,
                "count",
                c["planted_rejected"],
                of=c["planted_total"],
            )
        )
    prov = cv.get("provisional_ai") or {}
    if prov.get("n"):
        prov_matrix = prov.get("confusion_matrix") or {}
        low, high = _pair(prov.get("accuracy_interval"))
        out.append(
            Metric(
                "support.provisional_ai.accuracy",
                "Support verdicts: accuracy against AI-written labels",
                PROVISIONAL_AI,
                "share",
                prov["accuracy"],
                low,
                high,
                hits=sum(prov_matrix[label][label] for label in prov_matrix),
                of=prov["n"],
                per_item=prov.get("agrees_per_item"),
                note="a change detector only, never a result",
            )
        )
    return out


def _retrieval_metrics(result: Mapping, retriever: str | None) -> list[Metric]:
    """Mean pooled Recall@K per retriever, once against expert grades and once against the AI
    judge's. With `retriever` given, only that one, under a key without its name, so that two
    retrievers land on the same row."""
    out: list[Metric] = []
    blocks = (
        ("expert", EXPERT, result.get("retrieval") or {}),
        ("provisional", PROVISIONAL_AI, result.get("retrieval_provisional") or {}),
    )
    for where, kind, block in blocks:
        retrievers = block.get("retrievers") or {}
        if retriever is not None and retrievers and retriever not in retrievers:
            raise RunError(
                f"no retriever '{retriever}' in that run; it has: {', '.join(sorted(retrievers))}"
            )
        k = block.get("k")
        for name, data in retrievers.items():
            if retriever is not None and name != retriever:
                continue
            summary = data.get("summary") or {}
            mean = summary.get("mean_recall")
            low, high = _pair(summary.get("mean_recall_interval"))
            shown = "the chosen retriever" if retriever else name
            out.append(
                Metric(
                    f"retrieval.{where}.mean_recall" if retriever else f"retrieval.{where}.{name}",
                    f"Retrieval, {shown}: mean pooled Recall@{k} against {kind} grades",
                    kind,
                    "share",
                    mean,
                    low,
                    high,
                    per_question=(
                        {q["question_id"]: q.get("recall") for q in data.get("per_question") or []}
                        if mean is not None
                        else None
                    ),
                    missing=None if mean is not None else (block.get("status") or "not scored"),
                    note=block.get("questions_note"),
                )
            )
    return out


def _recorded_metrics(result: Mapping) -> list[Metric]:
    summary = result.get("summary") or {}
    note = (result.get("scope") or {}).get("questions_note")

    def spread(key: str, label: str, kind: str, fmt: str, s: Mapping | None, **more) -> Metric:
        if not s or s.get("mean") is None:
            return Metric(key, label, kind, fmt, missing="not every repeat has a value", **more)
        return Metric(
            key, label, kind, fmt, s["mean"], s["min"], s["max"], repeats=s["measured"], **more
        )

    recall = summary.get("required_fact_recall")
    if not result.get("is_result"):
        out = [
            Metric(
                "recorded.required_fact_recall",
                "Required facts matched (share)",
                PROVISIONAL,
                "share",
                missing="not shown: mock model",
            )
        ]
    else:
        out = [
            spread(
                "recorded.required_fact_recall",
                "Required facts matched (share; rule-based matcher nobody audited)",
                PROVISIONAL,
                "share",
                recall,
                note=note,
            )
        ]
    out.append(
        spread(
            "recorded.latency_s",
            "Time for all questions",
            MEASURED,
            "seconds",
            summary.get("latency_s"),
        )
    )
    for stage, s in (summary.get("stage_latency_s") or {}).items():
        out.append(
            spread(f"recorded.stage.{stage}", f"Time in stage {stage}", MEASURED, "seconds", s)
        )
    for key, label in (
        ("prompt_tokens", "Prompt tokens"),
        ("completion_tokens", "Completion tokens"),
        ("claims_reported", "Claims reported"),
    ):
        out.append(spread(f"recorded.{key}", label, MEASURED, "number", summary.get(key)))
    return out


def metrics_of(result: Mapping, retriever: str | None = None) -> list[Metric]:
    """Every figure of a result that can stand in a comparison."""
    if result["tier"] == "recorded":
        if retriever is not None:
            raise RunError("a recorded run has no retriever to choose: drop the '@name'")
        return _recorded_metrics(result)
    if retriever is not None:
        return _retrieval_metrics(result, retriever)
    return _support_metrics(result) + _retrieval_metrics(result, None)


# ---------------------------------------------------------------------------------------
# Reading one difference
# ---------------------------------------------------------------------------------------


def read_difference(a: Metric | None, b: Metric | None) -> dict:
    """The difference B - A of one measure, with a reading and the rule the reading used."""
    out: dict = {"difference": None, "difference_interval": None, "basis": None, "paired": None}
    if a is None or b is None or a.value is None or b.value is None:
        return {**out, "reading": NOT_COMPARABLE, "basis": "one side has no value"}
    out["difference"] = b.value - a.value

    # Rule 1: the same questions on both sides.
    if a.per_question and b.per_question:
        shared = [
            q
            for q in a.per_question
            if a.per_question[q] is not None and b.per_question.get(q) is not None
        ]
        if len(shared) >= 2:
            diffs = [b.per_question[q] - a.per_question[q] for q in shared]
            low, high = _mean_interval(diffs)
            out["difference"] = sum(diffs) / len(diffs)
            out["difference_interval"] = [low, high]
            out["basis"] = f"{RULE_PAIRED} ({len(shared)} questions)"
            if all(d == 0 for d in diffs):
                return {**out, "reading": SAME}
            return {**out, "reading": INSIDE if low <= 0 <= high else OUTSIDE}

    # Rule 2: repeats of a recorded run. Asked before "is it equal": two single runs that
    # happen to print the same number have not shown that nothing changed.
    if a.repeats is not None or b.repeats is not None:
        fewest = min(a.repeats or 0, b.repeats or 0)
        if fewest < MIN_REPEATS:
            return {
                **out,
                "reading": UNKNOWN,
                "basis": f"a side has {fewest} repeat(s): a range needs at least {MIN_REPEATS}",
            }
        overlap = a.low <= b.high and b.low <= a.high
        basis = f"{RULE_REPEATS} (A: {a.repeats} repeats, B: {b.repeats})"
        return {**out, "reading": INSIDE if overlap else OUTSIDE, "basis": basis}

    # Rule 3a: the same items judged by both runs. Asked before "is it equal": two runs can
    # have the same accuracy and be right on different items.
    if a.per_item and b.per_item and set(a.per_item) == set(b.per_item):
        only_a = sum(a.per_item[i] and not b.per_item[i] for i in a.per_item)
        only_b = sum(b.per_item[i] and not a.per_item[i] for i in a.per_item)
        p = mcnemar_exact(only_a, only_b)
        out["paired"] = {"only_a_right": only_a, "only_b_right": only_b, "p_value": p}
        out["basis"] = (
            f"{RULE_ITEMS} ({len(a.per_item)} items: only A agrees on {only_a}, only B on "
            f"{only_b}, p = {p:.3f})"
        )
        if only_a == only_b == 0:
            return {**out, "reading": SAME}
        return {**out, "reading": OUTSIDE if p < P_MAX else INSIDE}

    if a.value == b.value and a.of == b.of:
        return {**out, "reading": SAME, "basis": "the two figures are equal"}

    # Rule 3: two intervals over the same items.
    if None not in (a.low, a.high, b.low, b.high):
        overlap = a.low <= b.high and b.low <= a.high
        return {**out, "reading": INSIDE if overlap else OUTSIDE, "basis": RULE_INTERVALS}

    if a.fmt == "count" and b.fmt == "count":
        return {**out, "reading": CHANGED, "basis": RULE_COUNT}
    return {**out, "reading": UNKNOWN, "basis": "no interval and no repeats on one side"}


# ---------------------------------------------------------------------------------------
# The whole comparison
# ---------------------------------------------------------------------------------------


def _flat(node: object, prefix: str = "") -> dict[str, object]:
    if isinstance(node, Mapping):
        out: dict[str, object] = {}
        for key, value in node.items():
            out.update(_flat(value, f"{prefix}.{key}" if prefix else str(key)))
        return out
    return {prefix: node}


DESCRIBING = ("tier", "dataset", "adapter", "config", "model", "git_commit", "git_dirty")


def _settings_that_differ(a: Mapping, b: Mapping) -> list[dict]:
    """Every described fact of the two runs that is not the same: the answer to 'what was
    changed between these two?'. A comparison whose list is empty compared a run with itself."""
    fa = _flat({k: a.get(k) for k in DESCRIBING})
    fb = _flat({k: b.get(k) for k in DESCRIBING})
    return [
        {"what": key, "a": fa.get(key), "b": fb.get(key)}
        for key in sorted(set(fa) | set(fb))
        if fa.get(key) != fb.get(key)
    ]


def _warnings(a: Mapping, b: Mapping) -> list[str]:
    out = []
    if a["dataset"] != b["dataset"]:
        out.append(
            "NOT THE SAME DATASET FILES: the two runs scored different data, so a difference "
            "below can come from the data and not from the system."
        )
    if a["tier"] != b["tier"]:
        out.append("Different tiers: the two runs share no measure, or only a few.")
    for side, entry in (("A", a), ("B", b)):
        if not entry.get("complete", True):
            out.append(f"Run {side} is UNFINISHED: {entry.get('repeats')} repeat(s) on the disk.")
        if not entry.get("is_result", True):
            out.append(f"Run {side} used a mock model: its figures are not results.")
        if entry.get("git_dirty"):
            out.append(
                f"Run {side} ran on uncommitted code: its commit does not name the code that ran."
            )
    return out


def compare(
    a: tuple[Mapping, Mapping],
    b: tuple[Mapping, Mapping],
    *,
    retriever_a: str | None = None,
    retriever_b: str | None = None,
) -> dict:
    """`a` and `b` are (registry entry, result), as `evalbench.registry.find` returns them."""
    (entry_a, result_a), (entry_b, result_b) = a, b
    if (retriever_a is None) != (retriever_b is None):
        raise RunError("name a retriever on both sides (RUN@name RUN@name) or on neither")
    metrics_a = {m.key: m for m in metrics_of(result_a, retriever_a)}
    metrics_b = {m.key: m for m in metrics_of(result_b, retriever_b)}
    rows = []
    for key in [*metrics_a, *(k for k in metrics_b if k not in metrics_a)]:
        ma, mb = metrics_a.get(key), metrics_b.get(key)
        first = ma or mb
        notes = [m.note for m in (ma, mb) if m is not None and m.note]
        rows.append(
            {
                "key": key,
                "label": first.label,
                "kind": first.kind,
                "fmt": first.fmt,
                "a": asdict(ma) if ma else None,
                "b": asdict(mb) if mb else None,
                "note": notes[0] if notes else None,
                **read_difference(ma, mb),
            }
        )
    side_a = {**entry_a, "retriever": retriever_a}
    side_b = {**entry_b, "retriever": retriever_b}
    settings = _settings_that_differ(entry_a, entry_b)
    if retriever_a != retriever_b:
        settings.insert(0, {"what": "retriever", "a": retriever_a, "b": retriever_b})
    return {
        "schema": COMPARISON_SCHEMA,
        "a": side_a,
        "b": side_b,
        "warnings": _warnings(entry_a, entry_b),
        "settings_that_differ": settings,
        "rows": rows,
    }


# ---------------------------------------------------------------------------------------
# Printing
# ---------------------------------------------------------------------------------------


def _one(value: float, fmt: str, signed: bool = False) -> str:
    sign = "+" if signed else ""
    if fmt == "share":
        return f"{value:{sign}.3f}"
    if fmt == "seconds":
        return f"{value:{sign},.1f} s"
    if float(value).is_integer():
        return f"{int(value):{sign},}"
    return f"{value:{sign},.1f}"


def show_side(side: Mapping | None) -> str:
    """One run's figure as text: the value, then its interval or the range of its repeats."""
    if side is None:
        return "not in this run"
    if side["value"] is None:
        return side["missing"] or "no value"
    fmt = side["fmt"]
    if fmt == "count" and side["of"] is not None:
        return f"{int(side['value'])} of {side['of']}"
    text = _one(side["value"], fmt)
    if fmt == "share" and side["hits"] is not None and side["of"] is not None:
        text += f" = {side['hits']} of {side['of']}"
    if side["low"] is not None and side["high"] is not None:
        text += f" ({_one(side['low'], fmt)} to {_one(side['high'], fmt)})"
    return text


def show_difference(row: Mapping) -> str:
    if row["difference"] is None:
        return ""
    text = _one(row["difference"], row["fmt"], signed=True)
    pair = row["difference_interval"]
    if pair:
        text += f" ({_one(pair[0], row['fmt'], signed=True)} to {_one(pair[1], row['fmt'], signed=True)})"
    return text


def name_of(side: Mapping) -> str:
    return side["id"] + (f"@{side['retriever']}" if side.get("retriever") else "")


def what_the_brackets_are(row: Mapping) -> str:
    side = row["a"] or row["b"]
    if side.get("repeats") is not None:
        return "lowest to highest repeat"
    return "95% interval"


def how_it_was_read(comparison: Mapping) -> list[tuple[str, list[str]]]:
    """Each rule that was used, once, with the keys of the rows it was used on."""
    by_basis: dict[str, list[str]] = {}
    for row in comparison["rows"]:
        if row["basis"]:
            by_basis.setdefault(row["basis"], []).append(row["key"])
    return list(by_basis.items())


def format_table(comparison: Mapping) -> str:
    """The comparison as plain text for a terminal."""
    a, b = comparison["a"], comparison["b"]
    lines = []
    for letter, side in (("A", a), ("B", b)):
        ds = side["dataset"]
        model = (side.get("model") or {}).get("name") or "no model"
        lines.append(
            f"{letter} = {name_of(side)}  {side['tier']}  {ds['name']} {ds['version']}  "
            f"adapter {side['adapter']}  {model}  commit {str(side.get('git_commit'))[:7]}"
        )
    lines += [f"WARNING  {w}" for w in comparison["warnings"]]
    if comparison["settings_that_differ"]:
        lines.append("What differs between A and B:")
        lines += [
            f"  {s['what']}: {s['a']} -> {s['b']}" for s in comparison["settings_that_differ"]
        ]
    else:
        lines.append("Nothing differs in what the registry knows about A and B.")
    head = ["measure", "measured against", "A", "B", "B - A", "reading"]
    body = [
        [
            row["label"],
            row["kind"],
            show_side(row["a"]),
            show_side(row["b"]),
            show_difference(row),
            row["reading"],
        ]
        for row in comparison["rows"]
    ]
    widths = [max(len(r[i]) for r in [head, *body]) for i in range(len(head))]
    lines.append("")
    for cells in [head, ["-" * w for w in widths], *body]:
        lines.append("  ".join(c.ljust(w) for c, w in zip(cells, widths, strict=True)).rstrip())
    lines.append("")
    lines.append("In brackets: a 95% interval, or for a recorded run the lowest to highest repeat.")
    lines.append("How each reading was made:")
    for basis, keys in how_it_was_read(comparison):
        lines.append(f"  {basis}")
        lines.append(f"      used for: {', '.join(keys)}")
    notes = sorted({row["note"] for row in comparison["rows"] if row["note"]})
    lines += [f"NOTE     {n}" for n in notes]
    return "\n".join(lines)


def format_markdown(comparison: Mapping) -> str:
    """The comparison as a Markdown table, to paste into a document without retyping a number."""
    a, b = comparison["a"], comparison["b"]
    lines = [f"A = `{name_of(a)}`, B = `{name_of(b)}`", ""]
    lines += [f"**WARNING** {w}" for w in comparison["warnings"]]
    for s in comparison["settings_that_differ"]:
        lines.append(f"- differs: `{s['what']}`: {s['a']} -> {s['b']}")
    lines += [
        "",
        "| Measure | Measured against | A | B | B - A | Reading |",
        "|---|---|---|---|---|---|",
    ]
    for row in comparison["rows"]:
        note = f" ({row['note']})" if row["note"] else ""
        cells = [
            row["label"] + note,
            row["kind"],
            show_side(row["a"]),
            show_side(row["b"]),
            show_difference(row),
            row["reading"],
        ]
        lines.append("| " + " | ".join(c.replace("|", "/") for c in cells) + " |")
    lines.append("")
    lines.append("How each reading was made:")
    labels = {row["key"]: row["label"] for row in comparison["rows"]}
    for basis, keys in how_it_was_read(comparison):
        lines.append(f"- {basis}. Used for: {'; '.join(labels[k] for k in keys)}.")
    return "\n".join(lines)
