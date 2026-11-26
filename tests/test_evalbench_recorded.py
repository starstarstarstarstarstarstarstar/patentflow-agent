"""The recorded tier: manifests, repeats kept apart, cost, and the stale warning.

No real model runs here. Two stand-ins are used:

1. `Scripted`: a dummy adapter whose "runs" are a fixed script, so every expected number
   below can be worked out by hand.
2. PatentFlow's own built-in mock model, through the real adapter, to prove the plumbing.

THE SCRIPT (2 frozen questions, 3 repeats, so 6 calls in this order: q1 q2 q1 q2 q1 q2)

    call  repeat  question  latency  prompt  completion  required fact found?
     1      1       q1       1.0 s    1000      400       yes
     2      1       q2       2.0 s    1000      600       no
     3      2       q1       1.5 s    1000      500       yes
     4      2       q2       2.5 s    1000      700       yes
     5      3       q1       2.0 s    1000      600       yes
     6      3       q2       3.0 s    1000      800       no

    per repeat        latency   prompt   completion   facts found of 2   recall
       1               3.0 s     2000      1000            1               0.5
       2               4.0 s     2000      1200            2               1.0
       3               5.0 s     2000      1400            1               0.5
    mean               4.0 s     2000      1200                            2/3
    range            3.0..5.0  2000..2000 1000..1400                     0.5..1.0

    Price table used in the tests (made up): $2 per million prompt tokens, $6 per million
    completion tokens.
       repeat 1: 2000*2/1e6 + 1000*6/1e6 = 0.004 + 0.0060 = 0.0100
       repeat 2: 2000*2/1e6 + 1200*6/1e6 = 0.004 + 0.0072 = 0.0112
       repeat 3: 2000*2/1e6 + 1400*6/1e6 = 0.004 + 0.0084 = 0.0124     mean 0.0112

    q1 also emits one claim the system held back (`reported=False`): 2 claims, 1 reported.
    With q2's one claim that is 2 reported claims per repeat.
"""

import json
from pathlib import Path

import pytest
from evalbench_dummy import DummyAdapter, build_tiny_dataset

from evalbench import cli
from evalbench.adapters.base import AdapterError, CitedClaim, QuestionRun
from evalbench.io import load_manifest, save_manifest
from evalbench.pools import freeze_questions
from evalbench.recorded import (
    EMPTY_PRICES,
    MOCK_WARNING,
    NOT_MEASURED,
    PRICES_SCHEMA,
    compare_identity,
    cost_of,
    dataset_identity,
    hardware,
    identity_of,
    load_prices,
    run_recorded,
    spread,
    stale_reasons,
)
from evalbench.runner import RunError, run

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-chem-v1"

LATENCY = [1.0, 2.0, 1.5, 2.5, 2.0, 3.0]
COMPLETION = [400, 600, 500, 700, 600, 800]
PRICES = {
    "schema": PRICES_SCHEMA,
    "currency": "USD",
    "as_of": "2026-01-01",
    "source": "made up for the tests",
    "models": {"test-api-model": {"prompt_per_million": 2.0, "completion_per_million": 6.0}},
}
API_FACTS = {
    "model": "test-api-model",
    "backend": "test",
    "temperature": 0.0,
    "verifier_version": 7,
    "prompt_hash": "a" * 64,
    "runs_locally": False,
    "is_result": True,
}


