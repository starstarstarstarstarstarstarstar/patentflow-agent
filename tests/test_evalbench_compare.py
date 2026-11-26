"""The run registry and `evalbench compare`, on the tiny dataset.

HAND-WORKED readings (see `evalbench.compare.read_difference`):

    two intervals    0.60 (0.50-0.70) against 0.65 (0.55-0.75): they overlap       -> inside the noise
                     0.60 (0.50-0.70) against 0.90 (0.80-0.95): they do not        -> outside the noise
    repeats          0.3 0.4 0.5  against  0.45 0.6 0.7: ranges 0.3-0.5, 0.45-0.7  -> inside the noise
                     0.3 0.4 0.5  against  0.6 0.7 0.8                             -> outside the noise
                     one repeat on a side: no range                                -> noise not measured
    per question     A 0.5 0.5 0.5, B 1.0 1.0 1.0: every difference is +0.5        -> outside the noise
                     A 0.5 0.5 0.5, B 1.0 0.0 0.5: differences +0.5 -0.5 0, mean 0 -> inside the noise
    exact counts     18 of 20 against 19 of 20                                     -> changed
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from evalbench_dummy import (
    DummyAdapter,
    add_expert_labels,
    add_relevance_judge_labels,
    build_tiny_dataset,
    tiny_label_facts,
)
from test_evalbench_recorded import PRICES, Scripted

from evalbench import cli
from evalbench.adapters.base import SupportVerdict
from evalbench.compare import (
    CHANGED,
    INSIDE,
    NOT_COMPARABLE,
    OUTSIDE,
    SAME,
    UNKNOWN,
    Metric,
    compare,
    format_table,
    read_difference,
    show_side,
)
from evalbench.metrics import mcnemar_exact
from evalbench.pools import build_pools, freeze_questions
from evalbench.recorded import run_recorded
from evalbench.registry import (
    default_index,
    describe_run,
    find,
    read_index,
    register,
    telling_apart,
)
from evalbench.report import render
from evalbench.runner import RunError, run, write_result
from evalbench.schema import SupportLabel

DUMMY = "evalbench_dummy:DummyAdapter"
STRICT = "test_evalbench_compare:StrictDummy"


class StrictDummy(DummyAdapter):
    """A second 'system' for the tests: it calls every statement unsupported."""

    name = "strict_dummy"

    def judge_support(self, item):
        return SupportVerdict(item_id=item.item_id, label=SupportLabel.unsupported)


@pytest.fixture
def tiny(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    add_expert_labels(folder)
    return folder


@pytest.fixture
def pooled(tmp_path):
    """Frozen questions, pools of k = 2 and AI relevance grades: retrieval can be scored."""
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    build_pools(folder, DummyAdapter(), k=2)
    add_relevance_judge_labels(folder)
    return folder


def warnings_of(comparison):
    """The warnings, without the one about uncommitted code: whether the code is committed
    while the tests run is a fact about the working folder, not about the comparison."""
    return [w for w in comparison["warnings"] if "uncommitted code" not in w]


def run_cli(folder, adapter, out, *more):
    args = ["run", "--dataset", str(folder), "--adapter", adapter, "--out", str(out), *more]
    assert cli.main(args) == 0


def registered(result, tmp_path, name):
    """Write a result, register it, and return (entry, result) as `find` gives them."""
    path = write_result(result, tmp_path / name)
    return find(register(result, path)["id"])


# ------------------------------------------------------------------ the registry


def test_tests_never_write_to_the_real_registry(tmp_path):
    assert tmp_path in default_index().parents


def test_every_run_adds_one_line_with_what_the_run_was(tiny, tmp_path):
    facts = str(tiny_label_facts(tiny))
    run_cli(tiny, DUMMY, tmp_path / "a.json", "--label-facts", facts)
    lines = default_index().read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["id"].startswith("rep-")
    assert entry["tier"] == "reproducible"
    assert entry["dataset"]["name"] == "tiny" and entry["dataset"]["version"]
    assert entry["adapter"] == "dummy"
    assert entry["config"]["k"] == 10
    assert entry["model"] is None and "no model" in entry["model_note"]
    assert "git_commit" in entry and "git_dirty" in entry
    # The registered file is the registry's own copy, and it holds the result that was written.
    copy = json.loads(Path(entry["result_path"]).read_text(encoding="utf-8"))
    assert copy == json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))

    run_cli(tiny, STRICT, tmp_path / "a.json", "--label-facts", facts)  # the SAME --out
    first, second = read_index()
    assert first["id"] != second["id"]
    # The first run can still be found although its --out file was overwritten by the second.
    assert find(first["id"])[1]["adapter"]["name"] == "dummy"
    assert find(second["id"])[1]["adapter"]["name"] == "strict_dummy"


def test_the_registry_copies_no_score(tiny, tmp_path):
    run_cli(tiny, DUMMY, tmp_path / "a.json", "--label-facts", str(tiny_label_facts(tiny)))
    text = default_index().read_text(encoding="utf-8")
    assert not re.search(r"accuracy|recall|precision|kappa", text)


def test_a_run_registered_twice_is_one_run_and_the_last_line_wins(tiny, tmp_path):
    result = run(tiny, DummyAdapter())
    path = write_result(result, tmp_path / "r.json")
    one = register(result, path)
    two = register(result, path)
    assert one["id"] == two["id"] == describe_run(result)["id"]
    assert len(default_index().read_text(encoding="utf-8").splitlines()) == 2  # append-only
    assert [e["id"] for e in read_index()] == [one["id"]]


def test_find_takes_an_id_its_start_or_a_file_and_refuses_what_it_cannot_trust(tiny, tmp_path):
    result = run(tiny, DummyAdapter())
    path = write_result(result, tmp_path / "r.json")
    entry = register(result, path)
    assert find(entry["id"])[0]["registered"] is True
    assert find(entry["id"][:12])[0]["id"] == entry["id"]
    assert find(str(path))[0]["registered"] is False  # a bare file: compared, not registered
    with pytest.raises(RunError, match="no run 'nothing-like-this'"):
        find("nothing-like-this")

    # The registered copy is edited afterwards: its figures are no longer that run's.
    with open(entry["result_path"], "a", encoding="utf-8") as fh:
        fh.write(" ")
    with pytest.raises(RunError, match="changed after it was registered"):
        find(entry["id"])


def test_a_recorded_run_is_registered_once_with_its_model_and_settings(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    out = tmp_path / "tiny.recorded.json"
    code = cli.main(
        ["run", "--tier", "recorded", "--repeats", "3", "--quantisation", "Q4_K_M"]
        + ["--dataset", str(folder), "--adapter", "test_evalbench_recorded:ScriptedLocal"]
        + ["--out", str(out)]
    )
    assert code == 0
    # Written after each of the 3 repeats, so 3 lines; they are one run.
    assert len(default_index().read_text(encoding="utf-8").splitlines()) == 3
    (entry,) = read_index()
    assert entry["id"].startswith("rec-") and entry["tier"] == "recorded"
    assert entry["complete"] is True and entry["repeats"] == 3
    assert entry["model"]["name"] == "test-local-model"
    assert entry["model"]["quantisation"] == "Q4_K_M"
    assert entry["config"]["repeats_requested"] == 3
    assert find(entry["id"])[1]["complete"] is True


# ------------------------------------------------------------------ one difference, by hand


def share(value, low=None, high=None, **more):
    return Metric("m", "a measure", "expert", "share", value, low, high, **more)


def test_readings_by_hand():
    base = share(0.60, 0.50, 0.70)
    assert read_difference(base, share(0.65, 0.55, 0.75))["reading"] == INSIDE
    assert read_difference(base, share(0.90, 0.80, 0.95))["reading"] == OUTSIDE
    assert read_difference(base, base)["reading"] == SAME
    assert read_difference(base, share(None, missing="awaiting"))["reading"] == NOT_COMPARABLE
    assert read_difference(base, None)["reading"] == NOT_COMPARABLE
    assert read_difference(share(0.6), share(0.7))["reading"] == UNKNOWN
    assert read_difference(base, share(0.65, 0.55, 0.75))["difference"] == pytest.approx(0.05)


def test_repeats_by_hand():
    a = share(0.4, 0.3, 0.5, repeats=3)
    assert read_difference(a, share(0.58, 0.45, 0.7, repeats=3))["reading"] == INSIDE
    out = read_difference(a, share(0.7, 0.6, 0.8, repeats=3))
    assert out["reading"] == OUTSIDE and "1 time in 10" in out["basis"]
    # One repeat has no range. Even two equal numbers then show nothing about the noise.
    alone = share(0.4, 0.4, 0.4, repeats=1)
    assert read_difference(alone, alone)["reading"] == UNKNOWN


def test_per_question_differences_by_hand():
    def per_q(*values):
        mean = sum(values) / len(values)
        return share(mean, 0.0, 1.0, per_question=dict(zip("abc", values, strict=True)))

    a = per_q(0.5, 0.5, 0.5)
    up = read_difference(a, per_q(1.0, 1.0, 1.0))
    # The two wide intervals (0 to 1) overlap, yet every question moved by +0.5: the paired
    # rule sees that, the interval rule would not.
    assert up["reading"] == OUTSIDE
    assert up["difference"] == 0.5 and up["difference_interval"] == [0.5, 0.5]
    mixed = read_difference(a, per_q(1.0, 0.0, 0.5))
    assert mixed["reading"] == INSIDE and mixed["difference"] == 0.0
    assert mixed["difference_interval"][0] < 0 < mixed["difference_interval"][1]
    assert read_difference(a, a)["reading"] == SAME


def test_exact_counts_by_hand():
    def count(n):
        return Metric("c", "planted faults rejected", "by construction", "count", n, of=20)

    assert read_difference(count(18), count(19))["reading"] == CHANGED
    assert read_difference(count(18), count(18))["reading"] == SAME


# ------------------------------------------------------------------ whole comparisons


def test_two_systems_on_the_same_dataset(tiny, tmp_path):
    facts = tiny_label_facts(tiny)
    a = registered(run(tiny, DummyAdapter(), label_facts=facts), tmp_path, "a.json")
    b = registered(run(tiny, StrictDummy(), label_facts=facts), tmp_path, "b.json")
    comparison = compare(a, b)
    assert warnings_of(comparison) == []
    assert {"what": "adapter", "a": "dummy", "b": "strict_dummy"} in comparison[
        "settings_that_differ"
    ]

    rows = {row["key"]: row for row in comparison["rows"]}
    accuracy = rows["support.expert.accuracy"]
    assert accuracy["kind"] == "expert"
    # The figures are the result files' own, not recomputed here.
    for side, (_, result) in (("a", a), ("b", b)):
        block = result["citation_verification"]["expert"]
        assert accuracy[side]["value"] == block["accuracy"]
        assert [accuracy[side]["low"], accuracy[side]["high"]] == block["accuracy_interval"]
    planted = rows["support.controls.planted_rejected"]
    assert planted["kind"] == "by construction"
    assert (planted["a"]["value"], planted["b"]["value"], planted["a"]["of"]) == (1, 2, 2)
    assert planted["reading"] == CHANGED

    text = format_table(comparison)
    assert "adapter: dummy -> strict_dummy" in text
    assert "1 of 2" in text and "2 of 2" in text and "by construction" in text


def test_a_run_against_itself_differs_in_nothing(tiny, tmp_path):
    a = registered(
        run(tiny, DummyAdapter(), label_facts=tiny_label_facts(tiny)), tmp_path, "a.json"
    )
    comparison = compare(a, a)
    assert comparison["settings_that_differ"] == []
    assert {row["reading"] for row in comparison["rows"]} <= {SAME, NOT_COMPARABLE}


def test_two_retrievers_of_one_run_meet_on_one_row(pooled, tmp_path):
    a = registered(run(pooled, DummyAdapter(), k=2), tmp_path, "a.json")
    comparison = compare(a, a, retriever_a="word_overlap", retriever_b="reverse_id")
    assert comparison["settings_that_differ"][0] == {
        "what": "retriever",
        "a": "word_overlap",
        "b": "reverse_id",
    }
    rows = {row["key"]: row for row in comparison["rows"]}
    assert set(rows) == {"retrieval.expert.mean_recall", "retrieval.provisional.mean_recall"}

    # No expert relevance grade exists: nothing to compare, and the page says why.
    expert = rows["retrieval.expert.mean_recall"]
    assert (
        expert["reading"] == NOT_COMPARABLE and expert["a"]["missing"] == "awaiting expert labels"
    )

    prov = rows["retrieval.provisional.mean_recall"]
    assert prov["kind"] == "provisional AI" and prov["note"] == "AI-written, unreviewed questions"
    # By hand (test_evalbench_relevance_provisional): on q1 word_overlap finds 2 of 2 and
    # reverse_id 1 of 2 against the AI grades, so q1 alone moves by -0.5.
    assert prov["b"]["per_question"]["q1"] - prov["a"]["per_question"]["q1"] == -0.5
    blocks = a[1]["retrieval_provisional"]["retrievers"]
    assert prov["a"]["value"] == blocks["word_overlap"]["summary"]["mean_recall"]
    assert prov["b"]["value"] == blocks["reverse_id"]["summary"]["mean_recall"]

    with pytest.raises(RunError, match="no retriever 'crystal_ball'"):
        compare(a, a, retriever_a="crystal_ball", retriever_b="reverse_id")
    with pytest.raises(RunError, match="on both sides"):
        compare(a, a, retriever_a="word_overlap")


def test_runs_on_different_dataset_files_carry_a_warning(tiny, tmp_path):
    entry, result = registered(run(tiny, DummyAdapter()), tmp_path, "a.json")
    other = {**entry, "dataset": {**entry["dataset"], "version": "9.9.9"}}
    (warning,) = warnings_of(compare((entry, result), (other, result)))
    assert warning.startswith("NOT THE SAME DATASET FILES")


def test_uncommitted_code_and_an_unfinished_run_are_said(tiny, tmp_path):
    entry, result = registered(run(tiny, DummyAdapter()), tmp_path, "a.json")
    clean = {**entry, "git_dirty": False}
    assert compare((clean, result), (clean, result))["warnings"] == []
    dirty = {**clean, "git_dirty": True}
    half = {**clean, "complete": False, "repeats": 2}
    said = compare((dirty, result), (half, result))["warnings"]
    assert said == [
        "Run A ran on uncommitted code: its commit does not name the code that ran.",
        "Run B is UNFINISHED: 2 repeat(s) on the disk.",
    ]


def test_recorded_runs_are_read_against_the_range_of_their_repeats(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    three = run_recorded(folder, Scripted(), repeats=3, quantisation="Q4_K_M", prices=PRICES)
    one = run_recorded(folder, Scripted(), repeats=1, quantisation="Q4_K_M", prices=PRICES)
    a = registered(three, tmp_path, "three.json")
    b = registered(one, tmp_path, "one.json")

    rows = {row["key"]: row for row in compare(a, a)["rows"]}
    recall = rows["recorded.required_fact_recall"]
    spread = three["summary"]["required_fact_recall"]
    assert (recall["a"]["value"], recall["a"]["low"], recall["a"]["high"]) == (
        spread["mean"],
        spread["min"],
        spread["max"],
    )
    assert recall["a"]["repeats"] == 3 and recall["reading"] == INSIDE
    assert recall["kind"] == "provisional"

    rows = {row["key"]: row for row in compare(a, b)["rows"]}
    assert rows["recorded.required_fact_recall"]["reading"] == UNKNOWN
    assert "1 repeat" in rows["recorded.required_fact_recall"]["basis"]


# ------------------------------------------------------------------ the command and the page


def test_cli_compare_prints_the_table_and_writes_json(tiny, tmp_path, capsys):
    facts = str(tiny_label_facts(tiny))
    run_cli(tiny, DUMMY, tmp_path / "a.json", "--label-facts", facts)
    run_cli(tiny, STRICT, tmp_path / "b.json", "--label-facts", facts)
    first, second = (e["id"] for e in read_index())
    capsys.readouterr()

    assert cli.main(["runs"]) == 0
    listed = capsys.readouterr().out
    assert first in listed and second in listed and "strict_dummy" in listed

    out = tmp_path / "cmp.json"
    assert cli.main(["compare", first, second, "--json", str(out)]) == 0
    printed = capsys.readouterr().out
    assert f"A = {first}" in printed and f"B = {second}" in printed
    assert "measured against" in printed and "How each reading was made" in printed
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["schema"] == "evalbench.comparison/1" and saved["a"]["id"] == first

    assert cli.main(["compare", first, second, "--markdown"]) == 0
    printed = capsys.readouterr().out
    assert "| Measure | Measured against | A | B | B - A | Reading |" in printed
    assert "- differs: `adapter`: dummy -> strict_dummy" in printed
    assert "\nwritten " not in printed  # nothing but the table: it is pasted into a document

    assert cli.main(["compare", first, "no-such-run"]) == 1
    assert "REFUSED" in capsys.readouterr().out


def test_cli_runs_add_registers_a_result_made_before_the_registry(tiny, tmp_path, capsys):
    path = write_result(run(tiny, DummyAdapter()), tmp_path / "old.json")
    assert read_index() == []
    assert cli.main(["runs", "--add", str(path)]) == 0
    (entry,) = read_index()
    assert entry["id"] in capsys.readouterr().out


def section(html: str, name: str) -> str:
    found = re.search(rf'<section id="{name}".*?</section>', html, flags=re.S)
    assert found, f"section '{name}' is missing"
    return found.group(0)


def test_the_page_has_a_comparison_section(tiny, tmp_path):
    facts = tiny_label_facts(tiny)
    result = run(tiny, DummyAdapter(), label_facts=facts)
    a = registered(result, tmp_path, "a.json")
    b = registered(run(tiny, StrictDummy(), label_facts=facts), tmp_path, "b.json")

    assert "No comparison was asked for" in section(render(result), "comparison")

    part = section(render(result, comparisons=[compare(a, b)]), "comparison")
    assert a[0]["id"] in part and b[0]["id"] in part
    assert "by construction" in part and "expert" in part
    assert "changed" in part and "strict_dummy" in part
    # The section sits after the recorded runs and before the limitations.
    page = render(result, comparisons=[compare(a, b)])
    assert (
        page.index('id="recorded"') < page.index('id="comparison"') < page.index('id="limitations"')
    )


def test_cli_report_takes_a_comparison(tiny, tmp_path):
    facts = str(tiny_label_facts(tiny))
    run_cli(tiny, DUMMY, tmp_path / "a.json", "--label-facts", facts)
    run_cli(tiny, STRICT, tmp_path / "b.json", "--label-facts", facts)
    first, second = (e["id"] for e in read_index())
    page = tmp_path / "page.html"
    args = ["report", str(tmp_path / "a.json"), "--compare", first, second, "--out", str(page)]
    assert cli.main(args) == 0
    assert second in section(page.read_text(encoding="utf-8"), "comparison")


def test_a_row_label_never_carries_the_counts_of_one_side(tiny, tmp_path):
    """The bug this guards: the label of a row was taken from run A, counts included, so the
    row "precision (37 of 37)" stood beside run B's figure, which was 40 of 41."""
    facts = tiny_label_facts(tiny)
    a = registered(run(tiny, DummyAdapter(), label_facts=facts), tmp_path, "a.json")
    b = registered(run(tiny, StrictDummy(), label_facts=facts), tmp_path, "b.json")
    rows = {row["key"]: row for row in compare(a, b)["rows"]}
    for key in ("support.expert.accuracy", "support.expert.supported_recall"):
        row = rows[key]
        assert not re.search(r"\d", row["label"]), row["label"]
        for side, (_, result) in (("a", a), ("b", b)):
            block = result["citation_verification"]["expert"]
            gate = block["supported_gate"]
            hits, of = (
                (round(block["accuracy"] * block["n"]), block["n"])
                if key.endswith("accuracy")
                else (gate["correct"], gate["support"])
            )
            assert (row[side]["hits"], row[side]["of"]) == (hits, of)
            assert f"{hits} of {of}" in show_side(row[side])
    # The strict system calls nothing supported: its precision is undefined, and says so.
    assert "undefined" in show_side(rows["support.expert.supported_precision"]["b"])


