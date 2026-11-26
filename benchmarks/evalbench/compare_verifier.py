"""Old checker against new checker, on every support item of a dataset.

Run it (from the repository root, no model, no network, a few seconds):

    .venv/bin/python benchmarks/evalbench/compare_verifier.py

What it does. It loads two copies of the rule-based checker: the OLD one as it was at a git
commit (default 685a9c5, verifier version 3, when the whole checker was the one file
`src/patentflow/pipeline/verification.py`) and the NEW one from the files on disk. Since build
step 08 the rules live in the engine, `src/prooflayer/verify/rules.py`; that is the file the
NEW copy is made from, with PatentFlow's `check_fact_with` put around it. Both judge every
support item exactly the way the benchmark does (`evalbench.adapters.patentflow.judge_support`),
and the script prints, old beside new:

1. the 40 constructed items, by construction: clean ones passed, planted faults rejected, and
   every item whose verdict changed. "Clean" and "planted" are read from
   `provisional/support_ai_labels.jsonl` (label `supported` = clean). Those labels are AI-written
   and are used for nothing else.
2. the expert-labelled system outputs, split into items from DEVELOPMENT documents
   (`sampling/dev_docs_1.json`: the documents the fix was designed on) and items from all other
   documents. Only the second group says anything about the fix.
3. the unlabelled system outputs: how many verdicts changed, and in which direction.

A "pass" is the verdict `supported`: the only verdict that lets a statement into a report.

The other mode, used once to choose the size of the context window:

    .venv/bin/python benchmarks/evalbench/compare_verifier.py --windows

It tries 300, 600 and 1200 characters on the development items and the constructed items ONLY.
It never prints a figure for the other documents, so the choice cannot be tuned on them.

WHICH TWO VERSIONS. With no option the OLD checker is version 3 (from git) and the NEW one is
whatever is on disk. Two options choose others:

    --old 4            the frozen copy of version 4 (`frozen/rules_v4.py`, checksum-checked)
    --new 4            the same frozen copy as the NEW checker

    .venv/bin/python benchmarks/evalbench/compare_verifier.py --old 4         # 4 against disk
    .venv/bin/python benchmarks/evalbench/compare_verifier.py --new 4         # 3 against 4,
                                                   # the table of docs/evalbench/CHECKER-V4.md

Version 5 (rules E and F, docs/evalbench/CHECKER-V5.md) was shaped on the papers dataset, not
on this one. On this dataset it had one job: move nothing. `--old 4` is the check of that.

The output is the same on every run: no clock, no random number, ids in sorted order.
This script reads labels. It never writes one.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import re
import subprocess
import sys
import types
from collections import Counter
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.labels import expert_only, resolve
from evalbench.metrics import wilson_interval
from evalbench.schema import SupportItem, SupportLabelRecord

# The sibling module builds a fact the way the adapter does and runs a checker's source as its
# own module object; reuse it, do not copy it.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from checker_versions import (  # noqa: E402  (after the sys.path line)
    FROZEN,
    around_rules,
    frozen,
    frozen_source,
    judge,
    module_from_source,
)

ROOT = Path(__file__).resolve().parents[2]
CHECKER = "src/patentflow/pipeline/verification.py"  # where the OLD checker is in git history
RULES = "src/prooflayer/verify/rules.py"  # where the rules are now (build step 08)
OLD_COMMIT = "685a9c5"
DEV_DOCS = "sampling/dev_docs_1.json"
WINDOWS = (300, 600, 1200)
PASS = "supported"


# --------------------------------------------------------------------------- the two checkers


def old_source(commit: str) -> str:
    """The checker's source at a git commit, or the contents of a file if `commit` is a path."""
    if Path(commit).is_file():
        return Path(commit).read_text(encoding="utf-8")
    done = subprocess.run(
        ["git", "show", f"{commit}:{CHECKER}"], cwd=ROOT, capture_output=True, text=True
    )
    if done.returncode != 0:
        sys.exit(
            f"cannot read the old checker from git ({commit}): {done.stderr.strip()}\n"
            "The same file is kept as benchmarks/evalbench/frozen/verification_v3.py: "
            "pass that path with --old."
        )
    return done.stdout