class Scripted(DummyAdapter):
    """Follows the script in the module docstring. `fail_on` = call numbers that fail."""

    name = "scripted"

    def __init__(self, facts=None, fail_on=()):
        super().__init__()
        self.facts = dict(API_FACTS if facts is None else facts)
        self.fail_on = set(fail_on)
        self.calls = 0

    def model_facts(self):
        return dict(self.facts)

    def run_question(self, question):
        self.calls += 1
        n = self.calls
        if n in self.fail_on:
            raise AdapterError("scripted failure")
        if question.item_id == "q1":
            claims = (
                CitedClaim(
                    statement="The membrane is calcined at 500° C. for 2 hours.",
                    quote="calcined at 500° C. for 2 hours",
                    doc_id="D1",
                    passage_id="D1:p1",
                ),
                CitedClaim(
                    statement="It separates water from ethanol.",
                    quote="separates water from ethanol",
                    doc_id="D1",
                    passage_id="D1:p2",
                    reported=False,
                ),
            )
        else:
            found = n == 4  # only the second repeat states the q2 fact in full
            claims = (
                CitedClaim(
                    statement=(
                        "A zeolite catalyst is calcined at 600° C."
                        if found
                        else "A catalyst is calcined."
                    ),
                    quote="A zeolite catalyst is calcined at 600° C.",
                    doc_id="D3",
                    passage_id="D3:p1",
                ),
            )
        return QuestionRun(
            question_id=question.item_id,
            claims=claims,
            retrieved_doc_ids=("D1", "D3"),
            latency_s=LATENCY[n - 1],
            # Two made-up stages: planning always takes 0.25 s, extracting takes the rest.
            stage_latency_s={"plan": 0.25, "extract": LATENCY[n - 1] - 0.25},
            prompt_tokens=1000,
            completion_tokens=COMPLETION[n - 1],
            model=str(self.facts["model"]),
        )


class ScriptedLocal(Scripted):
    """The same script as a model on the owner's own machine. Built with no arguments, so
    the command line can load it as `test_evalbench_recorded:ScriptedLocal`."""

    def __init__(self):
        super().__init__({**API_FACTS, "model": "test-local-model", "runs_locally": True})


@pytest.fixture
def frozen(tmp_path):
    """The tiny dataset with its two questions frozen. No label of any kind is needed."""
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    return folder


@pytest.fixture
def api_run(frozen):
    return run_recorded(frozen, Scripted(), repeats=3, quantisation="Q4_K_M", prices=PRICES)


# ------------------------------------------------------------------ small pieces, by hand


def test_spread_by_hand():
    assert spread([3.0, 4.0, 5.0]) == {
        "values": [3.0, 4.0, 5.0],
        "measured": 3,
        "mean": 4.0,
        "min": 3.0,
        "max": 5.0,
    }
    # One repeat without a value: no mean, no range. An average over two of three repeats
    # would read as an average over all three.
    partial = spread([3.0, None, 5.0])
    assert (partial["measured"], partial["mean"], partial["min"], partial["max"]) == (
        2,
        None,
        None,
        None,
    )
    assert spread([])["mean"] is None


def test_cost_by_hand():
    # 1000 * 2 / 1e6 + 500 * 6 / 1e6 = 0.002 + 0.003 = 0.005
    paid = cost_of(PRICES, "test-api-model", False, 1000, 500)
    assert paid["api_charges_usd"] == pytest.approx(0.005)
    assert paid["computing_cost_usd"] is None

    local = cost_of(PRICES, "anything", True, 1000, 500)
    # $0 in API charges is a true zero. The computing cost is NOT zero: it is unknown.
    assert local["api_charges_usd"] == 0.0
    assert (local["computing_cost_usd"], local["computing_cost"]) == (None, NOT_MEASURED)


def test_an_unknown_cost_is_none_never_zero():
    no_price = cost_of(EMPTY_PRICES, "test-api-model", False, 1000, 500)
    assert no_price["api_charges_usd"] is None and "no price" in no_price["api_charges_basis"]
    no_tokens = cost_of(PRICES, "test-api-model", False, None, 500)
    assert no_tokens["api_charges_usd"] is None and "token" in no_tokens["api_charges_basis"]
    unknown_place = cost_of(PRICES, "test-api-model", None, 1000, 500)
    assert unknown_place["api_charges_usd"] is None


def test_the_built_in_price_table_invents_no_price(tmp_path):
    assert load_prices(None)["models"] == {}
    bad = tmp_path / "prices.json"
    bad.write_text('{"models": {}}')
    with pytest.raises(RunError, match="schema"):
        load_prices(bad)