# ------------------------------------------------------------------ the same items, one by one


def test_mcnemar_by_hand():
    """Only the items where the two runs disagree in correctness count. Under 'nothing
    changed' each such item is a coin toss, so the chance of a split at least this uneven is:

        0 against 5:  2 * (1/32)        = 0.0625   five of five one way is still not under 0.05
        0 against 6:  2 * (1/64)        = 0.03125
        1 against 4:  2 * (1 + 5)/32    = 0.375
        2 against 2:  more than 1, cut to 1
        0 against 0:  no item differs   = 1
    """
    assert mcnemar_exact(0, 5) == pytest.approx(0.0625)
    assert mcnemar_exact(6, 0) == pytest.approx(0.03125)
    assert mcnemar_exact(1, 4) == pytest.approx(0.375)
    assert mcnemar_exact(2, 2) == 1.0
    assert mcnemar_exact(0, 0) == 1.0


def per_item(right: str, wrong: str):
    """A share over lettered items: right on the letters of `right`, wrong on `wrong`."""
    agrees = {**dict.fromkeys(right, True), **dict.fromkeys(wrong, False)}
    n = len(agrees)
    return share(len(right) / n, 0.0, 1.0, hits=len(right), of=n, per_item=agrees)


def test_the_same_items_are_read_one_by_one():
    a = per_item("abc", "defghi")
    five = read_difference(a, per_item("abcdefgh", "i"))  # 5 items better, none worse
    assert five["reading"] == INSIDE and five["paired"] == {
        "only_a_right": 0,
        "only_b_right": 5,
        "p_value": 0.0625,
    }
    six = read_difference(a, per_item("abcdefghi", ""))  # 6 better, none worse
    assert six["reading"] == OUTSIDE and six["paired"]["p_value"] == pytest.approx(0.03125)
    # Same accuracy, different items: 2 lost and 2 won. Equal figures are not "no difference".
    swapped = read_difference(a, per_item("ade", "bcfghi"))
    assert swapped["difference"] == 0 and swapped["reading"] == INSIDE
    assert (swapped["paired"]["only_a_right"], swapped["paired"]["only_b_right"]) == (2, 2)
    assert read_difference(a, a)["reading"] == SAME
    # Different items on the two sides: no pairing, back to the two intervals (0 to 1 here).
    other = read_difference(a, per_item("xyz", "uvw"))
    assert other["paired"] is None and other["reading"] == INSIDE