def new_source() -> str:
    return (ROOT / RULES).read_text(encoding="utf-8")


def live_checker(
    source: str, name: str = "rules_new", **constants: object
) -> types.SimpleNamespace:
    """The new checker, built from a fresh copy of the engine's rule file.

    `constants` are set on the COPY before it is used (`CONTEXT_CHARS=300`, ...). They must be
    set there and nowhere else: the rule functions read the names of the module they were
    defined in. Setting one on `patentflow.pipeline.verification` would change nothing, and
    the script would go on printing figures as if the rule had been switched
    (`docs/prooflayer/DEBUGGING-NOTES.md`, note 2).

    What comes back has what `checker_versions.judge` and this script need from a checker:
    `check_fact`, `VERIFIER_VERSION`, `CONTEXT_CHARS`.
    """
    rules = module_from_source(name, source)
    unknown = sorted(set(constants) - set(rules.__dict__))
    if unknown:
        sys.exit(f"{RULES} has no constant named {unknown}: a switch would patch nothing")
    rules.__dict__.update(constants)
    return around_rules(rules)


def verdict(checker: types.ModuleType, item: SupportItem) -> str:
    return judge(checker, item).status.value


def failed_checks(verification) -> str:
    failed = [c.name for c in verification.checks if not c.passed]
    return ", ".join(failed) if failed else "none"


SWITCHES = {
    "A framing words": {"FRAMING_WORDS": frozenset()},
    "B abbreviations": {"_ABBREVIATION": re.compile(r"(?!)")},  # a pattern that never matches
    "B window": {"CONTEXT_CHARS": 300},
}
C_TRACE = "sentence around the quote"  # in the detail of the negation check
D_TRACE = "formula taken from the sentence"  # the start of the warning
E_CHECK = "names_supported"  # version 5: the check that fails when a name was exchanged
F_TRACE = "after the number"  # version 5: in the detail of the unit check
# The switches above undo rules A and B, the changes of version 4. They say something only
# when the OLD checker is older than version 4. With `--old 4` both checkers have A and B,
# and `compare` empties this list so that no version 5 change is put down to them.
_switches: dict[str, dict[str, object]] = dict(SWITCHES)


def with_rules_off(source: str, names: tuple[str, ...]) -> types.SimpleNamespace:
    """A fresh copy of the new checker with the named rules switched back to the old behaviour."""
    constants: dict[str, object] = {}
    for name in names:
        constants.update(SWITCHES[name])
    return live_checker(source, "rules_with_some_off", **constants)


def fired(result) -> list[str]:
    """Rules C, D, E and F leave a trace in the result itself."""
    out = []
    negation = next((c for c in result.checks if c.name == "negation_consistent"), None)
    if negation is not None and C_TRACE in negation.detail:
        out.append("C negation from the sentence")
    if any(w.startswith(D_TRACE) for w in result.warnings):
        out.append("D formula from the sentence")
    if any(c.name == E_CHECK and not c.passed for c in result.checks):
        out.append("E exchanged name")
    if any(c.name == "units_supported" and F_TRACE in c.detail for c in result.checks):
        out.append("F word after a number")
    return out


def rules_behind(item: SupportItem, source: str, new: types.ModuleType) -> str:
    """Which of the four changes (A, B, C, D) the new verdict of this item depends on.

    C and D leave a trace in the result. A and B are found by switching each one off in a fresh
    copy of the new checker and looking whether the verdict moves. When no single switch moves
    it, two rules each do the job alone: the pairs are tried, then all three.
    """
    result = judge(new, item)
    now = result.status.value
    rules = [name for name in _switches if verdict(with_rules_off(source, (name,)), item) != now]
    rules += fired(result)
    if rules:
        return "; ".join(rules)
    for size in (2, 3):
        for names in itertools.combinations(_switches, size):
            if verdict(with_rules_off(source, names), item) != now:
                return "either of: " + " / ".join(names)
    return "not attributed"


# --------------------------------------------------------------------------- the dataset


