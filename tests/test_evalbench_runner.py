"""`evalbench validate` and `evalbench run`, end to end.

Two kinds of test:

1. A tiny temp dataset with a few MADE-UP expert labels (written to the temp copy only),
   scored with a dummy system. Every expected number is worked out by hand below from the
   tables at the top of `tests/evalbench_dummy.py`.
2. The real dataset, which has no expert label: every performance field must be null with
   the reason "awaiting expert labels". Null, never zero.
"""

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest
from evalbench_dummy import (
    DummyAdapter,
    add_expert_labels,
    add_relevance_labels,
    build_tiny_dataset,
    copy_without_expert_labels,
    support_label,
)

from evalbench import cli
from evalbench.adapters import AdapterError, load_adapter
from evalbench.io import append_jsonl
from evalbench.pools import build_pools, freeze_questions
from evalbench.runner import AWAITING, RunError, run, validate, write_result

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-chem-v1"
DUMMY = "evalbench_dummy:DummyAdapter"


@pytest.fixture
def tiny(tmp_path):
    """The tiny dataset with frozen questions, pools (k=2) and the made-up labels."""
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    build_pools(folder, DummyAdapter(), k=2)
    add_expert_labels(folder)
    add_relevance_labels(folder)
    return folder


def no_nan_or_zero_scores(node, path=""):
    """Walk a result and collect every float that is NaN: JSON has no NaN, and a NaN is how
    an 'undefined' score usually sneaks out as a number."""
    bad = []
    if isinstance(node, dict):
        for key, value in node.items():
            bad += no_nan_or_zero_scores(value, f"{path}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            bad += no_nan_or_zero_scores(value, f"{path}/{i}")
    elif isinstance(node, float) and math.isnan(node):
        bad.append(path)
    return bad


# ------------------------------------------------------------------ the tiny dataset, by hand


def test_tiny_dataset_validates(tiny):
    report = validate(tiny)
    assert report.problems == ()
    assert report.counts == {
        "corpus_documents": 4,
        "support_items": 7,
        "frozen_questions": 2,
        "draft_questions": 0,  # frozen: the drafts no longer wait
        "pools_current": 2,
        "expert_support_records": 5,
        "provisional_support_records": 2,
        "judge_support_records": 0,
        "expert_relevance_records": 4,
        "judge_relevance_records": 0,
    }


def test_item_counts_by_hand(tiny):
    items = run(tiny, DummyAdapter(), k=2)["items"]
    support = items["support"]
    assert support["total"] == 7
    assert support["by_origin_kind"] == {"constructed": 3, "system_output": 4}
    # s1..s5 have an expert label (s1 also has an AI label: the expert one wins),
    # s6 has only an AI label, s7 has none.
    assert support["by_label_status"] == {
        "unlabelled": 1,
        "provisional_ai": 1,
        "expert_verified": 5,
        "expert_adjudicated": 0,
        "expert_disputed": 0,
    }
    assert support["by_origin_kind_and_label_status"]["constructed"]["expert_verified"] == 3
    assert support["by_origin_kind_and_label_status"]["system_output"] == {
        "unlabelled": 1,
        "provisional_ai": 1,
        "expert_verified": 2,
        "expert_adjudicated": 0,
        "expert_disputed": 0,
    }
    assert items["questions"] == {"frozen": 2, "drafts_not_scored": 0}
    assert items["relevance_judgments"] == 4


def test_expert_scores_by_hand(tiny):
    cv = run(tiny, DummyAdapter(), k=2)["citation_verification"]
    # The dummy's verdicts on all seven items: five supported (s1 s2 s3 s6 s7), s4, s5.
    assert cv["verdict_counts_all_items"] == {
        "supported": 5,
        "unsupported": 1,
        "invalid_citation": 1,
    }

    e = cv["expert"]
    assert (e["status"], e["n"], e["disputed_items_left_out"]) == ("scored", 5, 0)
    # matrix[expert label][dummy verdict]
    #   s1 supported/supported   s2 partial/supported   s3 supported/supported
    #   s4 invalid/unsupported   s5 invalid/invalid
    zero = {"supported": 0, "partial": 0, "unsupported": 0, "invalid_citation": 0}
    assert e["confusion_matrix"] == {
        "supported": {**zero, "supported": 2},
        "partial": {**zero, "supported": 1},
        "unsupported": zero,
        "invalid_citation": {**zero, "unsupported": 1, "invalid_citation": 1},
    }
    assert e["accuracy"] == pytest.approx(3 / 5)
    # Wilson interval for 3 of 5, worked by hand: centre 0.5566, half-width 0.3258.
    assert e["accuracy_interval"] == pytest.approx([0.2307, 0.8824], abs=5e-4)

    per = e["per_label"]
    assert (per["supported"]["precision"], per["supported"]["recall"]) == (
        pytest.approx(2 / 3),
        1.0,
    )
    # Nothing was predicted "partial": precision cannot be computed. None, not 0.
    assert (per["partial"]["precision"], per["partial"]["recall"], per["partial"]["f1"]) == (
        None,
        0.0,
        None,
    )
    # No item is truly "unsupported": recall cannot be computed; the one prediction was wrong.
    assert (per["unsupported"]["precision"], per["unsupported"]["recall"]) == (0.0, None)
    assert (per["invalid_citation"]["precision"], per["invalid_citation"]["recall"]) == (1.0, 0.5)
    gate = e["supported_gate"]
    assert (gate["predicted"], gate["correct"], gate["precision"], gate["recall"]) == (
        3,
        2,
        pytest.approx(2 / 3),
        1.0,
    )

    # By origin: constructed = s1 s2 s4, one right of three. system_output = s3 s5, both right.
    kinds = e["by_origin_kind"]
    assert (kinds["constructed"]["n"], kinds["constructed"]["accuracy"]) == (
        3,
        pytest.approx(1 / 3),
    )
    assert (kinds["system_output"]["n"], kinds["system_output"]["accuracy"]) == (2, 1.0)


def test_provisional_scores_are_separate_and_flagged(tiny):
    cv = run(tiny, DummyAdapter(), k=2)["citation_verification"]
    p = cv["provisional_ai"]
    assert p["provisional"] is True and "never a headline" in p["warning"]
    # AI labels: s1 supported (dummy: supported, right), s6 unsupported (dummy: supported, wrong).
    assert (p["n"], p["accuracy"]) == (2, 0.5)
    # A true zero: the one system_output item with an AI label was judged wrongly.
    assert p["by_origin_kind"]["system_output"]["accuracy"] == 0.0
    assert p["by_origin_kind"]["constructed"]["accuracy"] == 1.0
    # The expert section is not touched by the AI labels: s6 is not in it.
    assert cv["expert"]["n"] == 5


def test_pooled_recall_by_hand(tiny):
    r = run(tiny, DummyAdapter(), k=2)["retrieval"]
    assert (r["status"], r["k"], r["questions"]) == ("scored", 2, 2)
    assert "NOT exhaustive corpus recall" in r["definition"]
    assert r["retrievers_not_built"] == {"crystal_ball": "not built: this is a test double"}

    q1, q2 = r["retrievers"]["word_overlap"]["per_question"]
    # q1 grades: D1=2 D2=0 D3=2. Top 2 = D1 D2: one of the two known relevant -> 0.5, all judged.
    assert (q1["hits"], q1["known_relevant"], q1["recall"], q1["judged_share"]) == (1, 2, 0.5, 1.0)
    assert (q1["fully_judged"], q1["pool_size"], q1["judged_in_pool"]) == (True, 3, 3)
    # q2 grades: D3=1 only. No grade-2 document is known -> recall None. D4 is unjudged.
    assert (q2["recall"], q2["judged_share"], q2["unjudged_doc_ids"]) == (None, 0.5, ["D4"])
    assert (q2["status"], q2["fully_judged"]) == (AWAITING, False)

    summary = r["retrievers"]["word_overlap"]["summary"]
    assert summary == {
        "questions": 2,
        "scored": 1,
        "mean_recall": 0.5,
        "mean_judged_share": 0.75,
        "not_fully_judged": 1,
        "comparable": False,
    }
    # reverse_id's top 2 for q1 is D3 D2: again one of two.
    assert r["retrievers"]["reverse_id"]["per_question"][0]["recall"] == 0.5


def test_a_disputed_item_is_left_out_and_counted(tiny):
    # A blind retest of s3 disagrees with the first pass: no usable label until adjudicated.
    append_jsonl(
        tiny / "labels" / "support.jsonl",
        support_label("e3r", "s3", "partial", "over_generalised", label_pass="retest"),
    )
    result = run(tiny, DummyAdapter(), k=2)
    e = result["citation_verification"]["expert"]
    assert (e["n"], e["disputed_items_left_out"]) == (4, 1)
    assert e["accuracy"] == pytest.approx(2 / 4)  # s1 right, s2 wrong, s4 wrong, s5 right
    assert result["items"]["support"]["by_label_status"]["expert_disputed"] == 1


def test_without_labels_the_tiny_run_shows_nulls_and_judged_share_zero(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    freeze_questions(folder, confirm=True)
    build_pools(folder, DummyAdapter(), k=2)
    result = run(folder, DummyAdapter(), k=2)
    e = result["citation_verification"]["expert"]
    assert (e["status"], e["n"], e["accuracy"], e["confusion_matrix"]) == (AWAITING, 0, None, None)
    r = result["retrieval"]
    assert r["status"] == AWAITING
    q1 = r["retrievers"]["word_overlap"]["per_question"][0]
    # Nothing judged: recall is unknown (None). The judged share is a real, measured 0.
    assert (q1["recall"], q1["judged_share"], q1["known_relevant"]) == (None, 0.0, 0)
    assert r["retrievers"]["word_overlap"]["summary"]["mean_recall"] is None


def test_everything_but_time_is_reproducible(tiny):
    a, b = run(tiny, DummyAdapter(), k=2), run(tiny, DummyAdapter(), k=2)
    for result in (a, b):
        result.pop("created_at")
        result.pop("timing")
    assert a == b


# ------------------------------------------------------------------ refusing a bad dataset


def test_run_refuses_a_dataset_that_does_not_validate(tiny):
    with (tiny / "support_items.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("\n")  # one byte changed: the checksum no longer fits
    with pytest.raises(RunError, match="support_items.jsonl: contents differ"):
        run(tiny, DummyAdapter(), k=2)


def test_validate_names_label_file_problems(tiny):
    labels = tiny / "labels" / "support.jsonl"
    append_jsonl(labels, support_label("x1", "s7", "supported", kind="ai"))  # AI label in labels/
    append_jsonl(labels, support_label("x2", "s99", "supported"))  # no such item
    append_jsonl(labels, support_label("x3", "s6", "supported", guide="0.1-draft"))
    problems = "\n".join(validate(tiny).problems)
    assert "1 records are not 'expert' labels (first: x1)" in problems
    assert "labelled targets do not exist in the dataset (first: s99)" in problems
    assert "1 expert labels were recorded under a draft guide (first: x3)" in problems


def test_validate_catches_a_contradicting_label_file_and_an_unpinned_file(tiny):
    append_jsonl(
        tiny / "labels" / "support.jsonl", support_label("e1b", "s1", "partial", "wrong_number")
    )
    (tiny / "stray.txt").write_text("not in the manifest", "utf-8")
    problems = "\n".join(validate(tiny).problems)
    assert "2 live first-pass expert records" in problems
    assert "stray.txt: in the dataset folder but not in the manifest" in problems


# ------------------------------------------------------------------ the command line


def test_cli_run_writes_valid_json(tiny, tmp_path, capsys):
    out = tmp_path / "out" / "result.json"
    code = cli.main(
        ["run", "--dataset", str(tiny), "--adapter", DUMMY, "--k", "2", "--out", str(out)]
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "expert    n=5 accuracy=0.600" in printed
    assert "(provisional AI labels, not a result: n=2 accuracy=0.500)" in printed
    result = json.loads(out.read_text("utf-8"))
    assert (result["schema"], result["tier"]) == ("evalbench.result/1", "reproducible")
    assert result["dataset"]["name"] == "tiny" and len(result["dataset"]["manifest_sha256"]) == 64
    assert "corpus.jsonl.gz" in result["dataset"]["files"]
    assert set(result["timing"]) == {
        "load_and_validate_s",
        "support_judge_s",
        "retrieval_s",
        "total_s",
    }
    assert result["adapter"] == {"name": "dummy"}
    assert no_nan_or_zero_scores(result) == []


def test_cli_validate_and_refusals(tiny, tmp_path, capsys):
    assert cli.main(["validate", "--dataset", str(tiny)]) == 0
    assert "problems: 0" in capsys.readouterr().out
    (tiny / "stray.txt").write_text("x", "utf-8")
    assert cli.main(["validate", "--dataset", str(tiny)]) == 1
    assert "PROBLEM  stray.txt" in capsys.readouterr().out
    assert cli.main(["run", "--dataset", str(tiny), "--adapter", DUMMY]) == 1
    assert "REFUSED: the dataset does not validate" in capsys.readouterr().out
    assert cli.main(["run", "--dataset", str(tmp_path / "nowhere"), "--adapter", DUMMY]) == 1


def test_unknown_adapters_are_refused():
    with pytest.raises(AdapterError, match="unknown adapter 'nonsense'"):
        load_adapter("nonsense")
    with pytest.raises(AdapterError, match="cannot load adapter"):
        load_adapter("evalbench_dummy:NoSuchClass")
    with pytest.raises(AdapterError, match="is not an evalbench Adapter"):
        load_adapter("pathlib:Path")


def test_write_result_refuses_nan(tmp_path):
    with pytest.raises(ValueError):
        write_result({"score": float("nan")}, tmp_path / "bad.json")


def test_the_harness_runs_without_loading_the_application(tiny, tmp_path):
    """A fresh Python process runs validate and run with the dummy adapter, then checks that
    no module of the application was imported. This is the proof behind SPEC decision 1."""
    out = tmp_path / "result.json"
    program = (
        "import sys\n"
        "from evalbench.cli import main\n"
        f"assert main(['validate', '--dataset', {str(tiny)!r}]) == 0\n"
        f"assert main(['run', '--dataset', {str(tiny)!r}, '--adapter', {DUMMY!r}, "
        f"'--k', '2', '--out', {str(out)!r}]) == 0\n"
        "loaded = sorted(m for m in sys.modules if m == 'patentflow' or m.startswith('patentflow.'))\n"
        "assert loaded == [], loaded\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT / "tests")}
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(out.read_text("utf-8"))["citation_verification"]["expert"]["n"] == 5


# ------------------------------------------------------------------ the real dataset: nulls


@pytest.fixture(scope="module")
def real_result(tmp_path_factory):
    """The real dataset as it stood before any expert label: see `copy_without_expert_labels`."""
    folder = copy_without_expert_labels(REAL, tmp_path_factory.mktemp("real") / "ds")
    return run(folder, load_adapter("patentflow"))


def test_real_dataset_validates():
    report = validate(REAL)
    assert report.problems == ()
    assert (report.counts["corpus_documents"], report.counts["support_items"]) == (325, 200)
    labels = REAL / "labels" / "support.jsonl"
    on_file = len(labels.read_text(encoding="utf-8").splitlines()) if labels.exists() else 0
    assert report.counts["expert_support_records"] == on_file


def test_real_run_with_the_labels_on_file_counts_every_item_once():
    """Whatever has been labelled so far: 200 items, each in exactly one status, and the expert
    score counts exactly the items an expert has settled."""
    result = run(REAL, load_adapter("patentflow"))
    status = result["items"]["support"]["by_label_status"]
    assert sum(status.values()) == 200
    expert = result["citation_verification"]["expert"]
    settled = status["expert_verified"] + status["expert_adjudicated"]
    assert expert["n"] == settled
    assert (expert["status"] == AWAITING) == (settled == 0)


def test_real_run_shows_nulls_not_zeros_for_expert_scores(real_result):
    e = real_result["citation_verification"]["expert"]
    assert (e["status"], e["reason"], e["n"]) == (AWAITING, AWAITING, 0)
    for field in (
        "confusion_matrix",
        "accuracy",
        "accuracy_interval",
        "per_label",
        "supported_gate",
        "by_origin_kind",
    ):
        assert e[field] is None, field
    r = real_result["retrieval"]
    # Frozen questions, no relevance judgment: retrieval is unknown, which is not zero.
    assert (r["status"], r["questions"]) == (AWAITING, 12)
    assert r["reason"] == "no expert relevance judgment exists yet"
    assert (r["pools"]["current"], r["pools"]["partial"]) == (12, 0)
    for name, block in r["retrievers"].items():
        assert [q["recall"] for q in block["per_question"]] == [None] * 12, name
    assert real_result["required_fact_recall"]["recall"] is None
    assert no_nan_or_zero_scores(real_result) == []


def test_real_run_counts_items_and_keeps_ai_labels_apart(real_result):
    support = real_result["items"]["support"]
    assert support["by_origin_kind"] == {"constructed": 40, "system_output": 160}
    assert support["by_label_status"] == {
        "unlabelled": 160,
        "provisional_ai": 40,
        "expert_verified": 0,
        "expert_adjudicated": 0,
        "expert_disputed": 0,
    }
    p = real_result["citation_verification"]["provisional_ai"]
    assert (p["provisional"], p["n"]) == (True, 40)
    assert set(p["by_origin_kind"]) == {"constructed"}
    assert real_result["items"]["questions"] == {"frozen": 12, "drafts_not_scored": 0}
    assert real_result["dataset"]["version"] == "0.1.0"


def test_expert_gold_never_takes_an_ai_label():
    """Defence in depth. `validate` already refuses an AI record in the expert file; even if
    one got through, the expert gold must not use it."""
    from evalbench.runner import _support_gold

    ai_only = [support_label("a1", "s1", "supported", kind="ai")]
    assert _support_gold(ai_only, expert=True) == {}
    assert _support_gold(ai_only, expert=False) == {"s1": "supported"}
    mixed = [*ai_only, support_label("e2", "s2", "partial", "wrong_number")]
    assert _support_gold(mixed, expert=True) == {"s2": "partial"}
