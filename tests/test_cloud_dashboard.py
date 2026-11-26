"""The evaluation dashboard's API: admin only, and it shows what the result files say.

The result files here are REAL EvalBench output: the runner is run on the tiny dataset of
`tests/evalbench_dummy.py` (seven made-up items), and each run is registered in a folder the
way `evalbench run` does it. The service is then pointed at that folder.

The five runs, by name:

    scored     expert labels AND a label facts file: an expert score with its limits
    bare       the same run WITHOUT the facts file: an expert score in the file, no limits
    strict     a second system (calls everything unsupported), with the facts file
    awaiting   a dataset with no expert label at all
    recorded   three repeats of a scripted "model" with a made-up price table

HAND-WORKED, from the docstring of `tiny_label_facts`: the dummy passes 1 of 1 clean items and
rejects 1 of 2 planted faults; the labeller caught 1 of 1 read-only faults; 1 of 5 labels is AI-led.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest
from evalbench_dummy import (
    DummyAdapter,
    add_expert_labels,
    add_relevance_judge_labels,
    build_tiny_dataset,
    tiny_label_facts,
)
from pydantic import ValidationError
from test_evalbench_compare import StrictDummy
from test_evalbench_recorded import PRICES, Scripted

from evalbench.compare import compare
from evalbench.pools import build_pools, freeze_questions
from evalbench.recorded import run_recorded
from evalbench.registry import find, register
from evalbench.runner import run, write_result
from prooflayer_cloud import dashboard as d

SOURCE = Path(d.__file__)


class Results:
    """The folder the service reads, and what was put into it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.index = folder / "index.jsonl"
        self.ids: dict[str, str] = {}

    def keep(self, name: str, result: dict, second: int | None = None) -> str:
        if second is not None:
            # A run id is made from the start time to the second. The runs here are made in
            # the same second, so each gets its own time or two of them would share an id.
            result["created_at"] = f"2026-01-01T00:00:{second:02d}+00:00"
        path = write_result(result, self.folder.parent / f"{name}.json")
        self.ids[name] = register(result, path, self.index)["id"]
        return self.ids[name]

    def file(self, name: str) -> dict:
        return json.loads((self.folder / f"{self.ids[name]}.json").read_text(encoding="utf-8"))


@pytest.fixture
def results(tmp_path) -> Results:
    labelled = build_tiny_dataset(tmp_path / "ds")
    add_expert_labels(labelled)
    assert freeze_questions(labelled, confirm=True)[0] == 0
    build_pools(labelled, DummyAdapter(), k=2)
    add_relevance_judge_labels(labelled)
    facts = tiny_label_facts(labelled)
    unlabelled = build_tiny_dataset(tmp_path / "plain" / "ds")
    assert freeze_questions(unlabelled, confirm=True)[0] == 0

    made = Results(tmp_path / "runs")
    made.keep("scored", run(labelled, DummyAdapter(), k=2, label_facts=facts), 1)
    made.keep("bare", run(labelled, DummyAdapter(), k=2), 2)
    made.keep("strict", run(labelled, StrictDummy(), k=2, label_facts=facts), 3)
    made.keep("awaiting", run(unlabelled, DummyAdapter(), k=2), 4)
    made.keep(
        "recorded",
        run_recorded(unlabelled, Scripted(), repeats=3, quantisation="Q4_K_M", prices=PRICES),
    )
    return made


@pytest.fixture
def cloud(make_cloud, results):
    return make_cloud(eval_dir=results.folder)


@pytest.fixture
def admin(cloud):
    _, client, headers = cloud.admin()
    return lambda path, **params: client.get(
        f"/v1/admin/eval/{path}", headers=headers, params=params
    )


def figures(node: object) -> list[dict]:
    """Every figure in a response body, wherever it sits."""
    if isinstance(node, dict):
        mine = [node] if {"key", "measured_against", "fmt"} <= set(node) else []
        return mine + [f for value in node.values() for f in figures(value)]
    if isinstance(node, list):
        return [f for value in node for f in figures(value)]
    return []


def numbers(node: object) -> set[float]:
    """Every number anywhere in a result file."""
    if isinstance(node, dict):
        return set().union(*(numbers(v) for v in node.values()))
    if isinstance(node, list):
        return set().union(*(numbers(v) for v in node))
    return {node} if isinstance(node, int | float) and not isinstance(node, bool) else set()


def by_key(body: dict) -> dict[str, dict]:
    return {f["key"]: f for f in figures(body)}


# ------------------------------------------------------------- rule 2: a value, or words


