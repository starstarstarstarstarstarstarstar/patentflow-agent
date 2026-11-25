"""Check, read and freeze the draft questions of a dataset.

    .venv/bin/python benchmarks/evalbench/question_drafts.py check
    .venv/bin/python benchmarks/evalbench/question_drafts.py show [--only pcv1-q03]
    .venv/bin/python benchmarks/evalbench/question_drafts.py freeze --confirm

`check`   prints every problem in drafts/questions.jsonl (a quote that is not in its passage,
          a passage that does not exist, patentability wording) and exits 1 if there is one.
`show`    prints the drafts in a form a person can read; the file itself is one long line each.
`freeze`  copies the drafts to questions.jsonl and pins that file in dataset.json. It refuses
          while any question still carries the DRAFT marker in its notes, so a question the
          owner has not reviewed cannot be frozen by accident. A frozen file is never replaced.

Why freezing matters (SPEC.md, decision 4): questions and required facts are fixed BEFORE any
retriever runs on the corpus. Otherwise the questions could drift towards what a system found.
"""

from __future__ import annotations

import argparse
import sys
import textwrap
from pathlib import Path

from evalbench.io import DatasetError, file_entry, load_manifest, read_jsonl, save_manifest
from evalbench.questions import check_questions
from evalbench.schema import CorpusDocument, DatasetManifest, QuestionItem

CORPUS_NAME = "corpus.jsonl.gz"
DRAFT_NAME = "drafts/questions.jsonl"
FROZEN_NAME = "questions.jsonl"
# The words every AI-drafted question carries in `notes`. Deleting them from a question is how
# the owner says "I have read this one and it is mine now".
DRAFT_MARKER = "DRAFT"


def load(dataset: Path) -> tuple[list[QuestionItem], list[str]]:
    """The draft questions and the problems found in them."""
    questions = read_jsonl(dataset / DRAFT_NAME, QuestionItem)
    corpus = read_jsonl(dataset / CORPUS_NAME, CorpusDocument)
    name = load_manifest(dataset).name
    return questions, check_questions(questions, corpus, corpus_id=name)


def still_marked(questions: list[QuestionItem]) -> list[str]:
    """Ids of the questions whose notes still say DRAFT."""
    return [q.item_id for q in questions if DRAFT_MARKER in q.notes]


def cmd_check(args: argparse.Namespace) -> int:
    questions, problems = load(args.dataset)
    for problem in problems:
        print(f"PROBLEM  {problem}")
    facts = sum(len(q.required_facts) for q in questions)
    print(f"{len(questions)} questions, {facts} required facts, {len(problems)} problems")
    print(f"still marked DRAFT: {len(still_marked(questions))} of {len(questions)}")
    return 1 if problems else 0


def cmd_show(args: argparse.Namespace) -> int:
    questions = read_jsonl(args.dataset / DRAFT_NAME, QuestionItem)
    for q in questions:
        if args.only and q.item_id != args.only:
            continue
        print(f"\n{q.item_id}  {q.question}")
        for fact in q.required_facts:
            print(f"  [{fact.fact_id}] {fact.statement}")
            for ev in fact.evidence:
                quote = textwrap.fill(
                    f'"{ev.quote}"', width=96, initial_indent=" " * 9, subsequent_indent=" " * 9
                )
                print(f"       {ev.passage_id}\n{quote}")
            if fact.key_terms or fact.key_values:
                print(f"       terms: {list(fact.key_terms)}  values: {list(fact.key_values)}")
        print(textwrap.fill(f"notes: {q.notes}", width=100, initial_indent="  "))
    return 0


def cmd_freeze(args: argparse.Namespace) -> int:
    dataset: Path = args.dataset
    target = dataset / FROZEN_NAME
    if target.exists():
        print(f"REFUSED: {target} already exists. Frozen questions are never replaced;")
        print("a change after freezing is a new dataset version (see drafts/README.md).")
        return 1
    questions, problems = load(dataset)
    if problems:
        for problem in problems:
            print(f"PROBLEM  {problem}")
        print("REFUSED: fix the problems above, then freeze again.")
        return 1
    marked = still_marked(questions)
    if marked:
        print(f"REFUSED: {len(marked)} questions still say {DRAFT_MARKER} in their notes:")
        print("  " + " ".join(marked))
        print("Review each one, delete the marker from its notes, then freeze again.")
        return 1
    if not args.confirm:
        print(f"{len(questions)} questions are ready. Nothing written: add --confirm to freeze.")
        return 1

    # Copy the bytes unchanged, so the frozen file is exactly what was checked a moment ago.
    target.write_bytes((dataset / DRAFT_NAME).read_bytes())
    old = load_manifest(dataset)
    files = dict(old.files)
    files[FROZEN_NAME] = file_entry(target)
    # The manifest model is frozen (it cannot be edited in place), so build a new one.
    save_manifest(dataset, DatasetManifest(**{**old.model_dump(), "files": files}))
    print(f"FROZEN: {target} ({len(questions)} questions), pinned in dataset.json.")
    print("Commit both files before any retriever is run on the corpus.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--dataset", type=Path, default=Path("datasets/patent-chem-v1"), help="dataset folder"
    )
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="list problems in the drafts").set_defaults(run=cmd_check)
    s = sub.add_parser("show", help="print the drafts readably")
    s.add_argument("--only", help="show one question, by item_id")
    s.set_defaults(run=cmd_show)
    f = sub.add_parser("freeze", help="copy the drafts to questions.jsonl and pin them")
    f.add_argument("--confirm", action="store_true", help="really write the frozen file")
    f.set_defaults(run=cmd_freeze)
    args = ap.parse_args(argv)
    try:
        return args.run(args)
    except (DatasetError, FileNotFoundError) as e:
        print(f"ERROR: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