def test_a_result_says_item_by_item_where_the_system_agrees_with_the_expert(tiny, tmp_path):
    facts = tiny_label_facts(tiny)
    a = registered(run(tiny, DummyAdapter(), label_facts=facts), tmp_path, "a.json")
    b = registered(run(tiny, StrictDummy(), label_facts=facts), tmp_path, "b.json")
    for _, result in (a, b):
        block = result["citation_verification"]["expert"]
        agrees = block["agrees_per_item"]
        assert len(agrees) == block["n"]
        assert sum(agrees.values()) == round(block["accuracy"] * block["n"])
    row = {r["key"]: r for r in compare(a, b)["rows"]}["support.expert.accuracy"]
    agrees_a = a[1]["citation_verification"]["expert"]["agrees_per_item"]
    agrees_b = b[1]["citation_verification"]["expert"]["agrees_per_item"]
    assert row["paired"]["only_a_right"] == sum(agrees_a[i] and not agrees_b[i] for i in agrees_a)
    assert row["paired"]["only_b_right"] == sum(agrees_b[i] and not agrees_a[i] for i in agrees_a)
    assert "item by item" in row["basis"]


def test_the_list_shows_the_settings_that_tell_runs_apart():
    """By hand: three runs, `k` is 10 in all of them, the checker version is not."""
    entries = [
        {"config": {"k": 10, "verifier_version": 3}},
        {"config": {"k": 10, "verifier_version": 4}},
        {"config": {"k": 10}},
    ]
    # The third run has no such setting: it gets no line, not a line saying "None".
    assert telling_apart(entries) == [{"verifier_version": 3}, {"verifier_version": 4}, {}]
    assert telling_apart(entries[:1]) == [{}]