def test_hardware_names_the_machine_not_the_person():
    assert set(hardware()) == {"system", "machine", "cpu", "ram_gb", "gpu", "python"}


# ------------------------------------------------------------------ the scripted run, by hand


def test_repeats_are_kept_apart_with_mean_and_range(api_run):
    assert (api_run["schema"], api_run["tier"]) == ("evalbench.recorded/1", "recorded")
    assert [r["manifest"]["repeat"] for r in api_run["repeats"]] == [1, 2, 3]
    s = api_run["summary"]
    assert s["latency_s"]["values"] == [3.0, 4.0, 5.0]
    assert (s["latency_s"]["mean"], s["latency_s"]["min"], s["latency_s"]["max"]) == (4.0, 3.0, 5.0)
    assert s["prompt_tokens"]["values"] == [2000, 2000, 2000]
    assert s["completion_tokens"]["values"] == [1000, 1200, 1400]
    assert s["completion_tokens"]["mean"] == 1200
    assert s["claims_reported"]["values"] == [2, 2, 2]


def test_required_fact_recall_per_repeat_by_hand(api_run):
    recall = api_run["summary"]["required_fact_recall"]
    assert recall["values"] == [0.5, 1.0, 0.5]
    assert recall["mean"] == pytest.approx(2 / 3)
    assert (recall["min"], recall["max"]) == (0.5, 1.0)
    second = api_run["repeats"][1]
    assert second["totals"]["required_fact_recall"]["matched"] == 2
    q1 = second["per_question"][0]
    assert (q1["claims"], q1["claims_reported"]) == (2, 1)
    assert "not audited" in api_run["notes"]["matcher"]


def test_cost_of_the_scripted_run_by_hand(api_run):
    charges = api_run["summary"]["api_charges_usd"]
    assert charges["values"] == pytest.approx([0.0100, 0.0112, 0.0124])
    assert charges["mean"] == pytest.approx(0.0112)


def test_a_local_model_costs_zero_in_api_charges_and_unmeasured_in_computing(frozen):
    result = run_recorded(frozen, ScriptedLocal(), repeats=3, quantisation="Q4_K_M")
    assert result["summary"]["api_charges_usd"]["values"] == [0.0, 0.0, 0.0]
    assert result["summary"]["computing_cost"] == NOT_MEASURED
    for r in result["repeats"]:
        assert r["totals"]["cost"]["computing_cost_usd"] is None


def test_every_repeat_carries_a_full_manifest(api_run, frozen):
    pinned = load_manifest(frozen).files
    for r in api_run["repeats"]:
        m = r["manifest"]
        assert {"git_commit", "git_dirty", "evalbench_version"} <= set(m)
        assert (m["dataset"]["name"], m["dataset"]["version"]) == ("tiny", "0.1.0")
        assert m["dataset"]["corpus_sha256"] == pinned["corpus.jsonl.gz"].sha256
        assert m["dataset"]["questions_sha256"] == pinned["questions.jsonl"].sha256
        assert m["model"] == {
            "name": "test-api-model",
            "quantisation": "Q4_K_M",
            "temperature": 0.0,
            "backend": "test",
            "runs_locally": False,
        }
        assert (m["verifier_version"], m["prompt_hash"]) == (7, "a" * 64)
        assert set(m["hardware"]) == {"system", "machine", "cpu", "ram_gb", "gpu", "python"}
        assert m["started_at"] <= m["finished_at"]
        assert m["is_result"] is True


def test_a_failed_question_leaves_that_repeat_without_totals(frozen):
    result = run_recorded(
        frozen, Scripted(fail_on={4}), repeats=3, quantisation="Q4_K_M", prices=PRICES
    )
    second = result["repeats"][1]["totals"]
    assert second["questions_failed"] == ["q2"]
    assert second["latency_s"] is None and second["required_fact_recall"] is None
    assert second["prompt_tokens"] is None
    recall = result["summary"]["required_fact_recall"]
    # Repeats 1 and 3 keep their values; the mean over all three does not exist.
    assert recall["values"] == [0.5, None, 0.5]
    assert (recall["measured"], recall["mean"]) == (2, None)


