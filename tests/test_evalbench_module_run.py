"""`python -m evalbench ...` must do exactly what the installed `evalbench` command does.

Why it matters: the documents write commands both ways, and a script that runs under another
interpreter has only `python -m`. Before `src/evalbench/__main__.py` existed, Python answered
"No module named evalbench.__main__; 'evalbench' is a package and cannot be directly executed".

The tests start a real second Python, because that is the only way to see what `-m` does.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASET = "datasets/papers-mini-v0"  # the small one: validating it takes about a second


def run_module(*arguments: str) -> subprocess.CompletedProcess[str]:
    # sys.executable is the Python running this test, so the second one has the same packages.
    return subprocess.run(
        [sys.executable, "-m", "evalbench", *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_python_dash_m_evalbench_runs_the_command_line():
    done = run_module("validate", "--dataset", DATASET)
    assert "No module named" not in done.stderr, done.stderr
    assert done.returncode == 0, done.stdout + done.stderr
    assert "problems: 0" in done.stdout


def test_it_prints_and_returns_what_the_function_behind_the_command_does(capsys):
    from evalbench.cli import main

    code = main(["validate", "--dataset", str(ROOT / DATASET)])
    in_process = capsys.readouterr().out
    done = run_module("validate", "--dataset", DATASET)
    assert (done.returncode, done.stdout) == (code, in_process)


def test_a_wrong_argument_ends_with_the_same_exit_code_as_the_command():
    # argparse ends the program with code 2 and a usage text on a command it does not know.
    done = run_module("no-such-command")
    assert done.returncode == 2
    assert "usage: evalbench" in done.stderr
