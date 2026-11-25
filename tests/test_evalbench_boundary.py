"""EvalBench must not depend on the application it tests, except through one adapter file.

This is what keeps the harness reusable for other document types: if a metric or the schema
ever reached into PatentFlow, pointing the harness at another system would mean rewriting it.
"""

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "evalbench"
ALLOWED = {PACKAGE / "adapters" / "patentflow.py"}
APPLICATION = "patentflow"


def imported_modules(path: Path) -> set[str]:
    """Top-level names of everything a Python file imports, read without running it."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_only_the_adapter_imports_the_application():
    files = sorted(PACKAGE.rglob("*.py"))
    assert files, "evalbench package not found"
    offenders = [
        str(f.relative_to(PACKAGE))
        for f in files
        if f not in ALLOWED and APPLICATION in imported_modules(f)
    ]
    assert offenders == [], f"these files import {APPLICATION}: {offenders}"


def test_the_check_can_fail(tmp_path):
    # Prove the detector sees both import spellings, so an empty result above means something.
    f = tmp_path / "leaky.py"
    f.write_text("import patentflow.schemas\nfrom patentflow.pipeline import verification\n")
    assert imported_modules(f) == {"patentflow"}
    f.write_text("from . import patentflow_notes\nimport json\n")
    assert imported_modules(f) == {"json"}
