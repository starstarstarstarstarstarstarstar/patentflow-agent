"""The second dataset: `datasets/papers-mini-v0` (scientific papers, support by construction).

These tests read the dataset that is in git. They never write to it and need no PDF: the
question they answer is "is what was committed consistent with itself and with the code that
says it made it?".
"""

import json
import re
from pathlib import Path

from evalbench_dummy import build_tiny_dataset

from evalbench import cli
from evalbench.io import read_jsonl
from evalbench.label_facts import load_facts
from evalbench.planted import CONDITIONS, FAULT_KINDS, plant
from evalbench.runner import load_dataset
from evalbench.schema import CorpusDocument, SupportItem

ROOT = Path(__file__).resolve().parents[1]
PAPERS = ROOT / "datasets" / "papers-mini-v0"
ALLOWED = (
    "http://creativecommons.org/licenses/by/4.0/",
    "http://creativecommons.org/publicdomain/zero/1.0/",
)


def load_corpus(folder: Path) -> list[CorpusDocument]:
    return read_jsonl(folder / "corpus.jsonl.gz", CorpusDocument)


def items() -> dict[str, SupportItem]:
    return {i.item_id: i for i in read_jsonl(PAPERS / "support_items.jsonl", SupportItem)}


def construction() -> list[dict]:
    lines = (PAPERS / "construction.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_the_dataset_passes_its_own_checks() -> None:
    loaded = load_dataset(PAPERS)
    assert loaded.problems == []
    assert (len(loaded.corpus), len(loaded.items)) == (15, 250)
    # Nobody labelled it, and it must stay that way: a label file here would be an invention.
    assert loaded.expert_support == [] and loaded.provisional_support == []


def test_every_paper_has_a_licence_that_allows_copying_and_is_attributed() -> None:
    sources = json.loads((PAPERS / "sources.json").read_text(encoding="utf-8"))["papers"]
    attribution = (PAPERS / "SOURCES.md").read_text(encoding="utf-8")
    assert len(sources) == 15
    for paper in sources:
        assert paper["licence"] in ALLOWED, paper["arxiv_id"]
        assert paper["abs_url"].startswith("https://arxiv.org/abs/")
        assert paper["arxiv_id"] in attribution and paper["authors"] in attribution
    by_id = {p["doc_id"]: p for p in sources}
    for document in load_corpus(PAPERS):
        assert document.meta["licence"] == by_id[document.doc_id]["licence"]
        assert document.meta["source_url"] == by_id[document.doc_id]["abs_url"]


def test_a_clean_item_repeats_its_quote_and_a_fault_item_differs_by_the_recorded_change() -> None:
    all_items = items()
    passages = {p.passage_id: p.text for d in load_corpus(PAPERS) for p in d.passages}
    made = construction()
    assert {c["item_id"] for c in made} == set(all_items)
    for entry in made:
        item = all_items[entry["item_id"]]
        pair = all_items[entry["pair_item"]]
        # The quote is in the passage character for character, and the passage is the corpus's.
        assert item.quote in (item.passage_text or "")
        assert passages[item.passage_id] == item.passage_text
        assert (pair.quote, pair.passage_id) == (item.quote, item.passage_id)
        if entry["role"] == "clean":
            assert item.statement == item.quote and entry["fault_kind"] is None
            continue
        assert entry["fault_kind"] in FAULT_KINDS and item.statement != item.quote
        kind = entry["fault_kind"]
        if kind == "entity":
            # The list of names of the whole paper is not stored, so the swap is checked by
            # its record: the new name is in the statement, the old one is gone.
            # "As a word of its own": DS was swapped, DSo (another name) was rightly left alone.
            alone = rf"(?<![\w\-]){re.escape(entry['changed_from'])}(?![\w\-])"
            assert entry["changed_to"] in item.statement
            assert re.search(alone, item.quote) and not re.search(alone, item.statement)
            continue
        pick = CONDITIONS.index(entry["changed_to"]) if kind == "added_condition" else 0
        again = plant(kind, item.quote, pick=pick)
        # The code in git, run on the quote in git, gives the statement in git.
        assert again is not None and again.statement == item.statement, entry["item_id"]
        assert (again.changed_from, again.changed_to) == (
            entry["changed_from"],
            entry["changed_to"],
        )


def test_the_facts_file_is_the_same_split_as_the_construction_file() -> None:
    facts = load_facts(PAPERS / "construction_facts.json")
    made = construction()
    assert set(facts.clean_items) == {c["item_id"] for c in made if c["role"] == "clean"}
    assert dict(facts.planted_fault_kinds) == {
        c["item_id"]: c["fault_kind"] for c in made if c["role"] == "fault"
    }
    assert len(facts.clean_items) == len(facts.planted_fault_items) == 125
    assert facts.ai_led_items == () and facts.attention_read_only_items == ()


def test_an_item_id_gives_nothing_away() -> None:
    # An id is shown to the system under test. "pm0-0001" says nothing; "…-clean" would.
    for item_id in items():
        assert item_id.startswith("pm0-") and item_id[4:].isdigit()


def test_validate_does_not_call_another_datasets_recorded_run_stale(tmp_path, capsys) -> None:
    # Found in build step 16: with two datasets in the repository, `evalbench validate` on one
    # printed "STALE" for every recorded run of the other. A run about another dataset is not
    # out of date, it is about something else.
    folder = build_tiny_dataset(tmp_path / "ds")
    recorded = tmp_path / "recorded"
    recorded.mkdir()
    (recorded / "other.recorded.json").write_text(
        json.dumps({"tier": "recorded", "dataset": {"name": "some-other-dataset"}}),
        encoding="utf-8",
    )
    assert cli.main(["validate", "--dataset", str(folder), "--recorded-dir", str(recorded)]) == 0
    printed = capsys.readouterr().out
    assert "STALE" not in printed
    assert "recorded results checked: 0, stale: 0, about another dataset: 1" in printed
