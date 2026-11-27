"""The real-faults-v0 dataset: its script proofs, its separation of sources, its published counts.

The dataset is built from the private run database, which CI does not have. These tests read only
the committed files, so they run anywhere.
"""

from __future__ import annotations

import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "datasets" / "real-faults-v0"


def _module(name: str):
    path = ROOT / "benchmarks" / "real_faults" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"real_faults_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = _module("build")


def rows(name: str) -> list[dict]:
    text = (DATA / f"{name}.jsonl").read_text(encoding="utf-8")
    return [json.loads(x) for x in text.splitlines() if x.strip()]


# ------------------------------------------------------------------------- the script's proofs


def test_spacing_case_and_dashes_are_not_a_fault():
    # Patent XML writes "H 2 O 2" and a minus sign; a model writes "h2o2" and a hyphen.
    assert build.quote_fault("H2O2 at -40 C", "treated with h 2 o 2 at −40 C here") is None


def test_quote_joined_from_two_places_is_spliced():
    passage = "The slurry contains ceria particles. It is stirred. The pH is adjusted to 4."
    assert build.quote_fault("contains ceria particles. The pH is adjusted", passage) == (
        "quote_spliced"
    )
    assert build.quote_fault("contains ceria particles ... adjusted to 4", passage) == (
        "quote_spliced"
    )


def test_quote_with_other_words_is_not_in_passage():
    assert build.quote_fault("contains alumina particles", "contains ceria particles") == (
        "quote_not_in_passage"
    )


def test_numbers_in_any_written_form_count_as_present():
    assert build.numbers_missing("1,200 mAh and 0.50 g", "1200 mAh and 0.5 g") == []
    assert build.numbers_missing("1,2-dichloroethane", "a 1 and a 2") == []
    assert build.numbers_missing("heated at 450 C", "heated at 400 C") == ["450"]


def test_punctuation_only_difference_is_marked():
    passage = "coated from a dispenser (a needle), gravure roll, or rotary stencil). Of these"
    quote = "coated from a dispenser (a needle), gravure roll, or rotary stencil."
    assert build.quote_fault(quote, passage) == "quote_not_in_passage"
    assert build.punctuation_only(quote, passage)
    assert not build.punctuation_only("coated from a brush", passage)


# ------------------------------------------------------------------------ the sources stay apart


def test_each_file_holds_one_source_and_no_item_is_in_two():
    seen: dict[str, str] = {}
    for name in ("expert", "script", "ai_reading"):
        for r in rows(name):
            assert r["source"] == name
            assert r["item_id"] not in seen, f"{r['item_id']} is in {seen.get(r['item_id'])} too"
            seen[r["item_id"]] = name


def test_ai_readings_are_marked_and_every_sampled_item_was_read_once():
    sample = rows("sampling/ai_reading_sample")
    reading = rows("ai_reading")
    assert sorted(r["item_id"] for r in sample) == sorted(r["item_id"] for r in reading)
    assert {r["reader"] for r in reading} == {"Claude (AI)"}
    assert all(r["reason"] for r in reading)
    # The page the reader read shows no verdict and no stratum.
    assert all(set(r) == {"n", "item_id", "statement", "quote", "passage_text"} for r in sample)


def test_ai_led_expert_labels_are_marked():
    marked = {r["item_id"] for r in rows("expert") if r["ai_led"]}
    assert marked <= build.AI_LED
    assert len(marked) == 4


def test_nothing_is_planted_every_item_is_a_model_output():
    for name in ("expert", "script", "ai_reading"):
        assert {r["produced_by"] for r in rows(name)} == {"qwen/qwen3.5-9b"}


# ---------------------------------------------------------------------- the published counts


def test_readme_counts_match_the_files():
    readme = (DATA / "README.md").read_text(encoding="utf-8")
    counts = {
        "expert": Counter(r["truth"] for r in rows("expert")),
        "script": Counter(r["truth"] for r in rows("script")),
        "ai_reading": Counter(r["truth"] for r in rows("ai_reading")),
    }
    for name, c in counts.items():
        line = re.search(rf"^\| `{name}` \| (\d+) \| (\d+) \|", readme, re.M)
        assert line, f"README has no count line for {name}"
        assert (int(line.group(1)), int(line.group(2))) == (c["fault"], c["correct"]), name


def test_results_file_is_what_the_data_gives():
    score = _module("score")
    assert score.main(["--check"]) == 0