def test_a_figure_with_no_value_must_say_why_in_words():
    common = {"key": "k", "label": "l", "measured_against": "expert", "fmt": "share"}
    with pytest.raises(ValidationError, match="no value and no words"):
        d.FigureOut(**common)
    with pytest.raises(ValidationError, match="no value and no words"):
        d.FigureOut(**common, words="   ")
    with pytest.raises(ValidationError, match="a value AND words"):
        d.FigureOut(**common, value=0.0, words="awaiting expert labels")
    assert d.FigureOut(**common, words="awaiting expert labels").value is None


def test_a_count_out_of_nothing_is_undefined_not_zero():
    figure = d._count("k", "l", "by construction", 0, 0)
    assert figure.value is None and figure.words == "undefined: nothing to measure"
    assert d._count("k", "l", "by construction", 0, 3).value == 0  # a real 0 of 3 stays a 0
    assert d._count("k", "l", "by construction", None, 3).words == "not in the result file"
    # True is an `int` in Python. It is not a number of dollars.
    assert d._copied("k", "l", "measured", "usd", True, "not measured").value is None


def test_no_expert_labels_reads_awaiting_expert_labels_and_no_zero(admin, results):
    body = admin(f"runs/{results.ids['awaiting']}").json()
    accuracy = by_key(body)["support.expert.accuracy"]
    assert accuracy["value"] is None and accuracy["words"] == "awaiting expert labels"
    assert body["expert"]["status"] == "awaiting expert labels"
    assert [f for f in figures(body["expert"]["figures"]) if f["value"] is not None] == []
    # Retrieval against expert grades: no grade exists, so the recall is words too.
    block = body["retrieval"]["expert"]
    assert block["status"] == "awaiting expert labels"
    assert all(r["recall"]["value"] is None and r["recall"]["words"] for r in block["retrievers"])


# ----------------------------------------- rule 3: no expert figure without its limits


def test_an_expert_score_comes_with_the_limits_the_file_records(admin, results):
    body = admin(f"runs/{results.ids['scored']}").json()
    file = results.file("scored")["citation_verification"]["expert"]
    accuracy = by_key(body)["support.expert.accuracy"]
    assert accuracy["value"] == file["accuracy"]
    assert [accuracy["low"], accuracy["high"]] == file["accuracy_interval"]
    assert accuracy["of"] == file["n"] == 5

    limits = body["expert"]["limits"]
    assert limits["limits"] == file["beside_the_score"]["limits"]
    shown = {f["key"]: (f["value"], f["of"]) for f in figures(limits)}
    assert shown == {
        "limits.controls.clean_passed": (1, 1),
        "limits.controls.planted_rejected": (1, 2),
        "limits.attention.read_only_first_pass": (1, 1),
        "limits.attention.read_only_final": (1, 1),
        "limits.attention.announced": (1, 1),
        "limits.ai_led": (1, 5),
    }
    assert body["expert"]["withheld"] is None


def test_an_expert_score_without_limits_in_the_file_is_withheld_with_the_reason(admin, results):
    file = results.file("bare")["citation_verification"]["expert"]
    assert file["n"] == 5 and file["accuracy"] is not None  # the score IS in the file
    assert file["beside_the_score"]["status"] != "recorded"  # and nothing stands beside it

    answer = admin(f"runs/{results.ids['bare']}")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["expert"]["limits"] is None
    assert "not shown" in body["expert"]["withheld"]
    assert body["expert"]["labelled_items"] == 5  # that labels exist is said; the score is not
    expert = [f for f in figures(body) if f["measured_against"] == "expert"]
    assert expert and all(f["value"] is None and f["words"] for f in expert)
    score = [f for f in expert if f["key"].startswith(("support.expert.", "judge.kappa."))]
    assert score and all("not shown" in f["words"] for f in score)
    # The number itself is nowhere in what was sent.
    assert str(file["accuracy"]) not in answer.text


def test_the_response_model_refuses_an_expert_figure_without_limits(cloud, results):
    """The second lock: if the code above ever forgot to withhold, the body could not be built."""
    good = d.read_run(d.EvalFolder(results.folder), results.ids["scored"])
    body = good.model_dump()
    body["expert"]["limits"] = None
    with pytest.raises(ValidationError, match="without the limits beside them"):
        d.RunOut.model_validate(body)

    two = d.compare_runs(d.EvalFolder(results.folder), results.ids["scored"], results.ids["strict"])
    body = two.model_dump()
    body["b"]["limits"] = None
    with pytest.raises(ValidationError, match="without the limits beside them"):
        d.ComparisonOut.model_validate(body)


