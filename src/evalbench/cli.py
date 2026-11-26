"""The `evalbench` command.

    evalbench validate                         check a dataset: schema, checksums, labels, pools
    evalbench run                              the reproducible tier: writes one JSON result
    evalbench run --tier recorded --repeats 3  full runs with a model: manifest per repeat
    evalbench report RESULT.json               one self-contained HTML page from result files
    evalbench freeze-questions [--confirm]     turn the reviewed drafts into frozen questions
    evalbench build-pools                      build the judging pool of every frozen question

Every command takes `--dataset FOLDER` (default: datasets/patent-chem-v1) and, where a system
is involved, `--adapter NAME` (default: patentflow; or "some.module:ClassName").

Exit codes: 0 = done, 1 = refused or problems found, 2 = could not even start.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from evalbench.adapters import AdapterError, load_adapter
from evalbench.io import DatasetError
from evalbench.label_facts import DEFAULT_FACTS_FILE
from evalbench.pools import DEFAULT_K, PoolError, build_pools, freeze_questions
from evalbench.recorded import (
    DEFAULT_REPEATS,
    load_prices,
    load_result,
    run_recorded,
    stale_reasons,
)
from evalbench.report import render
from evalbench.runner import AWAITING, RunError, run, validate, write_result

DEFAULT_DATASET = Path("datasets/patent-chem-v1")
DEFAULT_ADAPTER = "patentflow"
# Recorded results live under var/, which git ignores: a recorded run is evidence kept on the
# machine that made it, and is committed only by a deliberate decision.
RECORDED_DIR = Path("var/evalbench/recorded")


def cmd_validate(args: argparse.Namespace) -> int:
    report = validate(args.dataset)
    for name, n in report.counts.items():
        print(f"{name:>28}: {n}")
    for note in report.notes:
        print(f"NOTE     {note}")
    for problem in report.problems:
        print(f"PROBLEM  {problem}")
    if report.partial_pools:
        # Said once more on its own line, so it cannot be lost among the notes.
        print(
            f"PARTIAL  {report.partial_pools} of {report.counts['pools_current']} current pools "
            "are partial pools (built from fewer retrievers than planned; see the notes above)"
        )
    print(f"problems: {len(report.problems)}")

    # Recorded results are checked against THIS dataset. A stale one is a warning about that
    # result file, not a fault in the dataset, so it does not change the exit code.
    files = list(args.recorded or [])
    if args.recorded_dir.is_dir():
        files += sorted(args.recorded_dir.glob("*.recorded.json"))
    stale = 0
    for path in files:
        result = load_result(path)
        if result["tier"] != "recorded":
            print(f"NOTE     {path}: a reproducible result, not checked for staleness")
            continue
        reasons = stale_reasons(result, args.dataset)
        stale += bool(reasons)
        for reason in reasons:
            print(f"STALE    {path}: {reason}")
    if files:
        print(f"recorded results checked: {len(files)}, stale: {stale}")
    return 0 if report.ok else 1


def cmd_run_recorded(args: argparse.Namespace) -> int:
    chosen = [q.strip() for q in args.questions.split(",") if q.strip()] if args.questions else None
    written: list[Path] = []

    def said(repeat: int, entry: dict) -> None:
        # One line per question, pushed out at once (flush): a run of hours is watched through
        # its log, and a line that waits in a buffer says nothing about where the run is.
        seconds = entry.get("latency_s")
        took = f"{seconds:.1f} s" if seconds is not None else "no time"
        recall = (entry.get("required_facts") or {}).get("recall")
        print(
            f"repeat {repeat} of {args.repeats}  {entry['question_id']}  {entry['status']}  "
            f"{took}  recall {'none' if recall is None else f'{recall:.3f}'}"
            + (f"  error: {entry['error']}" if entry.get("error") else ""),
            flush=True,
        )

    def keep(result: dict) -> None:
        # Written after EVERY repeat, to the same file: if the process dies in repeat 3, the
        # file on the disk holds repeats 1 and 2 and says `complete: false`.
        if not written:
            ds = result["dataset"]
            stamp = result["created_at"].replace(":", "").replace("-", "")[:15]
            name = f"{ds['name']}-{ds['version']}-{stamp}.recorded.json"
            written.append(args.out or RECORDED_DIR / name)
        write_result(result, written[0])
        print(
            f"written   {written[0]} ({len(result['repeats'])} of "
            f"{result['repeats_requested']} repeats)",
            flush=True,
        )

    result = run_recorded(
        args.dataset,
        load_adapter(args.adapter),
        repeats=args.repeats,
        quantisation=args.quantisation,
        prices=load_prices(args.prices),
        questions=chosen,
        on_question=said,
        on_repeat=keep,
    )
    ds = result["dataset"]
    summary = result["summary"]
    scope = result["scope"]
    print(f"dataset   {ds['name']} {ds['version']}")
    if not scope["all_questions"]:
        print(
            f"SUBSET    {len(scope['questions_run'])} of {scope['questions_in_dataset']} "
            "questions were run: this is not the benchmark figure"
        )
    if scope["questions_note"]:
        print(f"NOTE      {scope['questions_note']}")
    print(f"repeats   {len(result['repeats'])} (kept apart; mean and range in the file)")
    if not result["is_result"]:
        print(f"WARNING   {result['warning']}")
    else:
        print(f"recall    required facts, per repeat: {summary['required_fact_recall']['values']}")
    print(f"latency   seconds per repeat: {summary['latency_s']['values']}")
    for stage, values in summary["stage_latency_s"].items():
        print(f"          stage {stage}: {values['values']}")
    charges = summary["api_charges_usd"]["values"]
    if charges and all(c == 0 for c in charges):
        # The wording is fixed: a local model costs nothing in API charges. Its electricity
        # and hardware were not measured, so "total cost" is never said to be zero.
        print("cost      $0 in API charges (local model: no API is called)")
    else:
        print(f"cost      API charges per repeat (USD): {charges}")
    print(f"          computing cost: {summary['computing_cost']}")
    print(f"written   {written[0]}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    main_result = load_result(args.result)
    recorded = [(Path(p).name, load_result(p)) for p in args.recorded or []]
    for name, extra in recorded:
        if extra["tier"] != "recorded":
            raise RunError(f"{name}: --recorded takes recorded results; this one is reproducible")
    if main_result["tier"] == "recorded":
        # A recorded file on its own still gets a page: the validated sections say that no
        # reproducible result was given, and the run appears in the recorded section only.
        recorded.insert(0, (Path(args.result).name, main_result))
        main_result = None
    out = args.out or Path(args.result).with_suffix(".html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(main_result, recorded), encoding="utf-8")
    print(f"written   {out}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    if args.tier == "recorded":
        return cmd_run_recorded(args)
    result = run(args.dataset, load_adapter(args.adapter), k=args.k, label_facts=args.label_facts)
    ds = result["dataset"]
    out = args.out or Path("var/evalbench") / f"{ds['name']}-{ds['version']}.reproducible.json"
    path = write_result(result, out)

    cv = result["citation_verification"]
    print(f"dataset   {ds['name']} {ds['version']} (guide {ds['guide_version']})")
    print(f"items     {result['items']['support']['by_label_status']}")
    # The expert line comes first and says plainly when there is nothing to report.
    if cv["expert"]["n"]:
        print(f"expert    n={cv['expert']['n']} accuracy={cv['expert']['accuracy']:.3f}")
        # The expert line never stands alone: the next line says what the checker does on
        # planted faults (no human label needed) and what is known about the labels.
        beside = cv["expert"]["beside_the_score"]
        if beside["status"] == "recorded":
            c, a = beside["constructed_controls"], beside["attention_check"]
            print(
                f"controls  clean passed {c['clean_passed']} of {c['clean_total']}, planted "
                f"faults rejected {c['planted_rejected']} of {c['planted_total']} (by construction)"
            )
            print(
                f"labeller  caught {a['read_only_caught_final']} of {a['read_only_total']} "
                f"planted faults found only by reading ({a['read_only_caught_first_pass']} in "
                f"the first pass); AI-led labels {beside['ai_led_labels']['count']} of "
                f"{beside['ai_led_labels']['of_labelled_items']}"
            )
        else:
            print(f"controls  not recorded: {beside['reason']}")
            print("          expert figures will not be shown in the report without them")
    else:
        print(f"expert    {AWAITING}: no score")
    if cv["provisional_ai"]["n"]:
        print(
            f"(provisional AI labels, not a result: n={cv['provisional_ai']['n']} "
            f"accuracy={cv['provisional_ai']['accuracy']:.3f})"
        )
    judge = cv["llm_judge"]
    if judge["verdict"] is None:
        print(f"judge     not measured: {judge['reason']}")
    else:
        everyone = judge["groups"]["all_expert_labels"]
        alone = judge["groups"]["not_ai_led"]
        print(
            f"judge     {judge['verdict']} (provisional AI, scores nothing): kappa "
            f"{everyone['kappa']:.3f} on n={everyone['n']}, {alone['kappa']:.3f} on the "
            f"{alone['n']} labels not AI-led; needs {judge['kappa_min']:.2f} on both; "
            f"gap to retest {judge['c2_gap_to_retest']}"
        )
    print(f"retrieval {result['retrieval']['status']}")
    prov = result["retrieval_provisional"]
    if prov["retrievers"]:
        # Said on a line of its own, with its kind in it, so nobody reads it as the line above.
        means = ", ".join(
            f"{name} {data['summary']['mean_recall']:.3f}"
            if data["summary"]["mean_recall"] is not None
            else f"{name} undefined"
            for name, data in prov["retrievers"].items()
        )
        print(
            f"retrieval PROVISIONAL AI, uncalibrated judge, not a result: mean pooled "
            f"Recall@{prov['k']} {means}; {prov['judge']['pairs_judged']} of "
            f"{prov['judge']['pairs_in_pools']} pooled pairs judged"
        )
    else:
        print(f"retrieval PROVISIONAL AI: {prov['status']}")
    print(f"written   {path}")
    return 0


def cmd_freeze(args: argparse.Namespace) -> int:
    code, lines = freeze_questions(args.dataset, confirm=args.confirm)
    print("\n".join(lines))
    return code


def cmd_build_pools(args: argparse.Namespace) -> int:
    built = build_pools(
        args.dataset,
        load_adapter(args.adapter),
        retrievers=args.retriever or None,
        k=args.k,
        rebuild_stale=args.rebuild_stale,
    )
    print(f"retrievers tried: {', '.join(built.retrievers)} (top {args.k} each)")
    for name, why in built.not_built.items():
        print(f"UNAVAILABLE  {name}: {why}")
    for qid, n in built.built.items():
        print(f"built  {qid}: {n} documents, {built.coverage[qid]}")
        for name, why in built.skipped[qid].items():
            print(f"       SKIPPED {name}: {why}")
    for qid in built.kept:
        print(f"kept   {qid}: its pool is current and was left alone")
    if built.built:
        print("Pools are pinned in dataset.json. Commit them before any judgment is recorded.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="evalbench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="command", required=True)

    def add(name: str, run_it, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="dataset folder")
        p.set_defaults(run=run_it)
        return p

    v = add("validate", cmd_validate, "check schema, checksums, label files and pools")
    v.add_argument("--recorded", action="append", type=Path, help="a recorded result to check")
    v.add_argument(
        "--recorded-dir",
        type=Path,
        default=RECORDED_DIR,
        help="folder of *.recorded.json results to check for staleness",
    )

    r = add("run", cmd_run, "reproducible tier by default; --tier recorded needs a model")
    r.add_argument("--tier", choices=("reproducible", "recorded"), default="reproducible")
    r.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="recorded tier only")
    r.add_argument(
        "--questions",
        help="recorded tier: run only these frozen questions (ids, comma-separated); a smoke test",
    )
    r.add_argument("--quantisation", help="recorded tier: the model's quantisation, e.g. Q4_K_M")
    r.add_argument("--prices", type=Path, help="recorded tier: JSON price table for an API model")
    r.add_argument("--adapter", default=DEFAULT_ADAPTER)
    r.add_argument("--k", type=int, default=DEFAULT_K, help="K of pooled Recall@K")
    r.add_argument("--out", type=Path, help="where to write the JSON result")
    r.add_argument(
        "--label-facts",
        type=Path,
        default=DEFAULT_FACTS_FILE,
        help="which constructed items carry a planted fault and which labels were AI-led",
    )

    f = add(
        "freeze-questions", cmd_freeze, "copy the reviewed drafts to questions.jsonl and pin them"
    )
    f.add_argument("--confirm", action="store_true", help="really write the frozen file")

    h = sub.add_parser("report", help="write one self-contained HTML page from result files")
    h.add_argument("result", type=Path, help="a result JSON written by `evalbench run`")
    h.add_argument("--recorded", action="append", type=Path, help="a recorded result to include")
    h.add_argument("--out", type=Path, help="where to write the HTML (default: next to RESULT)")
    h.set_defaults(run=cmd_report)

    b = add(
        "build-pools", cmd_build_pools, "top K per retriever per frozen question, merged, shuffled"
    )
    b.add_argument("--adapter", default=DEFAULT_ADAPTER)
    b.add_argument("--k", type=int, default=DEFAULT_K, help="documents taken from each retriever")
    b.add_argument("--retriever", action="append", help="use only this retriever (repeatable)")
    b.add_argument("--rebuild-stale", action="store_true", help="rebuild pools of edited questions")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except (RunError, PoolError) as e:
        print(f"REFUSED: {e}")
        return 1
    except (AdapterError, DatasetError, FileNotFoundError) as e:
        print(f"ERROR: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