# ------------------------------------------------------------------ refusals


def test_a_real_model_without_its_quantisation_is_refused_before_any_call(frozen):
    adapter = Scripted()
    with pytest.raises(RunError, match="quantisation"):
        run_recorded(frozen, adapter, repeats=3)
    assert adapter.calls == 0


def test_an_adapter_that_does_not_describe_its_model_is_refused(frozen):
    with pytest.raises(RunError, match="model_facts"):
        run_recorded(frozen, DummyAdapter(), repeats=3)
    with pytest.raises(RunError, match="at least one repeat"):
        run_recorded(frozen, Scripted(), repeats=0, quantisation="Q4_K_M")


def test_draft_questions_are_never_run(tmp_path):
    adapter = Scripted()
    folder = build_tiny_dataset(tmp_path / "ds")  # drafts only, nothing frozen
    with pytest.raises(RunError, match="no question has been frozen"):
        run_recorded(folder, adapter, repeats=3, quantisation="Q4_K_M")
    assert adapter.calls == 0


def test_no_recorded_result_sits_inside_the_real_dataset():
    """The questions were frozen on 2026-11-26, so a recorded run on the real dataset is no
    longer refused (the test that said so asked to be deleted at that point). What stays true:
    a recorded result is written under var/, never into the dataset folder."""
    assert not list(REAL.rglob("*.recorded.json")), "no recorded result belongs in the dataset"


# ------------------------------------------------------------------ the mock model


def test_the_mock_model_drives_the_whole_tier_and_is_never_a_result(frozen):
    from evalbench.adapters.patentflow import PatentFlowAdapter
    from patentflow.config import Settings

    adapter = PatentFlowAdapter(settings=Settings(llm_backend="mock", _env_file=None))
    result = run_recorded(frozen, adapter, repeats=3)
    assert result["is_result"] is False and result["warning"] == MOCK_WARNING
    assert len(result["repeats"]) == 3
    for r in result["repeats"]:
        m = r["manifest"]
        assert m["is_result"] is False
        assert m["model"]["name"] == "mock (no language model)"
        assert m["model"]["quantisation"] == "not applicable (mock model)"
        assert m["model"]["temperature"] == 0.0
        assert isinstance(m["verifier_version"], int) and len(m["prompt_hash"]) == 64
        assert [q["question_id"] for q in r["per_question"]] == ["q1", "q2"]
        assert r["totals"]["questions_failed"] == []
    s = result["summary"]
    # The mock measures no tokens: None, not 0.
    assert s["prompt_tokens"]["values"] == [None, None, None] and s["prompt_tokens"]["mean"] is None
    assert s["api_charges_usd"]["values"] == [0.0, 0.0, 0.0]
    assert s["computing_cost"] == NOT_MEASURED
    assert all(v is not None and v >= 0 for v in s["latency_s"]["values"])


# ------------------------------------------------------------------ stale results


def bump_version(folder: Path, version: str) -> None:
    manifest = load_manifest(folder)
    save_manifest(folder, manifest.model_copy(update={"version": version}))


def test_compare_identity_by_hand():
    then = {
        "name": "tiny",
        "version": "0.1.0",
        "corpus_sha256": "c1",
        "questions_sha256": "q1",
        "manifest_sha256": "m1",
    }
    assert compare_identity(then, dict(then)) == {"stale": False, "reasons": [], "notes": []}
    moved = compare_identity(then, {**then, "version": "0.2.0", "manifest_sha256": "m2"})
    assert moved["stale"] and moved["reasons"] == ["dataset version was 0.1.0, it is now 0.2.0"]
    corpus = compare_identity(then, {**then, "corpus_sha256": "c2"})
    assert corpus["stale"] and "corpus checksum" in corpus["reasons"][0]
    questions = compare_identity(then, {**then, "questions_sha256": None})
    assert questions["stale"] and "frozen questions" in questions["reasons"][0]
    # Only the manifest changed (say a pool was added): a note, not stale.
    other = compare_identity(then, {**then, "manifest_sha256": "m2"})
    assert not other["stale"] and len(other["notes"]) == 1