class Data:
    def __init__(self, folder: Path) -> None:
        items = read_jsonl(folder / "support_items.jsonl", SupportItem)
        self.constructed = [i for i in items if i.origin.kind == "constructed"]
        self.system = [i for i in items if i.origin.kind == "system_output"]
        ai = read_jsonl(folder / "provisional" / "support_ai_labels.jsonl", SupportLabelRecord)
        # Used ONLY to tell a clean constructed item from one with a planted fault.
        self.clean = {r.item_id for r in ai if r.label.value == PASS}
        labels_file = folder / "labels" / "support.jsonl"
        records = read_jsonl(labels_file, SupportLabelRecord) if labels_file.is_file() else []
        self.expert = {
            target[1]: str(r.value)
            for target, r in expert_only(resolve(records)).items()
            if target[0] == "support"
        }
        dev_file = folder / DEV_DOCS
        if not dev_file.is_file():
            sys.exit(f"{dev_file} is missing: the development documents must be named first")
        self.dev_docs = set(json.loads(dev_file.read_text(encoding="utf-8"))["doc_ids"])


def interval(successes: int, n: int) -> str:
    ci = wilson_interval(successes, n)
    if ci is None:
        return f"{successes} of {n} (no item, no interval)"
    return f"{successes} of {n} ({ci[0]:.3f} to {ci[1]:.3f})"


def row(label: str, old: str, new: str) -> None:
    print(f"  {label:<46} {old:<28} {new}")


# --------------------------------------------------------------------------- the three groups


def constructed_counts(data: Data, checker: types.ModuleType) -> tuple[int, int, int, int]:
    clean = [i for i in data.constructed if i.item_id in data.clean]
    planted = [i for i in data.constructed if i.item_id not in data.clean]
    passed = sum(verdict(checker, i) == PASS for i in clean)
    rejected = sum(verdict(checker, i) != PASS for i in planted)
    return passed, len(clean), rejected, len(planted)


def print_constructed(data: Data, old, new, source: str) -> None:
    print("1. Constructed items, by construction (no human label involved)")
    row("", "old", "new")
    o, n = constructed_counts(data, old), constructed_counts(data, new)
    row("clean items passed", f"{o[0]} of {o[1]}", f"{n[0]} of {n[1]}")
    row("planted faults rejected", f"{o[2]} of {o[3]}", f"{n[2]} of {n[3]}")
    changed = [i for i in data.constructed if verdict(old, i) != verdict(new, i)]
    print(f"  verdict changed: {len(changed)}")
    for item in sorted(changed, key=lambda i: i.item_id):
        kind = "clean" if item.item_id in data.clean else "PLANTED FAULT"
        print(
            f"    {item.item_id} ({kind}): {verdict(old, item)} -> {verdict(new, item)}"
            f" [{rules_behind(item, source, new)}]"
        )
    lost = [
        i
        for i in data.constructed
        if i.item_id not in data.clean and verdict(old, i) != PASS and verdict(new, i) == PASS
    ]
    print(f"  planted faults LOST by the new checker: {len(lost)}")
    for item in sorted(lost, key=lambda i: i.item_id):
        print(f"    {item.item_id}: let through by [{rules_behind(item, source, new)}]")
    passed_by_both = sorted(
        i.item_id
        for i in data.constructed
        if i.item_id not in data.clean and verdict(old, i) == PASS and verdict(new, i) == PASS
    )
    print(f"  planted faults passed by both: {', '.join(passed_by_both) or 'none'}")
    print()


def print_labelled(title: str, items: list[SupportItem], data: Data, old, new, source: str) -> None:
    print(title)
    n = len(items)
    accepted = [i for i in items if data.expert[i.item_id] == PASS]
    refused = [i for i in items if data.expert[i.item_id] != PASS]
    row("", "old", "new")
    row("items with an expert label (n)", str(n), str(n))
    row("labeller calls `supported`", str(len(accepted)), str(len(accepted)))
    row(
        "  of those, the checker passes",
        interval(sum(verdict(old, i) == PASS for i in accepted), len(accepted)),
        interval(sum(verdict(new, i) == PASS for i in accepted), len(accepted)),
    )
    row(
        "checker passes, labeller does NOT say supported",
        interval(sum(verdict(old, i) == PASS for i in refused), len(refused)),
        interval(sum(verdict(new, i) == PASS for i in refused), len(refused)),
    )
    wrong = sorted((i for i in refused if verdict(new, i) == PASS), key=lambda i: i.item_id)
    for item in wrong:
        was = verdict(old, item)
        why = "also passed by the old checker" if was == PASS else rules_behind(item, source, new)
        print(
            f"    PASSED AGAINST THE LABEL {item.item_id} (label {data.expert[item.item_id]}): "
            f"old {was} -> new {PASS} [{why}]"
        )
    changed = sorted(
        (i for i in items if verdict(old, i) != verdict(new, i)), key=lambda i: i.item_id
    )
    print(f"  verdict changed: {len(changed)}")
    for item in changed:
        print(
            f"    {item.item_id} (label {data.expert[item.item_id]}): "
            f"{verdict(old, item)} -> {verdict(new, item)} [{rules_behind(item, source, new)}]"
        )
    print()


