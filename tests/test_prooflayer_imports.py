"""Who may import whom (CONTRACT rule 4), and whether the `[prooflayer]` extra is complete.

The three packages in `src/` have one allowed direction of dependency:

    patentflow  --->  prooflayer        (the application is built ON the engine)
    evalbench   --->  a system, but only from inside evalbench/adapters/
    prooflayer  --->  neither of them

Why it matters: the day the engine reaches into PatentFlow for a helper, it stops being an
engine that another application could use, and EvalBench stops measuring it from outside.
An import is one easy line, so the rule is checked by a test and not by good intentions.
"""

import ast
import subprocess
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "src" / "prooflayer"
HARNESS = ROOT / "src" / "evalbench"
FORBIDDEN_IN_ENGINE = {"patentflow", "evalbench", "prooflayer_cloud"}
SYSTEMS = {"patentflow", "prooflayer", "prooflayer_cloud"}


def imported_modules(path: Path) -> set[str]:
    """Top-level names of everything a Python file imports, read without running the file.

    `ast.walk` visits the whole file, so an import hidden inside a function is seen as well.
    """
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def offenders(folder: Path, forbidden: set[str], allowed_under: Path | None = None) -> list[str]:
    found = []
    for path in sorted(folder.rglob("*.py")):
        if allowed_under is not None and allowed_under in path.parents:
            continue
        bad = imported_modules(path) & forbidden
        if bad:
            found.append(f"{path.relative_to(ROOT)} imports {sorted(bad)}")
    return found


def test_the_engine_imports_no_application_and_no_harness():
    assert list(ENGINE.rglob("*.py")), "prooflayer package not found"
    assert offenders(ENGINE, FORBIDDEN_IN_ENGINE) == []


def test_the_harness_imports_a_system_only_inside_its_adapters_folder():
    assert offenders(HARNESS, SYSTEMS, allowed_under=HARNESS / "adapters") == []


def test_the_check_can_fail(tmp_path):
    # An empty list above only means something if the detector is able to find an offender.
    engine = tmp_path / "prooflayer"
    (engine / "verify").mkdir(parents=True)
    (engine / "verify" / "rules.py").write_text(
        "import json\n\ndef check():\n    from patentflow.pipeline import verification\n"
    )
    (engine / "fine.py").write_text("from . import patentflow_notes\nimport evalbench_like\n")
    found = [
        f"{p.relative_to(tmp_path)} imports {sorted(imported_modules(p) & FORBIDDEN_IN_ENGINE)}"
        for p in sorted(engine.rglob("*.py"))
        if imported_modules(p) & FORBIDDEN_IN_ENGINE
    ]
    assert found == ["prooflayer/verify/rules.py imports ['patentflow']"]


def test_importing_the_engine_loads_no_application_and_no_harness():
    # Reading the source catches `import x`. It cannot catch an import done by name at run time
    # (importlib.import_module("patentflow")). So also import the engine in a fresh Python and
    # look at what actually got loaded.
    modules = sorted(
        ".".join(p.relative_to(ENGINE.parent).with_suffix("").parts)
        for p in ENGINE.rglob("*.py")
        if p.name != "__init__.py"
    )
    code = (
        "import importlib, sys\n"
        f"for name in {modules!r}: importlib.import_module(name)\n"
        f"print(sorted(m for m in sys.modules if m.split('.')[0] in {sorted(FORBIDDEN_IN_ENGINE)!r}))\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def _requirement_name(requirement: str) -> str:
    """'onnxruntime>=1.17' -> 'onnxruntime'. Names compare lower-case with '-' for '_'."""
    name = requirement
    for mark in "<>=!~[; ":
        name = name.split(mark)[0]
    return name.strip().lower().replace("_", "-")


def test_everything_the_engine_imports_is_declared_in_pyproject():
    # A clean clone installs what pyproject.toml lists and nothing else. A package that happens
    # to be in this machine's virtual environment for another reason would hide a missing line
    # until the day somebody else installs the project.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extra = project["optional-dependencies"]["prooflayer"]
    declared = {_requirement_name(r) for r in [*project["dependencies"], *extra]}

    used = set().union(*(imported_modules(p) for p in ENGINE.rglob("*.py")))
    third_party = used - set(sys.stdlib_module_names) - {"prooflayer", "__future__"}
    assert third_party, "the engine imports no third-party package at all? check the scan"

    provided_by = packages_distributions()  # import name -> the packages that provide it
    undeclared = {}
    for module in sorted(third_party):
        providers = {d.lower().replace("_", "-") for d in provided_by.get(module, [])}
        if not providers & declared:
            undeclared[module] = sorted(providers) or "not installed"
    assert undeclared == {}, f"imported by src/prooflayer but not in pyproject.toml: {undeclared}"