def test_identity_reads_both_kinds_of_result(api_run, frozen):
    reproducible = run(frozen, DummyAdapter())
    assert identity_of(reproducible["dataset"]) == identity_of(api_run["dataset"])
    assert identity_of(api_run["dataset"]) == dataset_identity(frozen)


def test_a_recorded_result_goes_stale_when_the_dataset_moves_on(api_run, frozen):
    assert stale_reasons(api_run, frozen) == []
    bump_version(frozen, "0.2.0")
    assert stale_reasons(api_run, frozen) == ["dataset version was 0.1.0, it is now 0.2.0"]


def test_cli_recorded_run_then_validate_flags_it_stale(frozen, tmp_path, capsys):
    out = tmp_path / "out" / "tiny.recorded.json"
    code = cli.main(
        [
            "run",
            "--tier",
            "recorded",
            "--repeats",
            "3",
            "--quantisation",
            "Q4_K_M",
            "--dataset",
            str(frozen),
            "--adapter",
            "test_evalbench_recorded:ScriptedLocal",
            "--out",
            str(out),
        ]
    )
    printed = capsys.readouterr().out
    assert code == 0 and "computing cost: not measured" in printed
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert len(saved["repeats"]) == 3 and saved["summary"]["latency_s"]["mean"] == 4.0

    base = ["validate", "--dataset", str(frozen), "--recorded-dir", str(out.parent)]
    assert cli.main(base) == 0
    current = capsys.readouterr().out
    assert "STALE" not in current and "recorded results checked: 1, stale: 0" in current

    bump_version(frozen, "0.2.0")
    # A stale result is a warning about that result file; the dataset itself is still valid.
    assert cli.main(base) == 0
    moved = capsys.readouterr().out
    assert "STALE" in moved and "it is now 0.2.0" in moved
    assert "recorded results checked: 1, stale: 1" in moved


def test_cli_refuses_a_recorded_run_the_adapter_cannot_describe(frozen, tmp_path, capsys):
    code = cli.main(
        [
            "run",
            "--tier",
            "recorded",
            "--dataset",
            str(frozen),
            "--adapter",
            "evalbench_dummy:DummyAdapter",
            "--out",
            str(tmp_path / "never.json"),
        ]
    )
    assert code == 1 and "REFUSED" in capsys.readouterr().out
    assert not (tmp_path / "never.json").exists()


# ------------------------------------------------------------------ added for the first real run
# (step 05 of the build queue: what a long detached run with a real model needed)


def test_latency_per_stage_by_hand(api_run):
    """Each question reports plan 0.25 s and extract = its latency minus 0.25 s.

    Repeat 1 runs calls 1 and 2 (latency 1.0 and 2.0): plan 0.5, extract 0.75 + 1.75 = 2.5.
    Repeat 2 runs calls 3 and 4 (1.5 and 2.5): plan 0.5, extract 3.5. Repeat 3: plan 0.5, 4.5.
    """
    first = api_run["repeats"][0]
    assert first["per_question"][0]["stage_latency_s"] == {"plan": 0.25, "extract": 0.75}
    assert first["totals"]["stage_latency_s"] == {"plan": 0.5, "extract": 2.5}
    stages = api_run["summary"]["stage_latency_s"]
    assert stages["plan"]["values"] == [0.5, 0.5, 0.5]
    assert stages["extract"]["values"] == [2.5, 3.5, 4.5]
    assert stages["extract"]["mean"] == 3.5


def test_a_failed_question_leaves_the_stage_latency_of_that_repeat_empty(frozen):
    result = run_recorded(
        frozen, Scripted(fail_on={4}), repeats=3, quantisation="Q4_K_M", prices=PRICES
    )
    assert result["repeats"][1]["totals"]["stage_latency_s"] is None
    assert result["summary"]["stage_latency_s"]["plan"]["values"] == [0.5, None, 0.5]
    assert result["summary"]["stage_latency_s"]["plan"]["mean"] is None


