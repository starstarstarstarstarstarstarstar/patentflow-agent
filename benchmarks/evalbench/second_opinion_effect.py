"""What would switching the engine's second-opinion judge on do to the measured figures?

Run it (from the repository root, no model, no network, about a second):

    .venv/bin/python benchmarks/evalbench/second_opinion_effect.py

The engine's `JudgeVerifier` (`src/prooflayer/verify/judge.py`) shows a claim that the rules
call `supported` to a language model, and drops it to `partial` when the model does not agree.
This script works out what that does on the 200 benchmark items WITHOUT calling a model. It can,
because the judge's answers already exist: `provisional/support_judge_labels.jsonl` holds what
Qwen 3.5 9B said about every item, with the same prompt the engine sends (the prompt's sha256 is
pinned in `tests/test_prooflayer_judge.py`).

Read the output with three limits in mind:

- it is COMPUTED from stored answers. `JudgeVerifier` itself was not run over the 200 items;
- the judge's answers are one run of one model, and that judge FAILED its calibration
  (`docs/evalbench/JUDGE.md`). They are used here as "what the judge would say", never as truth;
- "right" and "wrong" downgrades are counted against the 72 expert labels only, with the limits
  written in `docs/evalbench/LABEL-LOG.md`. A downgrade on an unlabelled item is neither.

This script reads labels. It never writes one.
"""

from __future__ import annotations

import sys
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.schema import SupportLabelRecord

sys.path.insert(0, str(Path(__file__).resolve().parent))
from checker_versions import judge  # noqa: E402  (after the sys.path line)
from compare_verifier import PASS, ROOT, Data, interval  # noqa: E402

from patentflow.pipeline import verification  # noqa: E402

JUDGE_LABELS = "provisional/support_judge_labels.jsonl"


def with_second_opinion(by_rules: str, judge_says: str | None) -> str:
    """The rule `JudgeVerifier.verify` applies: only `supported` can change, and only downwards.
    No answer from the judge counts as no agreement."""
    if by_rules == PASS and judge_says != PASS:
        return "partial"
    return by_rules


def row(label: str, alone: str, both: str) -> None:
    print(f"  {label:<46} {alone:<28} {both}")


def main() -> int:
    folder = ROOT / "datasets" / "patent-chem-v1"
    data = Data(folder)
    said = {r.item_id: r.label.value for r in read_jsonl(folder / JUDGE_LABELS, SupportLabelRecord)}
    items = [*data.constructed, *data.system]
    alone = {i.item_id: judge(verification, i).status.value for i in items}
    both = {k: with_second_opinion(v, said.get(k)) for k, v in alone.items()}
    downgraded = sorted(k for k in alone if alone[k] != both[k])

    print("The second-opinion judge: rules alone against rules + judge")
    print(
        f"  checker version {verification.VERIFIER_VERSION}; judge answers read from "
        f"{JUDGE_LABELS} ({len(said)} items, provisional AI, one run); no model was called"
    )
    print()
    row("", "rules alone", "rules + judge")
    passes = (sum(v == PASS for v in alone.values()), sum(v == PASS for v in both.values()))
    row(f"all {len(items)} items: verdict `{PASS}`", str(passes[0]), str(passes[1]))
    row("  dropped to `partial` by the judge", "", str(len(downgraded)))
    print()

    print("By construction (the 40 constructed items; no human label involved)")
    clean = [i.item_id for i in data.constructed if i.item_id in data.clean]
    planted = [i.item_id for i in data.constructed if i.item_id not in data.clean]
    for name, verdicts in (("alone", alone), ("both", both)):
        passed = sum(verdicts[k] == PASS for k in clean)
        rejected = sum(verdicts[k] != PASS for k in planted)
        if name == "alone":
            first = (f"{passed} of {len(clean)}", f"{rejected} of {len(planted)}")
        else:
            row("clean items passed", first[0], f"{passed} of {len(clean)}")
            row("planted faults rejected", first[1], f"{rejected} of {len(planted)}")
    lost = sorted(k for k in clean if alone[k] == PASS and both[k] != PASS)
    caught = sorted(k for k in planted if alone[k] == PASS and both[k] != PASS)
    print(f"  clean items the judge takes away: {', '.join(lost) or 'none'}")
    print(f"  planted faults only the judge catches: {', '.join(caught) or 'none'}")
    print()

    labelled = [k for k in alone if k in data.expert]
    gold_yes = [k for k in labelled if data.expert[k] == PASS]
    print(
        f"Against the {len(labelled)} expert labels (limits: docs/evalbench/LABEL-LOG.md);"
        " intervals are Wilson 95%"
    )
    cells = []
    for verdicts in (alone, both):
        passing = [k for k in labelled if verdicts[k] == PASS]
        good = sum(data.expert[k] == PASS for k in passing)
        agree = sum(verdicts[k] == data.expert[k] for k in labelled)
        cells.append(
            (
                interval(good, len(passing)),
                interval(good, len(gold_yes)),
                interval(agree, len(labelled)),
            )
        )
    row("passes the labeller also calls supported", cells[0][0], cells[1][0])
    row("labeller-supported items that pass", cells[0][1], cells[1][1])
    row("same label as the labeller (four labels)", cells[0][2], cells[1][2])
    print()

    # Was a drop right? For a constructed item the answer is known by construction, and that
    # outranks the label: the labeller called one planted fault `supported` (LABEL-LOG.md).
    # For a system output the only answer there is, is the expert label.
    print(f"The {len(downgraded)} items the judge drops, one by one where an answer is known")
    constructed = {i.item_id for i in data.constructed}
    right, wrong, unknown = [], [], []
    for k in downgraded:
        if k in constructed:
            (wrong if k in data.clean else right).append(f"{k} (by construction)")
        elif k in data.expert:
            (wrong if data.expert[k] == PASS else right).append(f"{k} (expert label)")
        else:
            unknown.append(k)
    print(
        f"  right drops (the statement is NOT backed): {len(right)}: {', '.join(right) or 'none'}"
    )
    print(f"  wrong drops (the statement IS backed): {len(wrong)}: {', '.join(wrong) or 'none'}")
    print(f"  no answer known (nobody has labelled them): {len(unknown)}")
    against_label = [k for k in downgraded if k in constructed and k not in data.clean]
    against_label = [k for k in against_label if data.expert.get(k) == PASS]
    if against_label:
        print(
            "  note: the labeller called these planted faults `supported`, so the expert rows "
            f"above count their drop as a loss: {', '.join(against_label)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
