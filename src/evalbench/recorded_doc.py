"""Write the account of one recorded run as Markdown, straight from its result file.

    python -m evalbench.recorded_doc RESULT.recorded.json --dataset datasets/patent-chem-v1 \
        --out docs/evalbench/RECORDED-RUN-1.md

Why a program writes this document: every number in it is copied from the result file by
code, so none can be mistyped, rounded kindly or left over from an earlier run. The sentences
around the numbers are fixed here and say what each number was measured against.

What it refuses, unless told otherwise:
- a run that is not finished (`--allow-unfinished` writes it with UNFINISHED at the top);
- a run on a subset of the questions (never written: a smoke test is not a result);
- a run made with the mock model (never written: it has no results).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from evalbench.io import DatasetError
from evalbench.recorded import load_result, stale_reasons
from evalbench.runner import RunError

NONE = "none"


def _num(value: float | int | None, digits: int = 1) -> str:
    """A number for a table. None is printed as a word, never as 0."""
    if value is None:
        return NONE
    if isinstance(value, int):
        return f"{value:,}"
    return f"{value:,.{digits}f}"


def _table(head: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join(" --- " for _ in head) + "|"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return [*lines, ""]


def _spread_row(name: str, s: Mapping, digits: int = 1) -> list[str]:
    low_high = NONE if s["min"] is None else f"{_num(s['min'], digits)} to {_num(s['max'], digits)}"
    return [name, *[_num(v, digits) for v in s["values"]], _num(s["mean"], digits), low_high]


def refusal(result: Mapping, *, allow_unfinished: bool) -> str | None:
    """Why this result must not be written up. None = it may be."""
    if result.get("tier") != "recorded":
        return "not a recorded result"
    if not result["is_result"]:
        return "made with the mock model: it tests the plumbing and has no results"
    scope = result.get("scope")
    if scope is None:
        return "written before result files said which questions were run"
    if not scope["all_questions"]:
        return (
            f"a subset run ({len(scope['questions_run'])} of {scope['questions_in_dataset']} "
            "questions): a smoke test is not a result"
        )
    if not result.get("complete") and not allow_unfinished:
        return (
            f"unfinished: {len(result['repeats'])} of {result['repeats_requested']} repeats "
            "(pass --allow-unfinished to write it up as unfinished)"
        )
    return None


def build_markdown(
    result: Mapping,
    *,
    file_name: str,
    stale: Sequence[str],
    title: str,
    extra_limits: Sequence[str] = (),
) -> str:
    """The whole document. `stale` = reasons from `stale_reasons` (empty = current)."""
    repeats = result["repeats"]
    n = len(repeats)
    first = repeats[0]["manifest"]
    model = first["model"]
    scope = result["scope"]
    s = result["summary"]
    cols = [f"Repeat {i}" for i in range(1, n + 1)]
    out: list[str] = [f"# {title}", ""]

    if not result.get("complete"):
        out += [
            f"**UNFINISHED: {n} of {result['repeats_requested']} repeats.** The run was still "
            "going, or stopped early, when its file was read. Nothing below is final.",
            "",
        ]
    for reason in stale:
        out += [f"**STALE: {reason}.** These numbers describe an earlier dataset.", ""]

    out += [
        "## What this is",
        "",
        f"One recorded run of the whole pipeline on the {scope['questions_in_dataset']} frozen "
        f"questions of `{result['dataset']['name']}` version {result['dataset']['version']}, "
        f"repeated {n} times with `{model['name']}` ({model['quantisation']}, temperature "
        f"{model['temperature']}). Result file: `{file_name}` (kept under `var/`, which git "
        "ignores; this document is the committed account of it).",
        "",
        "A recorded run cannot be repeated bit for bit: it depends on the model, its "
        "quantisation, the machine and the day. The manifest at the end says which run this was.",
        "",
        "## Read this before quoting a number",
        "",
    ]
    limits = []
    if scope.get("questions_note"):
        limits.append(scope["questions_note"])
    limits += [
        result["notes"]["matcher"],
        "Required-fact recall here is therefore `provisional`: a rule-based matcher on "
        "AI-written questions. It is not an expert figure and not a headline.",
        "Recall counts a required fact as found when a claim in the final report matches it. "
        "It does not say the claim is true or that its citation supports it.",
        result["notes"]["cost"],
        "One model, one machine, one day. The repeats show how much the same setup varies; "
        "they say nothing about another model or other settings.",
        # Limits only the person who ran it can know (what else the machine was doing).
        *extra_limits,
    ]
    out += [f"- {line}" for line in limits] + [""]

    out += ["## Results, each repeat kept apart", ""]
    rows = [
        _spread_row("Required-fact recall (provisional)", s["required_fact_recall"], 3),
        _spread_row("Claims in the final reports", s["claims_reported"], 0),
        _spread_row("Latency, all questions (s)", s["latency_s"]),
        *[
            _spread_row(f"Latency, stage {stage} (s)", values)
            for stage, values in s["stage_latency_s"].items()
        ],
        _spread_row("Prompt tokens", s["prompt_tokens"], 0),
        _spread_row("Completion tokens", s["completion_tokens"], 0),
    ]
    out += _table(["Measure", *cols, "Mean", "Range"], rows)
    out += [
        f"`{NONE}` in a repeat means a question failed in it, so that repeat has no total. "
        "The stage times need not add up to the latency: time between stages (saving, "
        "waiting before a retry) belongs to no stage. Tokens per stage were not measured.",
        "",
    ]
    counts = []
    for r in repeats:
        recall = r["totals"]["required_fact_recall"]
        m = r["manifest"]["repeat"]
        if recall is None:
            counts.append(f"repeat {m}: no total ({len(r['totals']['questions_failed'])} failed)")
        else:
            counts.append(
                f"repeat {m}: {recall['matched']} of {recall['matchable']} matchable facts "
                f"({recall['facts']} required)"
            )
    out += ["Counts behind the recall: " + "; ".join(counts) + ".", ""]

    out += ["## Cost", ""]
    cost = repeats[0]["totals"]["cost"]
    charges = s["api_charges_usd"]["values"]
    if charges and all(c == 0 for c in charges):
        out.append(f"- **$0 in API charges.** {cost['api_charges_basis'].capitalize()}.")
    else:
        out.append(f"- API charges (USD) per repeat: {charges}. {cost['api_charges_basis']}.")
    out += [
        f"- Computing cost (electricity, hardware wear): {cost['computing_cost']}. That is not "
        "$0, and this document does not claim a total cost.",
        "",
    ]

    out += ["## Each question", ""]
    ids = scope["questions_run"]
    by_repeat = [{q["question_id"]: q for q in r["per_question"]} for r in repeats]

    def cell(q: Mapping | None) -> str:
        if q is None:
            return "not run"
        if q["status"] == "failed":
            return "FAILED"
        facts = q["required_facts"]
        return f"{facts['matched']}/{facts['matchable']} · {_num(q['latency_s'])} s"

    out += _table(
        ["Question", *[f"{c}: facts matched · time" for c in cols]],
        [[qid, *[cell(b.get(qid)) for b in by_repeat]] for qid in ids],
    )
    failures = [
        f"- repeat {r['manifest']['repeat']}, {q['question_id']}: {q.get('error')}"
        for r in repeats
        for q in r["per_question"]
        if q["status"] == "failed" or q.get("error")
    ]
    out += ["Failures and errors:", "", *(failures or ["- none"]), ""]

    out += [
        "## The STALE rule",
        "",
        "These numbers describe one dataset version. When the dataset name, its version, the "
        "corpus or the frozen questions change, `evalbench validate` and the HTML report print "
        "STALE beside this run, and its numbers must not be compared with a newer run.",
        "",
        "Checked when this document was written: "
        + ("STALE (see the top)." if stale else "current, not stale."),
        "",
        "## Manifest (repeat 1; the others differ only in their times)",
        "",
    ]

    def flat(node: object, prefix: str = "") -> list[tuple[str, str]]:
        if isinstance(node, Mapping):
            pairs: list[tuple[str, str]] = []
            for key, value in node.items():
                pairs += flat(value, f"{prefix}.{key}" if prefix else str(key))
            return pairs
        return [(prefix, "not recorded" if node is None else str(node))]

    out += _table(["Field", "Value"], [[f"`{k}`", f"`{v}`"] for k, v in flat(first)])
    times = [f"repeat {r['manifest']['repeat']}: {r['manifest']['started_at']} to "
             f"{r['manifest']['finished_at']}" for r in repeats]  # fmt: skip
    out += ["Times (UTC): " + "; ".join(times) + ".", ""]
    return "\n".join(out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("result", type=Path)
    parser.add_argument("--dataset", type=Path, required=True, help="to check for staleness")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--title", default="Recorded run 1: the pipeline with the real model")
    parser.add_argument("--allow-unfinished", action="store_true")
    parser.add_argument(
        "--limit",
        action="append",
        default=[],
        help="one more sentence for the limits list (repeatable), e.g. what shared the machine",
    )
    args = parser.parse_args(argv)
    try:
        result = load_result(args.result)
        why = refusal(result, allow_unfinished=args.allow_unfinished)
        if why:
            raise RunError(f"{args.result}: not written up: {why}")
        text = build_markdown(
            result,
            file_name=args.result.name,
            stale=stale_reasons(result, args.dataset),
            title=args.title,
            extra_limits=args.limit,
        )
    except (RunError, DatasetError, OSError) as e:
        print(f"ERROR     {e}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(f"written   {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
