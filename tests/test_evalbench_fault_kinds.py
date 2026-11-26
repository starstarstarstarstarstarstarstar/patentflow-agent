"""Constructed controls, counted by the KIND of fault that was planted.

"18 of 20 planted faults rejected" hides which faults get through. When the facts file says
what kind of fault each planted item carries, the result counts each kind on its own.

Hand-worked from `tiny_label_facts` (tests/evalbench_dummy.py): the dummy system says
"supported" on s2 (a planted fault it lets through) and "unsupported" on s4 (one it rejects).
"""

from evalbench_dummy import DummyAdapter, add_expert_labels, build_tiny_dataset, tiny_label_facts

from evalbench.runner import run


def controls_of(result: dict) -> dict:
    return result["citation_verification"]["expert"]["beside_the_score"]


def tiny_folder(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    add_expert_labels(folder)
    return folder


def test_planted_faults_are_counted_by_kind(tmp_path) -> None:
    folder = tiny_folder(tmp_path)
    facts = tiny_label_facts(folder, planted_fault_kinds={"s2": "number", "s4": "negation"})
    block = controls_of(run(folder, DummyAdapter(), label_facts=facts))
    assert block["status"] == "recorded"
    controls = block["constructed_controls"]
    assert controls["by_fault_kind"] == {
        "negation": {"total": 1, "rejected": 1, "passed": [], "verdicts": {"unsupported": 1}},
        "number": {"total": 1, "rejected": 0, "passed": ["s2"], "verdicts": {"supported": 1}},
    }
    # The clean items the system did NOT pass, by id: the other half of the same table.
    assert controls["clean_failed"] == []
    # The totals that were there before are still there, and still add up.
    assert (controls["planted_total"], controls["planted_rejected"]) == (2, 1)


def test_a_facts_file_without_kinds_gives_the_block_it_always_gave(tmp_path) -> None:
    folder = tiny_folder(tmp_path)
    block = controls_of(run(folder, DummyAdapter(), label_facts=tiny_label_facts(folder)))
    assert "by_fault_kind" not in block["constructed_controls"]
    assert "clean_failed" not in block["constructed_controls"]


def test_kinds_must_name_every_planted_item_and_no_other(tmp_path) -> None:
    folder = tiny_folder(tmp_path)
    # s4 is planted but has no kind: a table "by kind" would silently leave it out.
    facts = tiny_label_facts(folder, planted_fault_kinds={"s2": "number"})
    block = controls_of(run(folder, DummyAdapter(), label_facts=facts))
    assert block["status"] == "not recorded"
    assert "fault kind" in block["reason"]