def print_unlabelled(data: Data, old, new, source: str) -> None:
    items = [i for i in data.system if i.item_id not in data.expert]
    changed = [i for i in items if verdict(old, i) != verdict(new, i)]
    print("3. System outputs with no expert label (counts only: nobody has read these)")
    print(f"  items: {len(items)}; verdict changed: {len(changed)}")
    for (was, now), count in sorted(
        Counter((verdict(old, i), verdict(new, i)) for i in changed).items()
    ):
        print(f"    {was} -> {now}: {count}")
    on_dev = sum(i.doc_id in data.dev_docs for i in changed)
    print(
        f"  of the changed items, {on_dev} are from development documents"
        f" and {len(changed) - on_dev} from other documents"
    )
    print("  changed items by the rule the new verdict depends on (an item can count twice):")
    by_rule: Counter[str] = Counter()
    for item in changed:
        by_rule.update(rules_behind(item, source, new).split("; "))
    for rule, count in sorted(by_rule.items()):
        print(f"    {rule}: {count}")
    for name, checker in (("old", old), ("new", new)):
        counts = Counter(verdict(checker, i) for i in items)
        print(f"  {name} verdicts: " + ", ".join(f"{k} {counts[k]}" for k in sorted(counts)))
    print()


def is_frozen_number(text: str) -> bool:
    return text.isdigit() and int(text) in FROZEN


def compare(folder: Path, commit: str, new_version: str = "") -> None:
    data = Data(folder)
    if is_frozen_number(commit):
        old = frozen(int(commit))
        where = f"frozen copy {FROZEN[int(commit)][0].name}"
    else:
        old = module_from_source("checker_old", old_source(commit))
        where = f"file {commit}" if Path(commit).is_file() else f"git {commit}"
    if new_version:
        if not is_frozen_number(new_version) or FROZEN[int(new_version)][2] != "rules":
            sys.exit("--new takes the number of a frozen copy of the engine's rule file: 4")
        source = frozen_source(int(new_version))
        new_where = f"frozen copy {FROZEN[int(new_version)][0].name}"
    else:
        source = new_source()
        new_where = f"{RULES} on disk"
    new = live_checker(source)
    # See the comment at `_switches`: rules A and B are a difference only against version 3.
    _switches.clear()
    if old.VERIFIER_VERSION < 4:
        _switches.update(SWITCHES)
    print(f"Old checker: {where}, verifier version {old.VERIFIER_VERSION}")
    print(
        f"New checker: {new_where} (sha256 {hashlib.sha256(source.encode()).hexdigest()[:12]}),"
        f" verifier version {new.VERIFIER_VERSION}, context window {new.CONTEXT_CHARS}"
    )
    print(f"Dataset: {folder.name}; a pass is the verdict `{PASS}`; intervals are Wilson 95%")
    if old.VERIFIER_VERSION >= 4:
        # Said in the output itself, so that the table cannot be read as proof of a gain.
        print(
            "Note: the rules new since version 4 (E, F) were shaped on the papers dataset, not "
            "here. On this dataset they\nhad to leave every verdict as it was, and that was "
            "looked at while they were written: this table is a check, not evidence."
        )
    print()
    print_constructed(data, old, new, source)
    labelled = [i for i in data.system if i.item_id in data.expert]
    dev = [i for i in labelled if i.doc_id in data.dev_docs]
    held = [i for i in labelled if i.doc_id not in data.dev_docs]
    if old.VERIFIER_VERSION < 4:
        title_dev = (
            f"2a. Expert-labelled system outputs from the {len(data.dev_docs)} DEVELOPMENT"
            " documents (the fix was designed on these: not evidence)"
        )
        title_held = "2b. Expert-labelled system outputs from ALL OTHER documents (held out)"
    else:
        title_dev = (
            f"2a. Expert-labelled system outputs from the {len(data.dev_docs)} documents"
            " version 4 was designed on"
        )
        title_held = "2b. Expert-labelled system outputs from all other documents"
    print_labelled(title_dev, dev, data, old, new, source)
    print_labelled(title_held, held, data, old, new, source)
    print_unlabelled(data, old, new, source)
    everything = [*data.constructed, *data.system]
    results = {i.item_id: judge(new, i) for i in everything}
    traces = Counter(rule for r in results.values() for rule in fired(r))
    print(f"4. Rules C and D on all {len(everything)} items, whether or not the verdict moved")
    for rule in ("C negation from the sentence", "D formula from the sentence"):
        print(f"  {rule}: fired on {traces[rule]}")
    if new.VERIFIER_VERSION >= 5:
        print()
        print(f"5. Rules E and F on all {len(everything)} items, whether or not the verdict moved")
        for rule in ("E exchanged name", "F word after a number"):
            where_fired = sorted(i for i, r in results.items() if rule in fired(r))
            print(f"  {rule}: fired on {len(where_fired)}" + "".join(f" {i}" for i in where_fired))


