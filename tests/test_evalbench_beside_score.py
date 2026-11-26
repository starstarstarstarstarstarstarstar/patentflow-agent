"""No expert figure without its company.

An expert score says how often the system agrees with the labeller. Beside it the page must
show (a) the constructed controls, (b) the labeller attention check and the count of AI-led
labels, (c) one sentence of limits. If a result does not carry them, the page shows NO expert
figure at all. These tests fail if an expert figure ever appears alone.

The hand-worked numbers of the tiny dataset are in `tiny_label_facts` (tests/evalbench_dummy.py).
The real dataset is read, never written.
"""

import copy
import json
import re
from pathlib import Path

import pytest
from evalbench_dummy import (
    DummyAdapter,
    add_expert_labels,
    build_tiny_dataset,
    support_label,
    tiny_label_facts,
)

from evalbench import cli
from evalbench.adapters import load_adapter
from evalbench.io import append_jsonl
from evalbench.label_facts import DEFAULT_FACTS_FILE, beside_the_score, load_facts
from evalbench.report import WITHHELD, render
from evalbench.runner import run, write_result

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-chem-v1"
REAL_FACTS = ROOT / DEFAULT_FACTS_FILE
FIGURE = re.compile(r"\d+(\.\d+)?%")  # anything that reads as a score


def expert_section(html: str) -> str:
    found = re.search(r'<section id="expert".*?</section>', html, flags=re.S)
    assert found, "the expert section is missing"
    return found.group(0)


def figure_without_company(html: str) -> str | None:
    """THE RULE, as a check on a finished page. Returns what is wrong, or None.

    Every figure in the expert section must come AFTER the block with the controls, and that
    block must hold all three parts.
    """
    expert = expert_section(html)
    first_figure = FIGURE.search(expert)
    if first_figure is None:
        return None  # no expert figure on the page: nothing to accompany
    start = expert.find('id="beside-the-score"')
    if start == -1:
        return f"expert figure {first_figure.group(0)} with no controls block in the section"
    if first_figure.start() < start:
        return f"expert figure {first_figure.group(0)} is printed before the controls block"
    for part in ("Constructed controls", "Labeller attention check", "AI-led", "Limits"):
        if part not in expert[start:]:
            return f"the controls block has no '{part}' part"
    return None


@pytest.fixture
def tiny(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    add_expert_labels(folder)
    return folder


@pytest.fixture(scope="module")
def real_result():
    """The real dataset with its real labels, scored by the real checker. Read only."""
    return run(REAL, load_adapter("patentflow"), label_facts=REAL_FACTS)


# ------------------------------------------------------------------ the tiny dataset, by hand


def test_block_by_hand(tiny):
    block = run(tiny, DummyAdapter(), label_facts=tiny_label_facts(tiny))
    block = block["citation_verification"]["expert"]["beside_the_score"]
    assert block["status"] == "recorded"
    controls = block["constructed_controls"]
    assert (controls["clean_passed"], controls["clean_total"]) == (1, 1)
    assert (controls["planted_rejected"], controls["planted_total"]) == (1, 2)
    assert controls["planted_passed"] == ["s2"]
    check = block["attention_check"]
    assert (check["read_only_caught_first_pass"], check["read_only_total"]) == (1, 1)
    assert (check["announced_caught_final"], check["announced_total"]) == (1, 1)
    assert check["known_wrong_labels"] == []
    assert block["ai_led_labels"] == {"count": 1, "of_labelled_items": 5}


def test_a_second_look_is_counted_apart_from_the_first_pass(tiny):
    """s2 first labelled 'supported' (fault missed), then corrected in a second look."""
    path = tiny / "labels" / "support.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    old = next(r for r in records if r["item_id"] == "s2")
    old.update(label="supported", reason=None)  # the first pass missed the planted fault
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    again = support_label("recheck-1", "s2", "partial", "wrong_number")
    again = again.model_copy(update={"supersedes": old["record_id"], "note": "recheck: number"})
    append_jsonl(path, again)

    result = run(tiny, DummyAdapter(), label_facts=tiny_label_facts(tiny))
    check = result["citation_verification"]["expert"]["beside_the_score"]["attention_check"]
    assert check["read_only_caught_first_pass"] == 0
    assert check["read_only_caught_final"] == 1


def test_expert_figures_are_withheld_when_the_result_has_no_block(tiny):
    """THE TEST THE STEP ASKS FOR: an expert figure without its company must not exist."""
    result = run(tiny, DummyAdapter())  # no facts file given
    assert result["citation_verification"]["expert"]["n"] == 5, "there IS an expert score"
    assert result["citation_verification"]["expert"]["beside_the_score"]["status"] != "recorded"
    html = render(result)
    expert = expert_section(html)
    assert not FIGURE.search(expert), "an expert figure is on the page with nothing beside it"
    assert WITHHELD in expert and "no label facts file was given" in expert
    assert figure_without_company(html) is None


def test_expert_figures_come_with_all_three_parts(tiny):
    html = render(run(tiny, DummyAdapter(), label_facts=tiny_label_facts(tiny)))
    expert = expert_section(html)
    assert "60.0%" in expert  # the hand-worked accuracy of tests/test_evalbench_report.py
    assert figure_without_company(html) is None
    for text in ("1 of 1", "1 of 2", "1 of 5", "Made-up labels on a seven-item dataset"):
        assert text in expert
    assert "no human label" in expert


def test_the_check_itself_catches_a_page_with_a_bare_figure(tiny):
    """The guard must be able to fail: cut the block out of a good page and it complains."""
    html = render(run(tiny, DummyAdapter(), label_facts=tiny_label_facts(tiny)))
    cut = re.sub(r'<div id="beside-the-score".*?</div><!--beside-->', "", html, flags=re.S)
    assert cut != html
    assert "no controls block" in figure_without_company(cut)


def test_a_result_written_before_this_rule_shows_no_expert_figure(tiny):
    result = run(tiny, DummyAdapter(), label_facts=tiny_label_facts(tiny))
    old = copy.deepcopy(result)
    del old["citation_verification"]["expert"]["beside_the_score"]
    assert not FIGURE.search(expert_section(render(old)))


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"dataset_version": "9.9.9"}, "is about tiny 9.9.9"),
        ({"clean_items": ["s1", "s2"]}, "both clean and planted fault"),
        ({"planted_fault_items": ["s2"]}, "does not split exactly the constructed items"),
        ({"attention_read_only_items": ["s1"]}, "not a planted fault"),
        ({"ai_led_items": ["nope"]}, "not in the dataset"),
        ({"limits": ""}, "limits"),
    ],
)
def test_a_wrong_facts_file_withholds_the_figures_and_says_why(tiny, changes, why):
    result = run(tiny, DummyAdapter(), label_facts=tiny_label_facts(tiny, **changes))
    block = result["citation_verification"]["expert"]["beside_the_score"]
    assert block["status"] == "not recorded" and why in block["reason"]
    assert not FIGURE.search(expert_section(render(result)))