def test_one_question_can_be_run_alone_and_the_result_says_it_is_a_subset(frozen):
    adapter = Scripted()
    result = run_recorded(
        frozen, adapter, repeats=1, quantisation="Q4_K_M", prices=PRICES, questions=["q1"]
    )
    assert adapter.calls == 1
    assert [q["question_id"] for q in result["repeats"][0]["per_question"]] == ["q1"]
    assert result["scope"]["questions_run"] == ["q1"]
    assert result["scope"]["questions_in_dataset"] == 2
    assert result["scope"]["all_questions"] is False
    full = run_recorded(frozen, Scripted(), repeats=1, quantisation="Q4_K_M", prices=PRICES)
    assert full["scope"]["all_questions"] is True


def test_a_question_that_is_not_frozen_cannot_be_asked_for(frozen):
    with pytest.raises(RunError, match="q9"):
        run_recorded(frozen, Scripted(), repeats=1, quantisation="Q4_K_M", questions=["q9"])


class Crashing(Scripted):
    """Raises an error the adapter contract does not name, on the calls listed."""

    def run_question(self, question):
        if self.calls + 1 in self.fail_on:
            self.calls += 1
            raise ValueError("'maybe' is not a valid SupportLabel")
        return super().run_question(question)


def test_an_unexpected_error_fails_one_question_and_the_run_goes_on(frozen, capsys):
    result = run_recorded(
        frozen, Crashing(fail_on={1}), repeats=2, quantisation="Q4_K_M", prices=PRICES
    )
    first = result["repeats"][0]
    assert first["totals"]["questions_failed"] == ["q1"]
    assert first["per_question"][0]["error"].startswith("unexpected ValueError: 'maybe'")
    # The other question of that repeat and the whole second repeat still ran.
    assert first["per_question"][1]["status"] == "completed"
    assert result["repeats"][1]["totals"]["questions_failed"] == []
    # The traceback goes to the log, so the cause can be found afterwards.
    assert "Traceback" in capsys.readouterr().err


def test_progress_is_handed_out_after_every_question_and_every_repeat(frozen):
    seen_questions, seen_repeats = [], []
    result = run_recorded(
        frozen,
        Scripted(),
        repeats=3,
        quantisation="Q4_K_M",
        prices=PRICES,
        on_question=lambda repeat, entry: seen_questions.append((repeat, entry["question_id"])),
        on_repeat=lambda partial: seen_repeats.append(partial),
    )
    assert seen_questions == [(1, "q1"), (1, "q2"), (2, "q1"), (2, "q2"), (3, "q1"), (3, "q2")]
    # After each repeat the caller holds a complete result file of the repeats done so far.
    assert [len(p["repeats"]) for p in seen_repeats] == [1, 2, 3]
    assert [p["complete"] for p in seen_repeats] == [False, False, True]
    assert seen_repeats[0]["summary"]["latency_s"]["values"] == [3.0]
    assert seen_repeats[-1] == result


def test_the_cli_writes_the_file_after_each_repeat(frozen, tmp_path, capsys, monkeypatch):
    """If the process dies during repeat 3, repeats 1 and 2 are already on the disk."""
    out = tmp_path / "run.recorded.json"
    on_disk = []
    real = cli.write_result

    def spy(result, path):
        written = real(result, path)
        on_disk.append(len(json.loads(Path(written).read_text())["repeats"]))
        return written

    monkeypatch.setattr(cli, "write_result", spy)
    code = cli.main(
        [
            "run", "--dataset", str(frozen), "--tier", "recorded", "--repeats", "3",
            "--adapter", "test_evalbench_recorded:ScriptedLocal",
            "--quantisation", "Q4_K_M", "--out", str(out),
        ]
    )  # fmt: skip
    assert code == 0
    assert on_disk == [1, 2, 3]
    printed = capsys.readouterr().out
    assert "repeat 2 of 3  q1" in printed and "$0 in API charges" in printed


