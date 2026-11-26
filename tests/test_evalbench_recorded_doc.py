"""The Markdown account of a recorded run is written by code from the result file.

The scripted adapter of `test_evalbench_recorded` gives a run whose numbers are known by hand
(see that file's docstring): latency per repeat 3.0, 4.0, 5.0 seconds; recall 0.5, 1.0, 0.5.
"""

import json

import pytest
from evalbench_dummy import build_tiny_dataset
from test_evalbench_recorded import PRICES, Scripted, ScriptedLocal

from evalbench.pools import freeze_questions
from evalbench.recorded import run_recorded
from evalbench.recorded_doc import build_markdown, main, refusal

UNREVIEWED = "Written by an AI. Frozen without item-by-item expert review."


@pytest.fixture
def folder(tmp_path):
    made = build_tiny_dataset(tmp_path / "ds", notes=UNREVIEWED)
    assert freeze_questions(made, confirm=True)[0] == 0
    return made


def doc_of(result, stale=()) -> str:
    return build_markdown(result, file_name="run.recorded.json", stale=stale, title="Run")


def test_the_numbers_in_the_document_are_the_numbers_in_the_file(folder):
    text = doc_of(run_recorded(folder, ScriptedLocal(), repeats=3, quantisation="Q4_K_M"))
    assert "| Required-fact recall (provisional) | 0.500 | 1.000 | 0.500 | 0.667 |" in text
    assert "| Latency, all questions (s) | 3.0 | 4.0 | 5.0 | 4.0 | 3.0 to 5.0 |" in text
    assert "| Latency, stage extract (s) | 2.5 | 3.5 | 4.5 | 3.5 | 2.5 to 4.5 |" in text
    assert "| Prompt tokens | 2,000 | 2,000 | 2,000 | 2,000 |" in text
    assert "repeat 2: 2 of 2 matchable facts (2 required)" in text
    # One row per question, one cell per repeat: facts matched and seconds.
    assert "| q1 | 1/1 · 1.0 s | 1/1 · 1.5 s | 1/1 · 2.0 s |" in text


def test_the_document_carries_its_limits_and_the_cost_wording(folder):
    text = doc_of(run_recorded(folder, ScriptedLocal(), repeats=3, quantisation="Q4_K_M"))
    assert "AI-written, unreviewed questions: 2 of 2" in text
    assert "not audited" in text and "not an expert figure" in text
    assert "**$0 in API charges.**" in text
    assert "not measured" in text and "$0 in total" not in text
    assert "## The STALE rule" in text and "current, not stale" in text
    assert "`model.quantisation` | `Q4_K_M`" in text
    assert "—" not in text  # the house rule for documents: no em dashes


def test_a_stale_run_says_so_at_the_top(folder):
    result = run_recorded(folder, ScriptedLocal(), repeats=1, quantisation="Q4_K_M")
    text = doc_of(result, stale=["dataset version was 0.1.0, it is now 0.2.0"])
    assert text.index("**STALE: dataset version was 0.1.0") < text.index("## What this is")


def test_a_failed_question_is_named_and_its_repeat_has_no_total(folder):
    result = run_recorded(
        folder, Scripted(fail_on={4}), repeats=3, quantisation="Q4_K_M", prices=PRICES
    )
    text = doc_of(result)
    assert "| Required-fact recall (provisional) | 0.500 | none | 0.500 | none | none |" in text
    assert "- repeat 2, q2: scripted failure" in text
    assert "| q2 | 0/1 · 2.0 s | FAILED | 0/1 · 3.0 s |" in text
    assert "API charges (USD) per repeat" in text  # an API model: no "$0" sentence


def test_what_is_never_written_up(folder):
    one = run_recorded(folder, ScriptedLocal(), repeats=1, quantisation="Q4_K_M", questions=["q1"])
    assert "subset run (1 of 2 questions)" in refusal(one, allow_unfinished=True)
    partials = []
    run_recorded(
        folder, ScriptedLocal(), repeats=2, quantisation="Q4_K_M", on_repeat=partials.append
    )
    assert "unfinished: 1 of 2 repeats" in refusal(partials[0], allow_unfinished=False)
    assert refusal(partials[0], allow_unfinished=True) is None
    assert doc_of(partials[0]).startswith("# Run\n\n**UNFINISHED: 1 of 2 repeats.**")
    assert refusal(partials[1], allow_unfinished=False) is None


def test_the_command_writes_the_file_or_refuses(folder, tmp_path, capsys):
    partials = []
    run_recorded(
        folder, ScriptedLocal(), repeats=2, quantisation="Q4_K_M", on_repeat=partials.append
    )
    half, whole = tmp_path / "half.json", tmp_path / "whole.json"
    half.write_text(json.dumps(partials[0]))
    whole.write_text(json.dumps(partials[1]))
    out = tmp_path / "doc.md"
    assert main([str(half), "--dataset", str(folder), "--out", str(out)]) == 1
    assert "unfinished" in capsys.readouterr().err and not out.exists()
    assert main([str(whole), "--dataset", str(folder), "--out", str(out)]) == 0
    assert "current, not stale" in out.read_text()


def test_a_limit_only_the_operator_knows_can_be_added(folder, tmp_path):
    result = run_recorded(folder, ScriptedLocal(), repeats=1, quantisation="Q4_K_M")
    source, out = tmp_path / "r.json", tmp_path / "doc.md"
    source.write_text(json.dumps(result))
    said = "Other jobs used the machine during repeats 2 and 3."
    assert main([str(source), "--dataset", str(folder), "--out", str(out), "--limit", said]) == 0
    text = out.read_text()
    assert f"- {said}" in text
    assert text.index(said) < text.index("## Results")