JUDGE_GROUPS = {"all_expert_labels": {"n": 5, "kappa": 0.5, "kappa_interval": [0.25, 0.75]}}


def test_the_judges_agreement_with_the_expert_is_an_expert_figure_too(admin, results):
    """Found on the real result files (docs/cloud/DEBUGGING-NOTES.md, note 25).

    A system with no support checker of its own (a retriever) has no expert score and so no
    limits in its result. The same result still holds the LLM judge's kappa AGAINST THE EXPERT
    LABELS. That is an expert figure with nothing beside it: it must be words, not a number.
    The two result files here are the `scored` run with two blocks rewritten BY HAND to the
    shape of those real files; the tiny dataset has no judge labels to make them from.
    """
    with_limits = results.file("scored")
    with_limits["citation_verification"]["llm_judge"] = {
        "status": "calibrated",
        "verdict": "FAIL",
        "kappa_min": 0.7,
        "groups": JUDGE_GROUPS,
    }
    shown = admin(f"runs/{results.keep('judged', with_limits, 11)}").json()
    kappa = by_key(shown)["judge.kappa.all_expert_labels"]
    assert (kappa["value"], kappa["low"], kappa["high"], kappa["of"]) == (0.5, 0.25, 0.75, 5)
    assert kappa["measured_against"] == "expert" and shown["expert"]["limits"] is not None
    assert shown["provisional"]["judge"]["verdict"] == "FAIL"

    no_checker = results.file("judged")
    no_checker["citation_verification"]["expert"] = {
        "status": "not run",
        "n": 0,
        "reason": "adapter 'retriever' has no support judge",
        "beside_the_score": {"status": "not recorded", "reason": "no support verdicts in this run"},
    }
    answer = admin(f"runs/{results.keep('no_checker', no_checker, 12)}")
    assert answer.status_code == 200, answer.text
    kappa = by_key(answer.json())["judge.kappa.all_expert_labels"]
    assert kappa["value"] is None
    assert (
        kappa["words"]
        == "not shown: nothing recorded to read beside it (no support verdicts in this run)"
    )
    assert (
        answer.json()["expert"]["withheld"] is None
    )  # no expert SCORE was withheld: there is none


# ----------------------------------------------------- rule 1: nothing is worked out here


def test_every_number_shown_for_a_run_is_a_number_in_its_result_file(admin, results):
    for name in ("scored", "strict", "awaiting", "recorded"):
        body = admin(f"runs/{results.ids[name]}").json()
        in_file = numbers(results.file(name))
        shown = figures(body)
        assert len(shown) >= 5, name
        for figure in shown:
            for field in ("value", "low", "high", "of", "repeats"):
                assert figure[field] is None or figure[field] in in_file, (
                    name,
                    figure["key"],
                    field,
                )
            for value in figure["values"] or []:
                assert value is None or value in in_file, (name, figure["key"])


def test_the_dashboard_module_does_no_arithmetic():
    """Read the source: no division, product, difference or sum, no rounding, no mean."""
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        # `int | float` inside isinstance() is the one operator the module uses.
        if isinstance(node, ast.BinOp) and not isinstance(node.op, ast.BitOr):
            found.append(f"line {node.lineno}: operator {type(node.op).__name__}")
        if isinstance(node, ast.AugAssign):
            found.append(f"line {node.lineno}: augmented assignment")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in {"round", "sum", "min", "max", "abs", "divmod", "pow", "float"}:
                found.append(f"line {node.lineno}: {node.func.id}()")
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = {a.name for a in node.names} | {getattr(node, "module", None)}
            if names & {"math", "statistics", "numpy"}:
                found.append(f"line {node.lineno}: imports {sorted(n for n in names if n)}")
    assert found == []