def test_the_cli_runs_one_question(frozen, tmp_path, capsys):
    out = tmp_path / "one.recorded.json"
    code = cli.main(
        [
            "run", "--dataset", str(frozen), "--tier", "recorded", "--repeats", "1", "--questions", "q2",
            "--adapter", "test_evalbench_recorded:ScriptedLocal",
            "--quantisation", "Q4_K_M", "--out", str(out),
        ]
    )  # fmt: skip
    assert code == 0
    assert json.loads(out.read_text())["scope"]["questions_run"] == ["q2"]
    assert "SUBSET" in capsys.readouterr().out


def test_unreviewed_questions_are_counted_from_their_notes(tmp_path):
    folder = build_tiny_dataset(
        tmp_path / "ds",
        notes="Written by an AI. Frozen without item-by-item expert review.",
    )
    assert freeze_questions(folder, confirm=True)[0] == 0
    result = run_recorded(folder, ScriptedLocal(), repeats=1, quantisation="Q4_K_M")
    assert result["scope"]["questions_unreviewed"] == 2
    assert "AI-written, unreviewed questions" in result["scope"]["questions_note"]


def test_reviewed_questions_carry_no_such_note(api_run):
    assert api_run["scope"]["questions_unreviewed"] == 0
    assert api_run["scope"]["questions_note"] is None


def page_of(result) -> str:
    from evalbench.report import render

    return render(None, [("run.recorded.json", result)])


def test_the_report_shows_stage_latency_and_the_api_charge_wording(frozen):
    page = page_of(run_recorded(frozen, ScriptedLocal(), repeats=3, quantisation="Q4_K_M"))
    assert "Latency, stage plan (seconds)" in page
    assert "Latency, stage extract (seconds)" in page
    assert "$0 in API charges" in page
    assert "$0 in total cost" not in page


def test_the_report_says_when_the_questions_are_unreviewed(tmp_path):
    folder = build_tiny_dataset(
        tmp_path / "ds",
        notes="Written by an AI. Frozen without item-by-item expert review.",
    )
    assert freeze_questions(folder, confirm=True)[0] == 0
    page = page_of(run_recorded(folder, ScriptedLocal(), repeats=1, quantisation="Q4_K_M"))
    assert "AI-written, unreviewed questions" in page


def test_the_report_marks_a_subset_and_an_unfinished_run(frozen):
    partials = []
    run_recorded(
        frozen,
        ScriptedLocal(),
        repeats=2,
        quantisation="Q4_K_M",
        on_repeat=partials.append,
    )
    assert "UNFINISHED: 1 of 2 repeats" in page_of(partials[0])
    assert "UNFINISHED" not in page_of(partials[1])
    one = run_recorded(frozen, ScriptedLocal(), repeats=1, quantisation="Q4_K_M", questions=["q1"])
    assert "SUBSET: 1 of 2 questions" in page_of(one)


def test_an_older_result_file_without_the_new_blocks_still_renders(frozen):
    """Result files written before this step have no scope and no stage latency."""
    old = run_recorded(frozen, ScriptedLocal(), repeats=1, quantisation="Q4_K_M")
    for key in ("scope", "complete"):
        del old[key]
    del old["summary"]["stage_latency_s"]
    assert "RECORDED runs" in page_of(old)


class WithSettings(ScriptedLocal):
    def run_settings(self):
        return {"max_documents": 10, "passages_per_document": 15}


def test_the_manifest_carries_the_settings_the_run_was_made_with(frozen):
    """Two runs with a different number of documents read are different experiments."""
    result = run_recorded(frozen, WithSettings(), repeats=1, quantisation="Q4_K_M")
    manifest = result["repeats"][0]["manifest"]
    assert manifest["settings"] == {"max_documents": 10, "passages_per_document": 15}
    plain = run_recorded(frozen, ScriptedLocal(), repeats=1, quantisation="Q4_K_M")
    assert plain["repeats"][0]["manifest"]["settings"] == {}
