"""The `evalbench` command.

    evalbench validate                         check a dataset: schema, checksums, labels, pools
    evalbench run                              the reproducible tier: writes one JSON result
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
from evalbench.pools import DEFAULT_K, PoolError, build_pools, freeze_questions
from evalbench.runner import AWAITING, RunError, run, validate, write_result

DEFAULT_DATASET = Path("datasets/patent-chem-v1")
DEFAULT_ADAPTER = "patentflow"


def cmd_validate(args: argparse.Namespace) -> int:
    report = validate(args.dataset)
    for name, n in report.counts.items():
        print(f"{name:>28}: {n}")
    for note in report.notes:
        print(f"NOTE     {note}")
    for problem in report.problems:
        print(f"PROBLEM  {problem}")
    print(f"problems: {len(report.problems)}")
    return 0 if report.ok else 1


def cmd_run(args: argparse.Namespace) -> int:
    result = run(args.dataset, load_adapter(args.adapter), k=args.k)
    ds = result["dataset"]
    out = args.out or Path("var/evalbench") / f"{ds['name']}-{ds['version']}.reproducible.json"
    path = write_result(result, out)

    cv = result["citation_verification"]
    print(f"dataset   {ds['name']} {ds['version']} (guide {ds['guide_version']})")
    print(f"items     {result['items']['support']['by_label_status']}")
    # The expert line comes first and says plainly when there is nothing to report.
    if cv["expert"]["n"]:
        print(f"expert    n={cv['expert']['n']} accuracy={cv['expert']['accuracy']:.3f}")
    else:
        print(f"expert    {AWAITING}: no score")
    if cv["provisional_ai"]["n"]:
        print(
            f"(provisional AI labels, not a result: n={cv['provisional_ai']['n']} "
            f"accuracy={cv['provisional_ai']['accuracy']:.3f})"
        )
    print(f"retrieval {result['retrieval']['status']}")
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
    print(f"retrievers used: {', '.join(built.retrievers)} (top {args.k} each)")
    for name, why in built.not_built.items():
        print(f"NOT BUILT  {name}: {why}")
    for qid, n in built.built.items():
        print(f"built  {qid}: {n} documents")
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

    add("validate", cmd_validate, "check schema, checksums, label files and pools")

    r = add("run", cmd_run, "reproducible tier: no model, no key, no GPU")
    r.add_argument("--adapter", default=DEFAULT_ADAPTER)
    r.add_argument("--k", type=int, default=DEFAULT_K, help="K of pooled Recall@K")
    r.add_argument("--out", type=Path, help="where to write the JSON result")

    f = add(
        "freeze-questions", cmd_freeze, "copy the reviewed drafts to questions.jsonl and pin them"
    )
    f.add_argument("--confirm", action="store_true", help="really write the frozen file")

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