def test_the_dashboard_takes_evalbenchs_reader_and_nothing_that_runs_a_system():
    """The one file of the service that imports the harness (docs/DECISIONS.md entry 30)."""
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    taken = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("evalbench")
    }
    # No adapter (an adapter is what imports a system) and nothing that calls a model.
    assert taken == {
        "evalbench.compare",
        "evalbench.io",
        "evalbench.registry",
        "evalbench.report",
        "evalbench.runner",
    }
    # And loading the whole service loads no application. A fresh process, because this test
    # process has long since imported `patentflow` for other tests.
    loaded = subprocess.run(
        [
            sys.executable,
            "-c",
            "import prooflayer_cloud.app, sys; print(sorted(m for m in sys.modules if m.split('.')[0] == 'patentflow'))",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert loaded.stdout.strip() == "[]"


# ------------------------------------------------------------------------- the sections


def test_the_controls_are_by_construction_and_the_provisional_section_is_marked(admin, results):
    body = admin(f"runs/{results.ids['scored']}").json()
    controls = {f["key"]: f for f in body["controls"]["figures"]}
    assert (controls["support.controls.clean_passed"]["value"], 1) == (1, 1)
    planted = controls["support.controls.planted_rejected"]
    assert (planted["value"], planted["of"], planted["measured_against"]) == (
        1,
        2,
        "by construction",
    )
    assert body["controls"]["planted_passed"] == ["s2"]

    assert body["provisional"]["provisional"] is True
    assert "not expert" in body["provisional"]["warning"]
    assert body["provisional"]["judge"]["provisional"] is True
    assert body["provisional"]["judge"]["status"]  # words, whatever the file says


def test_retrieval_shows_the_judged_share_and_keeps_the_two_kinds_apart(admin, results):
    body = admin(f"runs/{results.ids['scored']}").json()
    file = results.file("scored")
    provisional = body["retrieval"]["provisional"]
    assert (
        provisional["provisional"] is True and provisional["measured_against"] == "provisional AI"
    )
    assert provisional["warning"] == file["retrieval_provisional"]["warning"]
    assert provisional["retrievers"], "the tiny pools have a retriever"
    for shown in provisional["retrievers"]:
        summary = file["retrieval_provisional"]["retrievers"][shown["name"]]["summary"]
        assert shown["recall"]["value"] == summary["mean_recall"]
        assert shown["recall"]["measured_against"] == "provisional AI"
        assert shown["judged_share"]["value"] == summary["mean_judged_share"]
        assert shown["not_fully_judged"] == summary["not_fully_judged"]
    # The expert block of the same run: no expert grade exists, so no figure moved into it.
    expert = body["retrieval"]["expert"]
    assert expert["provisional"] is False and expert["status"] == file["retrieval"]["status"]
    assert all(r["recall"]["value"] is None for r in expert["retrievers"])


def test_a_recorded_run_shows_time_and_cost_as_the_file_holds_them(admin, results):
    body = admin(f"runs/{results.ids['recorded']}").json()
    summary = results.file("recorded")["summary"]
    assert body["expert"] is None and body["retrieval"] is None
    shown = by_key(body)
    latency = shown["recorded.latency_s"]
    assert latency["value"] == summary["latency_s"]["mean"]
    assert latency["values"] == summary["latency_s"]["values"]  # each repeat, not only the mean
    assert (latency["low"], latency["high"]) == (
        summary["latency_s"]["min"],
        summary["latency_s"]["max"],
    )
    assert latency["range_is"] == "lowest to highest repeat" and latency["repeats"] == 3

    charges = shown["recorded.api_charges_usd"]
    assert charges["value"] == summary["api_charges_usd"]["mean"]
    assert "not the total cost" in charges["label"]
    computing = shown["recorded.computing_cost"]
    assert computing["value"] is None and computing["words"] == summary["computing_cost"]
    recall = shown["recorded.required_fact_recall"]
    assert recall["measured_against"] == "provisional"


# ------------------------------------------------------------------------ the comparison


def test_the_comparison_is_evalbenchs_own(admin, results):
    a, b = results.ids["scored"], results.ids["strict"]
    body = admin("compare", a=a, b=b).json()
    own = compare(find(a, results.index), find(b, results.index))
    assert [r["key"] for r in body["rows"]] == [r["key"] for r in own["rows"]]
    for shown, row in zip(body["rows"], own["rows"], strict=True):
        assert shown["reading"] == row["reading"] and shown["basis"] == row["basis"]
        assert shown["difference"] == row["difference"]
        for side in ("a", "b"):
            assert (shown[side] or {}).get("value") == (row[side] or {}).get("value")
    assert body["warnings"] == own["warnings"]
    assert {s["what"] for s in body["settings_that_differ"]} >= {"adapter"}
    # An expert row is in the table, so both runs' limits are in the same body.
    assert any(
        r["measured_against"] == "expert" and r["a"]["value"] is not None for r in body["rows"]
    )
    assert body["a"]["limits"]["limits"] and body["b"]["limits"]["limits"]


def test_a_comparison_withholds_the_expert_figure_of_the_side_that_has_no_limits(admin, results):
    body = admin("compare", a=results.ids["bare"], b=results.ids["scored"]).json()
    row = next(r for r in body["rows"] if r["key"] == "support.expert.accuracy")
    assert row["a"]["value"] is None and "not shown" in row["a"]["words"]
    assert row["b"]["value"] is not None
    assert row["reading"] == "not comparable" and row["difference"] is None
    # Found in a picture (docs/cloud/DEBUGGING-NOTES.md, note 26): the OTHER expert rows of the
    # withheld side read "this run has no such figure". The file has them; they are withheld.
    expert = [r for r in body["rows"] if r["key"].startswith("support.expert.")]
    assert len(expert) == 3 and all(r["a"] and "not shown" in r["a"]["words"] for r in expert)
    assert body["a"]["limits"] is None and "not shown" in body["a"]["expert_withheld"]
    assert body["b"]["limits"] is not None


def test_a_comparison_that_evalbench_refuses_is_a_clear_error(admin, results):
    answer = admin("compare", a=results.ids["scored"], b=results.ids["strict"], retriever_a="x")
    assert answer.status_code == 422
    assert answer.json()["error"]["code"] == "eval_not_comparable"


# --------------------------------------------------------------- who may read, and what


def test_the_list_groups_runs_by_dataset_and_copies_no_score(admin, results):
    body = admin("runs").json()
    assert body["configured"] is True and body["words"] == "5 run(s) registered."
    listed = {r["run_id"]: r for ds in body["datasets"] for r in ds["runs"]}
    assert set(listed) == set(results.ids.values())
    assert all(r["file"] == "ok" for r in listed.values())
    assert listed[results.ids["recorded"]]["repeats"] == 3
    assert "accuracy" not in json.dumps(body) and "recall" not in json.dumps(body)


def test_only_an_admin_reads_the_dashboard(cloud, results):
    _, client, headers = cloud.person("ada@example.org")
    run_id = results.ids["scored"]
    for path in ("runs", f"runs/{run_id}", f"compare?a={run_id}&b={run_id}"):
        answer = client.get(f"/v1/admin/eval/{path}", headers=headers)
        assert answer.status_code == 403 and answer.json()["error"]["code"] == "admin_only"
        assert client.get(f"/v1/admin/eval/{path}").status_code == 401


def test_a_changed_or_missing_result_file_is_said_and_not_shown(admin, results):
    changed, gone = results.ids["scored"], results.ids["strict"]
    path = results.folder / f"{changed}.json"
    path.write_text(path.read_text(encoding="utf-8").replace('"accuracy"', '"accuracy" '), "utf-8")
    (results.folder / f"{gone}.json").unlink()

    listed = {r["run_id"]: r for ds in admin("runs").json()["datasets"] for r in ds["runs"]}
    assert listed[changed]["file"] == "changed" and listed[gone]["file"] == "gone"
    assert admin(f"runs/{changed}").json()["error"]["code"] == "eval_result_changed"
    assert admin(f"runs/{gone}").status_code == 409
    assert admin("compare", a=changed, b=results.ids["bare"]).status_code == 409


def test_the_service_opens_no_path_that_a_registry_line_names(admin, results, tmp_path):
    secret = tmp_path / "elsewhere.json"
    secret.write_text(json.dumps(results.file("scored")), encoding="utf-8")
    line = json.loads(results.index.read_text(encoding="utf-8").splitlines()[0])
    outside = {**line, "id": "rep-20260101T000059Z-abcdef", "result_path": str(secret)}
    odd = {**line, "id": "../../etc/passwd"}
    with open(results.index, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(outside) + "\n" + json.dumps(odd) + "\n")

    body = admin("runs").json()
    listed = {r["run_id"]: r for ds in body["datasets"] for r in ds["runs"]}
    # The line points at a real result file outside the folder. It is not followed.
    assert listed[outside["id"]]["file"] == "gone"
    assert admin(f"runs/{outside['id']}").status_code == 409
    assert "../../etc/passwd" not in listed and len(body["not_listed"]) == 1
    assert admin("runs/..%2F..%2Fetc%2Fpasswd").status_code in (404, 422)
    assert admin("runs/rep-20260101T000000Z-000000").status_code == 404


def test_without_a_folder_the_dashboard_says_so_in_words(make_cloud):
    cloud = make_cloud()
    _, client, headers = cloud.admin()
    body = client.get("/v1/admin/eval/runs", headers=headers).json()
    assert body == {
        "configured": False,
        "words": d.NOT_CONFIGURED,
        "datasets": [],
        "not_listed": [],
    }
    missing = client.get("/v1/admin/eval/runs/rep-20260101T000000Z-000000", headers=headers)
    assert missing.status_code == 404