def test_runs_of_another_tier_do_not_fill_the_list_with_settings_they_lack():
    """Seen on the real registry: one recorded run among reproducible ones made every line
    print a dozen settings as None, because each tier has settings the other has not."""
    entries = [
        {"tier": "reproducible", "config": {"k": 10, "verifier_version": 3}},
        {"tier": "reproducible", "config": {"k": 10, "verifier_version": 4}},
        {"tier": "recorded", "config": {"llm_max_tokens": 6000, "verifier_version": 4}},
    ]
    assert telling_apart(entries) == [{"verifier_version": 3}, {"verifier_version": 4}, {}]


def test_a_recorded_run_keeps_its_id_from_the_first_repeat_to_the_last(tmp_path):
    """The bug: the id was made from `created_at`, and a recorded result gets a new
    `created_at` each time it is written, which is after every repeat. In a real run the
    repeats are half an hour apart, so one run became three runs in the registry. The tiny
    run of the test above writes its three repeats within one second and never showed it."""
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    written = []
    run_recorded(
        folder,
        Scripted(),
        repeats=3,
        quantisation="Q4_K_M",
        prices=PRICES,
        on_repeat=lambda result: written.append(json.loads(json.dumps(result))),
    )
    assert len(written) == 3
    for n, result in enumerate(written):
        # What a later write looks like in a real run: half an hour on the clock.
        result["created_at"] = f"2026-01-01T0{n}:30:00+00:00"
        register(result, write_result(result, tmp_path / "run.json"))
    (entry,) = read_index()
    assert entry["repeats"] == 3 and entry["complete"] is True
    started = written[0]["repeats"][0]["manifest"]["started_at"]
    assert entry["started_at"] == started
    stamp = "".join(c for c in started[:19] if c.isdigit() or c == "T")
    assert entry["id"].startswith(f"rec-{stamp}Z-")
