"""The `evalbench` command.

    evalbench validate                         check a dataset: schema, checksums, labels, pools
    evalbench run                              the reproducible tier: writes one JSON result
    evalbench run --tier recorded --repeats 3  full runs with a model: manifest per repeat
    evalbench report RESULT.json               one self-contained HTML page from result files
    evalbench runs                             the run registry: every run made so far
    evalbench compare RUN_A RUN_B              two runs side by side, with a reading of the noise
    evalbench freeze-questions [--confirm]     turn the reviewed drafts into frozen questions
    evalbench build-pools                      build the judging pool of every frozen question

Every command takes `--dataset FOLDER` (default: datasets/patent-chem-v1) and, where a system
is involved, `--adapter NAME` (default: patentflow; or "some.module:ClassName").

Exit codes: 0 = done, 1 = refused or problems found, 2 = could not even start.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evalbench.adapters import AdapterError, load_adapter
from evalbench.compare import compare, format_markdown, format_table
from evalbench.io import DatasetError, load_manifest
from evalbench.label_facts import DEFAULT_FACTS_FILE
from evalbench.pools import DEFAULT_K, PoolError, build_pools, freeze_questions, top_up_pools
from evalbench.recorded import (
    DEFAULT_REPEATS,
    load_prices,
    load_result,
    run_recorded,
    stale_reasons,
)
from evalbench.registry import default_index, find, read_index, register, telling_apart
from evalbench.report import render
from evalbench.runner import AWAITING, RunError, run, validate, write_result

DEFAULT_DATASET = Path("datasets/patent-chem-v1")
DEFAULT_ADAPTER = "patentflow"
# Recorded results live under var/, which git ignores: a recorded run is evidence kept on the
# machine that made it, and is committed only by a deliberate decision.
RECORDED_DIR = Path("var/evalbench/recorded")
DEFAULT_INDEX_TEXT = "var/evalbench/runs/index.jsonl, or the path in EVALBENCH_RUNS_INDEX"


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
    elsewhere = 0
    named = {Path(p) for p in (args.recorded or [])}
    this_dataset = load_manifest(args.dataset).name if report.ok else None
    for path in files:
        result = load_result(path)
        if result["tier"] != "recorded":
            print(f"NOTE     {path}: a reproducible result, not checked for staleness")
            continue
        about = (result.get("dataset") or {}).get("name")
        if path not in named and this_dataset is not None and about != this_dataset:
            # The folder of recorded runs is shared by every dataset in the repository. A run
            # about ANOTHER dataset is not out of date, it is about something else: count
            # it and say nothing more. A file named with --recorded is still checked in full,
            # because then somebody asked "does THIS file describe THIS dataset?".
            elsewhere += 1
            continue
        reasons = stale_reasons(result, args.dataset)
        stale += bool(reasons)
        for reason in reasons:
            print(f"STALE    {path}: {reason}")
    if files:
        checked = len(files) - elsewhere
        other = f", about another dataset: {elsewhere}" if elsewhere else ""
        print(f"recorded results checked: {checked}, stale: {stale}{other}")
    return 0 if report.ok else 1


def cmd_run_recorded(args: argparse.Namespace) -> int:
    chosen = [q.strip() for q in args.questions.split(",") if q.strip()] if args.questions else None
    written: list[Path] = []
    registered: list[str] = []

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
        # Registered after every repeat under the same id (the last line wins when the
        # registry is read), so a run that dies in repeat 3 is still on the list, unfinished.
        registered.append(register(result, written[0], args.registry)["id"])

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
    print(f"run id    {registered[-1]} (registry: {args.registry or default_index()})")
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
    comparisons = [_compare_refs(a, b, args.registry) for a, b in args.compare or []]
    out.write_text(render(main_result, recorded, comparisons=comparisons), encoding="utf-8")
    print(f"written   {out}")
    return 0


def judge_v2_line(block: dict) -> str:
    """The one line `evalbench run` prints about version 2 of the judge."""
    if block.get("verdict") is None:
        return f"judge v2  not measured: {block.get('reason')}"
    held = block["halves"]["held_out"]["groups"]

    def kappa(group: dict) -> str:
        # Kappa is undefined when one side used a single label only.
        return "undefined" if group["kappa"] is None else f"{group['kappa']:.3f}"

    return (
        f"judge v2  {block['verdict']} (provisional AI, scores nothing): held-out kappa "
        f"{kappa(held['all'])} on n={held['all']['n']}, {kappa(held['not_ai_led'])} on the "
        f"{held['not_ai_led']['n']} labels not AI-led; needs {block['kappa_min']:.2f} on both; "
        "the development half decides nothing"
    )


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
    # Version 2 of the judge, after version 1. `.get`: a result written before version 2
    # existed has no such block.
    print(judge_v2_line(cv.get("llm_judge_v2") or {"verdict": None, "reason": "not in this run"}))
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
    # The registry line is what lets `evalbench compare` find this run again by its id.
    entry = register(result, path, args.registry)
    print(f"run id    {entry['id']} (registry: {args.registry or default_index()})")
    return 0


def _split_ref(ref: str) -> tuple[str, str | None]:
    """'RUN@retriever' -> ('RUN', 'retriever'). A run alone -> ('RUN', None)."""
    run_ref, _, retriever = ref.partition("@")
    return run_ref, retriever or None


def _compare_refs(ref_a: str, ref_b: str, index: Path | None) -> dict:
    (run_a, retriever_a), (run_b, retriever_b) = _split_ref(ref_a), _split_ref(ref_b)
    return compare(
        find(run_a, index), find(run_b, index), retriever_a=retriever_a, retriever_b=retriever_b
    )


def cmd_compare(args: argparse.Namespace) -> int:
    comparison = _compare_refs(args.run_a, args.run_b, args.registry)
    print(format_markdown(comparison) if args.markdown else format_table(comparison))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(comparison, indent=2, ensure_ascii=False, allow_nan=False)
        args.json.write_text(text + "\n", encoding="utf-8")
        print(f"written   {args.json}")
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    index = args.registry or default_index()
    for path in args.add or []:
        entry = register(load_result(path), path, index)
        print(f"added     {entry['id']}  <- {path}")
    entries = read_index(index)
    for e, differs in zip(entries, telling_apart(entries), strict=True):
        model = (e.get("model") or {}).get("name") or "no model"
        state = "" if e.get("complete", True) else f"  UNFINISHED ({e.get('repeats')} repeats)"
        print(
            f"{e['id']}  {e['tier']}  {e['dataset']['name']} {e['dataset']['version']}  "
            f"adapter {e['adapter']}  {model}  commit {str(e.get('git_commit'))[:7]}"
            f"{'+uncommitted' if e.get('git_dirty') else ''}{state}"
        )
        # Under each run: only the settings that are not the same in every run of the list.
        for key, value in differs.items():
            text = str(value)
            print(f"    {key}: {text if len(text) <= 70 else text[:67] + '...'}")
    print(f"runs: {len(entries)} in {index}")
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


def cmd_top_up_pools(args: argparse.Namespace) -> int:
    done = top_up_pools(
        args.dataset, load_adapter(args.adapter), retrievers=args.retriever or None, k=args.k
    )
    print(f"retrievers: {', '.join(done.retrievers)} (top {args.k} each)")
    total = 0
    for qid, added in done.added.items():
        total += len(added)
        print(f"{qid}: {len(added)} new document(s) appended, returned {done.contributed[qid]}")
        for name, why in done.skipped[qid].items():
            print(f"       SKIPPED {name}: {why}")
    print(f"new (question, document) pairs waiting for a judgment: {total}")
    if total:
        print("Pools are pinned again in dataset.json. The new pairs are UNJUDGED until graded.")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    from evalbench.gate import DEFAULT_GATE_DATASET, GateRefused, run_gate, scored_name

    dataset = args.gate_dataset or DEFAULT_GATE_DATASET
    try:
        text, result, _ = run_gate(dataset)
    except GateRefused as e:
        print(f"REFUSED: {e}")
        return 1
    print(text)
    lock = json.loads((dataset / "sampling" / "gate_lock.json").read_text())
    return 0 if result[scored_name(lock)]["verdict"].startswith("PASS") else 3


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="evalbench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="command", required=True)
    registry_help = f"the run registry (default: {DEFAULT_INDEX_TEXT})"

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
    r.add_argument("--registry", type=Path, help=registry_help)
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

    g = sub.add_parser("gate", help="score the fact checker once against the owner's blind labels")
    g.add_argument("--dataset", dest="gate_dataset", type=Path, help="gate dataset folder")
    g.set_defaults(run=cmd_gate)

    h = sub.add_parser("report", help="write one self-contained HTML page from result files")
    h.add_argument("result", type=Path, help="a result JSON written by `evalbench run`")
    h.add_argument("--recorded", action="append", type=Path, help="a recorded result to include")
    h.add_argument("--out", type=Path, help="where to write the HTML (default: next to RESULT)")
    h.add_argument(
        "--compare",
        action="append",
        nargs=2,
        metavar=("RUN_A", "RUN_B"),
        help="add a comparison of two runs to the page (repeatable; RUN as in `compare`)",
    )
    h.add_argument("--registry", type=Path, help=registry_help)
    h.set_defaults(run=cmd_report)

    c = sub.add_parser("compare", help="two runs side by side, with a reading of the noise")
    c.add_argument("run_a", help="a run id, the start of one, or a result file; RUN@retriever")
    c.add_argument("run_b", help="the run it is compared with (B - A is the difference shown)")
    c.add_argument("--json", type=Path, help="also write the comparison as JSON here")
    c.add_argument("--markdown", action="store_true", help="print a Markdown table for a document")
    c.add_argument("--registry", type=Path, help=registry_help)
    c.set_defaults(run=cmd_compare)

    n = sub.add_parser("runs", help="list the run registry")
    n.add_argument("--add", action="append", type=Path, help="register this result file first")
    n.add_argument("--registry", type=Path, help=registry_help)
    n.set_defaults(run=cmd_runs)

    b = add(
        "build-pools", cmd_build_pools, "top K per retriever per frozen question, merged, shuffled"
    )
    b.add_argument("--adapter", default=DEFAULT_ADAPTER)
    b.add_argument("--k", type=int, default=DEFAULT_K, help="documents taken from each retriever")
    b.add_argument("--retriever", action="append", help="use only this retriever (repeatable)")
    b.add_argument("--rebuild-stale", action="store_true", help="rebuild pools of edited questions")
    t = add(
        "top-up-pools",
        cmd_top_up_pools,
        "append a later system's unjudged top K to the current pools (SPEC decision 4)",
    )
    t.add_argument("--adapter", required=True, help="module:Class of the later system")
    t.add_argument("--k", type=int, default=DEFAULT_K, help="documents taken from each retriever")
    t.add_argument("--retriever", action="append", help="use only this retriever (repeatable)")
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
