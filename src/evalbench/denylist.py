"""Keep private examining material out of the repository.

Two layers, because the repository must not contain the list of things it is forbidden to
contain:

1. Generic rules, written here, that give nothing away: forbidden file names and folder
   names, and the text markers that only private notes carry. These run everywhere,
   including in CI.
2. A private list of terms (application numbers on the owner's docket, names) kept in a file
   OUTSIDE the repository. It is read when present and skipped, loudly, when absent. CI does
   not have it, so this layer protects the machine where a leak would actually start.

A finding never repeats the private term it matched. It gives the line of the private file
the term is on, so the owner can look it up without the term being printed or logged.

Usage:  python -m evalbench.denylist            scan the files git tracks
        python -m evalbench.denylist --history  also scan every past commit
"""

from __future__ import annotations

import argparse
import gzip
import os
import re
import subprocess
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

PRIVATE_LIST_ENV = "EVALBENCH_PRIVATE_DENYLIST"
DEFAULT_PRIVATE_LIST = Path.home() / ".config" / "patentflow" / "evalbench_denylist.txt"

# File names that must never be tracked, wherever they sit.
FORBIDDEN_BASENAMES = frozenset({"CLAUDE.md", "CLAUDE.archive.md"})
# Folder or file-name fragments that mark private working material (matched case-blind).
FORBIDDEN_PATH_PARTS = ("patent-docket", "examiner_note", ".claude/")
# Text that only private notes contain (matched case-blind).
FORBIDDEN_TEXT = ("patent-docket", "examiner_note")

# These files have to spell the markers out in order to look for them.
SELF = frozenset({"src/evalbench/denylist.py", "tests/test_evalbench_denylist.py"})


@dataclass(frozen=True)
class Finding:
    where: str  # "path" or "path:line" or "commit <hash>"
    rule: str  # which rule fired; never the private term itself

    def __str__(self) -> str:
        return f"{self.where}: {self.rule}"


@dataclass(frozen=True)
class PrivateTerm:
    line_no: int  # line in the private file, for the owner to look up
    pattern: re.Pattern[str]


def _term_pattern(term: str) -> re.Pattern[str]:
    """An 8-digit application number is matched in every way it is usually written.

    18123456, 18/123,456 and 18/123456 are the same number. The digits on either side must
    not continue, so a longer number that merely contains it does not match.
    """
    if re.fullmatch(r"\d{8}", term):
        series, mid, end = term[:2], term[2:5], term[5:]
        return re.compile(rf"(?<!\d){series}\s?/?\s?{mid},?{end}(?!\d)")
    if term.isdigit():
        # Any other number (an art unit number has four digits) must stand on its own. Without
        # the digit guards it would match inside every application number that contains it.
        return re.compile(rf"(?<!\d){term}(?!\d)")
    return re.compile(re.escape(term), re.IGNORECASE)


def load_private_terms(path: Path | None = None) -> list[PrivateTerm] | None:
    """Read the private list. Returns None when there is no such file (as in CI)."""
    path = path or Path(os.environ.get(PRIVATE_LIST_ENV, DEFAULT_PRIVATE_LIST))
    if not path.is_file():
        return None
    terms = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        term = line.strip()
        if term and not term.startswith("#"):
            terms.append(PrivateTerm(line_no, _term_pattern(term)))
    return terms


def check_path(rel_path: str) -> list[Finding]:
    low = rel_path.lower()
    out = []
    if Path(rel_path).name in FORBIDDEN_BASENAMES:
        out.append(Finding(rel_path, "file name is on the forbidden list"))
    for part in FORBIDDEN_PATH_PARTS:
        if part in low:
            out.append(Finding(rel_path, f"path contains '{part}'"))
    return out


def check_text(where: str, text: str, private: list[PrivateTerm] | None) -> list[Finding]:
    out = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        low = line.lower()
        for marker in FORBIDDEN_TEXT:
            if marker in low:
                out.append(Finding(f"{where}:{line_no}", f"text contains '{marker}'"))
        for term in private or ():
            if term.pattern.search(line):
                out.append(
                    Finding(
                        f"{where}:{line_no}", f"private term (private list line {term.line_no})"
                    )
                )
    return out


def tracked_files(root: Path) -> list[str] | None:
    """The files git tracks, or None when `root` is not a git checkout."""
    try:
        done = subprocess.run(
            ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]


def _readable_bytes(target: Path) -> bytes:
    """The file's bytes, unpacked first when it is a gzip file.

    A compressed file read as it is on disk is noise: a private term inside it would never
    match and the scan would say "findings: 0" without having looked. The committed corpus
    is such a file, so it is unpacked here before the rules are applied.
    """
    data = target.read_bytes()
    if target.suffix == ".gz":
        try:
            return gzip.decompress(data)
        except (OSError, EOFError, zlib.error):
            pass  # named .gz but not gzip: fall through and scan it as it is
    return data


def scan_tree(
    root: Path, files: list[str], private: list[PrivateTerm] | None, generic: bool = True
) -> list[Finding]:
    """Scan the given files under `root`. `generic=False` checks the private list only."""
    out: list[Finding] = []
    for rel in files:
        if generic:
            out.extend(check_path(rel))
        target = root / rel
        if not target.is_file():
            continue
        text = _readable_bytes(target).decode("utf-8", "replace")
        found = check_text(rel, text, private)
        if rel in SELF or not generic:
            found = [f for f in found if f.rule.startswith("private term")]
        out.extend(found)
    return out


def scan_history(root: Path, private: list[PrivateTerm] | None) -> list[Finding]:
    """Scan every line ever added in any commit, and every path ever tracked."""
    out: list[Finding] = []
    names = subprocess.run(
        ["git", "log", "--all", "--name-only", "--pretty=format:"],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8", "replace")
    for rel in sorted({n for n in names.splitlines() if n}):
        out.extend(Finding(f"history path {f.where}", f.rule) for f in check_path(rel))

    proc = subprocess.Popen(
        ["git", "log", "--all", "-p", "--no-color", "--pretty=format:commit %h"],
        cwd=root,
        stdout=subprocess.PIPE,
    )
    assert proc.stdout is not None
    commit, current = "?", ""
    for raw in proc.stdout:
        line = raw.decode("utf-8", "replace").rstrip("\n")
        if line.startswith("commit "):
            commit = line.split()[1]
        elif line.startswith("+++ b/"):
            current = line[6:]
        elif line.startswith("+") and not line.startswith("+++"):
            found = check_text(f"commit {commit} {current}", line[1:], private)
            if current in SELF:
                found = [f for f in found if f.rule.startswith("private term")]
            # check_text numbers lines from 1 within the text it is given; drop that suffix
            out.extend(Finding(f.where.rsplit(":", 1)[0], f.rule) for f in found)
    proc.wait()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--history", action="store_true", help="also scan every past commit")
    ap.add_argument("--root", type=Path, default=Path.cwd())
    args = ap.parse_args(argv)

    files = tracked_files(args.root)
    if files is None:
        print("not a git checkout: nothing to scan", file=sys.stderr)
        return 2
    private = load_private_terms()
    if private is None:
        print("private deny-list not found: generic rules only")
    else:
        print(f"private deny-list loaded: {len(private)} terms")

    findings = scan_tree(args.root, files, private)
    print(f"tracked files scanned: {len(files)}; findings: {len(findings)}")
    if args.history:
        past = scan_history(args.root, private)
        print(f"history scanned; findings: {len(past)}")
        findings += past
    for f in findings:
        print(" ", f)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
