"""Guards on words, not on code: CI step names and how the old AI-label figure is presented.

Why test documentation at all? Because the mistake these tests prevent is a quiet one. Nobody
"breaks" a README; somebody pastes a number into it. A figure measured on AI-written labels
that sits in a document without its warning reads, a month later, as a result.

The checks are plain text searches on purpose: they need no YAML or Markdown library, so they
run on a clean install, and a learner can read every line of them.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"

# The citation precision the verifier reaches on the 40 AI-labelled items. If the verifier
# changes and this figure moves, the documents will carry a new number and this constant must
# follow it: the test then fails with "figure not found anywhere", which is the reminder.
OLD_FIGURE = "0.909"
# How far (in lines, either side) the warning may be from the figure and still count as
# "next to it". Three lines is one short paragraph.
NEAR = 3
WARNING_WORDS = ("provisional", "ai-written", "written by an ai", "change detector")


def step_names(workflow_text: str) -> list[str]:
    """The `name:` of every step, in order. A step without a name is not listed."""
    names = []
    for line in workflow_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- name:"):
            names.append(stripped.removeprefix("- name:").strip())
    return names


def lines_missing_the_warning(text: str) -> list[int]:
    """Line numbers (from 1) where the old figure appears with no warning word near it."""
    lines = text.splitlines()
    missing = []
    for i, line in enumerate(lines):
        if OLD_FIGURE not in line:
            continue
        around = " ".join(lines[max(0, i - NEAR) : i + NEAR + 1]).lower()
        if not any(word in around for word in WARNING_WORDS):
            missing.append(i + 1)
    return missing


def tracked_markdown() -> list[Path]:
    """Every Markdown file git tracks. Untracked notes (the session card) are not ours to judge."""
    out = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [ROOT / name for name in out.splitlines() if name]


def test_step_names_by_hand():
    # Worked by hand: two named steps, one unnamed `run:` step that must not be listed.
    text = "steps:\n  - name: Install\n    run: pip install .\n  - run: pytest\n  - name: Lint\n"
    assert step_names(text) == ["Install", "Lint"]


def test_ci_runs_evalbench_validate_run_and_report():
    text = WORKFLOW.read_text(encoding="utf-8")
    for command in (
        "evalbench validate --dataset datasets/patent-chem-v1",
        "evalbench run --dataset datasets/patent-chem-v1",
        "evalbench report ",
    ):
        assert f"run: {command}" in text, f"CI no longer runs `{command.strip()}`"


def test_ci_has_no_performance_gate_on_evalbench():
    # `evalbench` has no flag that fails a run on a score, and CI must not add one by piping the
    # result into a threshold check. No expert label exists: no gate is defensible yet.
    for line in WORKFLOW.read_text(encoding="utf-8").splitlines():
        if "evalbench" in line and line.strip().startswith("run:"):
            assert "--min" not in line and "threshold" not in line.lower(), line


def test_the_old_precision_step_is_named_a_change_detector():
    text = WORKFLOW.read_text(encoding="utf-8")
    lines = text.splitlines()
    # Find the step by what it runs, then read the name on the line above it.
    at = next(i for i, line in enumerate(lines) if "patentflow.evaluation.metrics" in line)
    name = lines[at - 1].lower()
    assert "name:" in name, "the precision step lost its name"
    assert "change detector" in name
    assert "ai-written labels" in name
    assert "not validated performance" in name


def test_lines_missing_the_warning_by_hand():
    # Line 1 has the figure and no warning within three lines: reported.
    # Line 9 has the figure and the word "provisional" two lines below: not reported.
    text = "\n".join(
        [
            f"precision {OLD_FIGURE}",  # 1
            "",
            "",
            "",
            "",  # 5: far enough from line 9 that its warning does not reach line 1
            "",
            "",
            "",
            f"precision {OLD_FIGURE} again",  # 9
            "",
            "these labels are provisional",  # 11
        ]
    )
    assert lines_missing_the_warning(text) == [1]


def test_the_old_figure_never_appears_without_its_warning():
    found_somewhere = False
    problems = []
    for path in tracked_markdown():
        text = path.read_text(encoding="utf-8")
        if OLD_FIGURE in text:
            found_somewhere = True
        for line_number in lines_missing_the_warning(text):
            problems.append(f"{path.relative_to(ROOT)}:{line_number}")
    assert found_somewhere, "figure not found anywhere: has it changed? update OLD_FIGURE"
    assert problems == [], (
        f"{OLD_FIGURE} is measured on AI-written labels; say so within {NEAR} lines: {problems}"
    )
