"""Round 2 retrieval scripts: they must count on-topic the BEFORE way and never touch the BEFORE files."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_replay_counts_on_topic_exactly_like_the_before_runner():
    """The replay copies the BEFORE rule (prefix match, spaces ignored). If the copy drifts, before
    and after stop being comparable, so check it against the BEFORE runner on awkward codes."""
    replay = _load("replay_plans", ROOT / "benchmarks/retrieval_round2/replay_plans.py")
    q = {"cpc": ["C09G", "H01L 21"]}
    docs = [
        SimpleNamespace(cpc=["C09G 1/02"]),  # on-topic
        SimpleNamespace(
            cpc=["H01L21/304"]
        ),  # on-topic: the query prefix has a space, the code none
        SimpleNamespace(cpc=["H01L 21/306"]),  # on-topic: the space falls inside the prefix
        SimpleNamespace(cpc=["H01L 23/00"]),  # not: H01L but not H01L21
        SimpleNamespace(cpc=["B24B 37/04", "C09K 3/14"]),  # not
        SimpleNamespace(cpc=[]),  # not
    ]
    assert replay.on_class(q, docs) == 3
    # The BEFORE runner's own inline rule, the same five documents.
    expected = tuple(c.replace(" ", "") for c in q["cpc"])
    before = sum(1 for d in docs if any(c.replace(" ", "").startswith(expected) for c in d.cpc))
    assert before == 3


def test_rerun_writes_beside_itself_with_the_engine_off():
    rerun = _load("rerun_benchmark", ROOT / "benchmarks/retrieval_round2/rerun_benchmark.py")
    assert rerun.OUT != ROOT / "benchmarks/results"
    assert rerun.OUT.parent == ROOT / "benchmarks/retrieval_round2"
    assert rerun.ROUND2["PATENTFLOW_ENGINE_RETRIEVAL"] == "off"
    assert rerun.ROUND2["PATENTFLOW_ENGINE_LLM"] == "off"
    assert rerun.ROUND2["PATENTFLOW_BULK_INDEX_PATH"].endswith("bulk_index_r2.sqlite3")
