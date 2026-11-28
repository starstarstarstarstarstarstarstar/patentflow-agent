"""`evalbench gate` (GATE-V1): the refusals, the ledger, and a weighted figure computed by hand."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evalbench.gate import (
    GateRefused,
    Labelled,
    load_and_check,
    run_gate,
    verdict,
    weighted,
)
from evalbench.metrics import wilson_interval

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-gate-v1"


# --------------------------------------------------------------------- the arithmetic, by hand
def test_weighted_rate_matches_a_hand_computation():
    # Stratum A: 10 labelled, 8 released, 1 of them wrong. Stratum B: 4 labelled, 2 released, both
    # correct. The checker releases 900 of pool A and 20 of pool B.
    sample = (
        [Labelled("A", True, True)] * 7
        + [Labelled("A", True, False)]
        + [Labelled("A", False, True)] * 2
        + [Labelled("B", True, True)] * 2
        + [Labelled("B", False, False)] * 2
    )
    r = weighted({"A": 900, "B": 20}, {"A": 1000, "B": 100}, sample)
    assert r["wrong_pass_rate"] == pytest.approx((900 * 1 / 8 + 20 * 0) / 920)
    ua, ub = wilson_interval(1, 8)[1], wilson_interval(0, 2)[1]
    assert r["wrong_pass_upper"] == pytest.approx((900 * ua + 20 * ub) / 920)
    # true-fact release: A 7 of 9 correct released, weight 1000*9/10; B 2 of 2, weight 100*2/4
    assert r["true_release"]["rate"] == pytest.approx((900 * 7 / 9 + 50 * 1.0) / 950)
    assert r["unweighted"] == {
        "released": 10,
        "wrong_released": 1,
        "correct": 11,
        "correct_released": 9,
    }
    assert r["verdict"] == "FAIL"


def test_verdicts():
    assert verdict(0.03, 0.05) == "FAIL"
    assert verdict(0.0, 0.037) == "PASS (PROVISIONAL)"
    assert verdict(0.01, 0.019) == "PASS"
    assert verdict(None, None).startswith("NO VERDICT")


def test_zero_wrong_in_100_released_is_only_provisional():
    sample = [Labelled("A", True, True)] * 100
    r = weighted({"A": 1000}, {"A": 1000}, sample)
    assert r["wrong_pass_rate"] == 0 and r["verdict"] == "PASS (PROVISIONAL)"


# --------------------------------------------------------------------- a small locked dataset
def _record(item, label="supported", kind="expert", reason=None, rid=None, supersedes=None):
    return {
        "schema_version": 1,
        "record_id": rid or f"lab-{item}",
        "labeler_id": "expert-1",
        "labeler_kind": kind,
        "label_pass": "first",
        "guide_version": "1.1",
        "created_at": datetime(2026, 11, 29, tzinfo=UTC).isoformat(),
        "note": "",
        "supersedes": supersedes,
        "task": "support",
        "item_id": item,
        "label": label,
        "reason": reason,
    }


@pytest.fixture
def gate(tmp_path):
    """A copy of the real gate dataset (items, lock, strata) with labels written by the test."""
    d = tmp_path / "gate"
    shutil.copytree(REAL, d, ignore=shutil.ignore_patterns("labels", "gate_ledger.jsonl"))
    (d / "labels").mkdir()
    rules = tmp_path / "rules.py"
    rules.write_text("# locked\n")
    lock_path = d / "sampling" / "gate_lock.json"
    lock = json.loads(lock_path.read_text())
    lock["rules_v7_sha256"] = hashlib.sha256(rules.read_bytes()).hexdigest()
    lock_path.write_text(json.dumps(lock))
    return d, rules, lock


def _write_labels(d, records):
    (d / "labels" / "support.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))


def _all_supported(lock):
    return [_record(i) for i in lock["item_ids"]]


def check(d, rules, ancestor=True):
    return load_and_check(d, rules_file=rules, is_ancestor=lambda c: ancestor)


def test_refuses_without_labels(gate):
    d, rules, _ = gate
    with pytest.raises(GateRefused, match="no label file"):
        check(d, rules)


def test_refuses_another_rules_file(gate):
    d, rules, lock = gate
    _write_labels(d, _all_supported(lock))
    rules.write_text("# changed\n")
    with pytest.raises(GateRefused, match="hash differs"):
        check(d, rules)


def test_refuses_an_unlocked_checker(gate):
    d, rules, lock = gate
    lock["rules_v7_sha256"] = None
    (d / "sampling" / "gate_lock.json").write_text(json.dumps(lock))
    with pytest.raises(GateRefused, match="no v7 rules hash"):
        check(d, rules)


def test_refuses_when_the_rule_came_after_head(gate):
    d, rules, lock = gate
    _write_labels(d, _all_supported(lock))
    with pytest.raises(GateRefused, match="not an ancestor"):
        check(d, rules, ancestor=False)


def test_refuses_a_changed_item_file(gate):
    d, rules, lock = gate
    _write_labels(d, _all_supported(lock))
    p = d / "support_items.jsonl"
    p.write_text(p.read_text().replace('"statement": "', '"statement": "X', 1))
    with pytest.raises(GateRefused, match="differs from the locked sample"):
        check(d, rules)


def test_refuses_ai_labels(gate):
    d, rules, lock = gate
    recs = _all_supported(lock)
    recs[0] = _record(lock["item_ids"][0], kind="ai")
    _write_labels(d, recs)
    with pytest.raises(GateRefused, match="AI label"):
        check(d, rules)


def test_refuses_labels_outside_the_sample(gate):
    d, rules, lock = gate
    _write_labels(d, [*_all_supported(lock), _record("sys-000000000000")])
    with pytest.raises(GateRefused, match="outside the locked 150"):
        check(d, rules)


def test_refuses_an_incomplete_label_file(gate):
    d, rules, lock = gate
    _write_labels(d, _all_supported(lock)[:149])
    with pytest.raises(GateRefused, match="1 of 150 items have no expert label"):
        check(d, rules)


def test_ai_led_labels_are_left_out_and_corrections_counted(gate):
    d, rules, lock = gate
    ids = lock["item_ids"]
    recs = _all_supported(lock)
    recs.append(
        _record(
            ids[1],
            label="partial",
            reason="over_generalised",
            rid="lab-fix",
            supersedes=f"lab-{ids[1]}",
        )
    )
    _write_labels(d, recs)
    (d / "labels" / "ai_led.json").write_text(json.dumps([ids[0]]))
    c = check(d, rules)
    assert c["ai_led"] == {ids[0]} and c["corrections"] == 1 and c["labels"][ids[1]] == "partial"


def test_ledger_is_append_only_and_attempt_1_stays(gate):
    d, rules, lock = gate
    ids = lock["item_ids"]
    _write_labels(d, _all_supported(lock))
    strata = json.loads((d / "sampling" / "gate_strata.json").read_text())
    pool = [(strata[i], None) for i in ids]  # pool sizes are checked against the lock
    lock["test_pool_sizes_v6"] = {s: sum(v == s for v in strata.values()) for s in ("A", "B")}
    (d / "sampling" / "gate_lock.json").write_text(json.dumps(lock))
    released_all = {"v7": lambda item: True}
    kw = dict(
        checkers=released_all, pool=pool, rules_file=rules, is_ancestor=lambda c: True, head="test"
    )
    text1, result, a1 = run_gate(d, **kw)
    text2, _, a2 = run_gate(d, **kw)
    assert (a1, a2) == (1, 2)
    assert "THE result" in text1 and "does not replace it" in text2
    assert result["v7"]["wrong_pass_rate"] == 0
    assert result["v7"]["verdict"] == "PASS (PROVISIONAL)"
    lines = (d / "gate_ledger.jsonl").read_text().splitlines()
    assert [json.loads(x)["attempt"] for x in lines] == [1, 2]


def test_gate_1_attempt_1_is_on_record_and_the_frozen_v7_reproduces_it(tmp_path):
    # Gate 1 was scored once (2026-11-28): checker version 7 FAILED. Since version 8, version 7
    # is scored from its frozen copy; on a copy of the dataset that copy must give the same figure.
    rows = [json.loads(x) for x in (REAL / "gate_ledger.jsonl").read_text().splitlines()]
    first = rows[0]
    assert first["attempt"] == 1 and first["result"]["v7"]["verdict"] == "FAIL"
    d = tmp_path / "gate1"
    shutil.copytree(REAL, d)
    _, result, attempt = run_gate(d, is_ancestor=lambda c: True, head="test")
    assert attempt == len(rows) + 1
    for name in ("v5", "v6", "v7"):
        assert result[name]["wrong_pass_rate"] == first["result"][name]["wrong_pass_rate"]
        assert result[name]["verdict"] == first["result"][name]["verdict"]
    assert (REAL / "gate_ledger.jsonl").read_text().count("\n") == len(rows)