# --------------------------------------------------------------------------- choosing the window


def windows(folder: Path) -> None:
    """Development items and constructed items only. Nothing from the other documents."""
    data = Data(folder)
    source = new_source()
    dev = [i for i in data.system if i.doc_id in data.dev_docs]
    dev_labelled = [i for i in dev if i.item_id in data.expert]
    accepted = [i for i in dev_labelled if data.expert[i.item_id] == PASS]
    refused = [i for i in dev_labelled if data.expert[i.item_id] != PASS]
    print("Context window, tried on development items and constructed items only")
    print(
        f"  development documents: {len(data.dev_docs)}; their system outputs: {len(dev)}"
        f" ({len(dev_labelled)} with an expert label, {len(accepted)} of them `supported`)"
    )
    header = (
        "window",
        "clean passed",
        "planted rejected",
        "dev: passes of accepted",
        "dev: passes of refused",
        "dev unlabelled passed",
    )
    print("  " + " | ".join(header))
    before: dict[str, str] = {}
    for size in WINDOWS:
        checker = live_checker(source, f"rules_window_{size}", CONTEXT_CHARS=size)
        c = constructed_counts(data, checker)
        unlabelled = [i for i in dev if i.item_id not in data.expert]
        cells = (
            str(size),
            f"{c[0]} of {c[1]}",
            f"{c[2]} of {c[3]}",
            f"{sum(verdict(checker, i) == PASS for i in accepted)} of {len(accepted)}",
            f"{sum(verdict(checker, i) == PASS for i in refused)} of {len(refused)}",
            f"{sum(verdict(checker, i) == PASS for i in unlabelled)} of {len(unlabelled)}",
        )
        print("  " + " | ".join(cells))
        now = {i.item_id: verdict(checker, i) for i in [*data.constructed, *dev]}
        moved = sorted(k for k in now if before and before[k] != now[k])
        for item_id in moved:
            print(f"      {item_id}: {before[item_id]} -> {now[item_id]} at {size}")
        before = now


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", type=Path, default=ROOT / "datasets" / "patent-chem-v1")
    parser.add_argument(
        "--old",
        default=OLD_COMMIT,
        help="the old checker: a git commit, a file that holds it, or 3 or 4 for a frozen copy",
    )
    parser.add_argument("--new", default="", help="4: use the frozen copy of version 4 as NEW")
    parser.add_argument("--windows", action="store_true", help="try the three context windows")
    args = parser.parse_args(argv)
    if args.windows:
        windows(args.dataset)
    else:
        compare(args.dataset, args.old, args.new)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
