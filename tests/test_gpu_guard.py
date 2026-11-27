"""The benchmark must not be timed on a shared GPU without anyone knowing.

2026-11-27: the round 2 rerun generated at about 71 tokens a second against about 122 before,
and nothing in its records said what else was using the graphics card. These tests cover the
check that now runs before the first question and the numbers written for each question.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def guard():
    spec = importlib.util.spec_from_file_location(
        "gpu_guard", ROOT / "benchmarks/retrieval_round2/gpu_guard.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Real `nvidia-smi pmon -s u` layout; "-" means no activity, and a name can hold a space.
PMON = """\
# gpu         pid   type     sm    mem    enc    dec    jpg    ofa    command
# Idx           #    C/G      %      %      %      %      %      %    name
    0        100      G     40     11      -      -      -      -    game
    0        200      C     55     30      -      -      -      -    node
    0        300      G      -      -      -      -      -      -    Some App --
    0        100      G     60     15      -      -      -      -    game
    0        200      C     45     25      -      -      -      -    node
    0        300      G      6      1      -      -      -      -    Some App --
    0          -      -      -      -      -      -      -      -    -
"""


def test_pmon_rows_are_read_with_idle_as_zero_and_spaced_names(guard):
    rows = guard.parse_pmon(PMON)
    assert (100, "game", 40.0) in rows
    assert (300, "Some App --", 0.0) in rows
    assert len(rows) == 6  # the empty "-" row is not a process


def test_other_share_leaves_out_the_model_server_and_averages_over_samples(guard):
    rows = guard.parse_pmon(PMON)
    others = guard.other_shares(rows, samples=2, is_model_server=lambda pid: pid == 200)
    assert others == {"game (pid 100)": 50.0, "Some App -- (pid 300)": 3.0}


def test_effective_rate_separates_the_two_recorded_runs(guard):
    """Totals from the stored result files: the earlier run and the slow rerun."""
    before = {
        "completion_tokens": 521966,
        "stage_seconds": {"extract": 3678.8, "synthesize": 613.1},
    }
    after = {
        "completion_tokens": 552506,
        "stage_seconds": {"extract": 6660.2, "synthesize": 1086.5},
    }
    assert guard.effective_tok_s(before) == pytest.approx(121.6, abs=0.1)
    assert guard.effective_tok_s(after) == pytest.approx(71.3, abs=0.1)
    assert guard.effective_tok_s({"completion_tokens": 0, "stage_seconds": {}}) is None


def _runner(guard, rates):
    seen = iter(rates)
    waits: list[float] = []
    now = [0.0]

    def sleep(s):
        waits.append(s)
        now[0] += s

    return seen, waits, dict(sleep=sleep, clock=lambda: now[0])


def test_a_slow_gpu_is_refused_at_once_when_no_waiting_was_asked_for(guard):
    seen, waits, kw = _runner(guard, [72.0])
    ok, rate = guard.wait_for_speed(lambda: next(seen), floor=100.0, wait_s=0, **kw)
    assert (ok, rate, waits) == (False, 72.0, [])


def test_waiting_ends_as_soon_as_the_gpu_is_fast_enough(guard):
    seen, waits, kw = _runner(guard, [60.0, 75.0, 128.0, 1.0])
    ok, rate = guard.wait_for_speed(lambda: next(seen), floor=100.0, wait_s=600, every_s=60, **kw)
    assert (ok, rate, waits) == (True, 128.0, [60, 60])


def test_waiting_gives_up_at_the_deadline(guard):
    seen, waits, kw = _runner(guard, [70.0] * 10)
    ok, _ = guard.wait_for_speed(lambda: next(seen), floor=100.0, wait_s=150, every_s=60, **kw)
    assert ok is False
    assert sum(waits) <= 150