def test_cli_run_and_report_carry_the_block(tiny, tmp_path, capsys):
    out = tmp_path / "r.json"
    args = ["run", "--dataset", str(tiny), "--adapter", "evalbench_dummy:DummyAdapter"]
    assert cli.main([*args, "--out", str(out), "--label-facts", str(tiny_label_facts(tiny))]) == 0
    printed = capsys.readouterr().out
    assert "controls  clean passed 1 of 1, planted faults rejected 1 of 2" in printed
    assert cli.main(["report", str(out)]) == 0
    assert figure_without_company((tmp_path / "r.html").read_text(encoding="utf-8")) is None

    # Without a facts file for this dataset the run says so, and the page shows no figure.
    assert cli.main([*args, "--out", str(out)]) == 0
    assert "expert figures will not be shown" in capsys.readouterr().out
    assert cli.main(["report", str(out)]) == 0
    assert not FIGURE.search(expert_section((tmp_path / "r.html").read_text(encoding="utf-8")))
    capsys.readouterr()


# ------------------------------------------------------------------ the real dataset


def test_real_facts_file_matches_the_label_log_and_the_dataset(real_result):
    """The figures LABEL-LOG.md states, recomputed from the label file and the checker."""
    block = real_result["citation_verification"]["expert"]["beside_the_score"]
    assert block["status"] == "recorded", block.get("reason")
    controls = block["constructed_controls"]
    assert (controls["clean_passed"], controls["clean_total"]) == (20, 20)
    assert (controls["planted_rejected"], controls["planted_total"]) == (18, 20)
    assert controls["planted_passed"] == ["con-E036", "con-E037"]
    check = block["attention_check"]
    assert check["read_only_total"] == 6
    assert check["read_only_caught_first_pass"] == 0
    assert check["read_only_caught_final"] == 3
    assert check["known_wrong_labels"] == ["con-E025", "con-E027", "con-E030"]
    assert (check["announced_caught_final"], check["announced_total"]) == (2, 2)
    assert block["ai_led_labels"] == {"count": 16, "of_labelled_items": 72}


def test_real_facts_agree_with_the_ai_labels_on_which_item_is_clean():
    """Two independent records of the construction: the facts file and the AI label file."""
    facts = load_facts(REAL_FACTS)
    path = REAL / "provisional" / "support_ai_labels.jsonl"
    ai = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    clean = {r["item_id"] for r in ai if r["label"] == "supported"}
    assert set(facts.clean_items) == clean
    assert set(facts.planted_fault_items) == {r["item_id"] for r in ai} - clean


def test_real_report_shows_no_expert_figure_alone(real_result, tmp_path):
    html = render(real_result)
    expert = expert_section(html)
    assert FIGURE.search(expert), "the real dataset has expert labels: a figure is expected"
    assert figure_without_company(html) is None
    for text in ("20 of 20", "18 of 20", "0 of 6", "3 of 6", "16 of 72", "pilot reading"):
        assert text in expert
    # The same result without its block: every figure goes.
    bare = copy.deepcopy(real_result)
    bare["citation_verification"]["expert"]["beside_the_score"] = {
        "status": "not recorded",
        "reason": "removed by the test",
    }
    assert not FIGURE.search(expert_section(render(bare)))
    write_result(real_result, tmp_path / "real.json")  # the result still serialises


def test_beside_the_score_needs_verdicts():
    block = beside_the_score(
        REAL_FACTS,
        dataset_name="patent-chem-v1",
        dataset_version="0.1.0",
        items=[],
        predicted={},
        expert_records=[],
    )
    assert block["status"] == "not recorded"
