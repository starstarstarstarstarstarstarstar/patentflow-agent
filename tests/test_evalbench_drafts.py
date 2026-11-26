"""The drafts the owner has to edit: the labelling guide and the 12 draft questions.

Nothing here is a label, and nothing here checks whether a draft is GOOD: only the owner can.
The tests check what a machine can: every quote really is in the passage it names, the drafts
are marked as drafts, and the freeze command cannot freeze a question nobody has signed off.

Hand-worked expectations for the checker use a two-document corpus small enough to read:

  doc D1   passage D1:[0001]  "The slurry was heated at 80° C. for 2 hours."
  doc D2   passage D2:[0001]  "Comparative example: the slurry was not heated."
"""

import gzip
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

from evalbench.io import file_entry, load_manifest, read_jsonl, save_manifest, verify_manifest
from evalbench.questions import check_questions, legal_wording, passage_index
from evalbench.schema import (
    CorpusDocument,
    CorpusPassage,
    DatasetManifest,
    Evidence,
    QuestionItem,
    RequiredFact,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "datasets" / "patent-chem-v1"
DRAFTS = DATASET / "drafts" / "questions.jsonl"
GUIDE = DATASET / "GUIDE.md"
SIX = {"B01D", "B01J", "C01B", "C01G", "C02F", "C25B"}

HEATED = "The slurry was heated at 80° C. for 2 hours."
NOT_HEATED = "Comparative example: the slurry was not heated."


def tiny_corpus() -> list[CorpusDocument]:
    return [
        CorpusDocument(doc_id="D1", passages=(CorpusPassage(passage_id="D1:[0001]", text=HEATED),)),
        CorpusDocument(
            doc_id="D2", passages=(CorpusPassage(passage_id="D2:[0001]", text=NOT_HEATED),)
        ),
    ]


def fact(fid="f1", statement="The slurry is heated at 80 °C.", doc="D1", pid="D1:[0001]", **kw):
    quote = kw.pop("quote", "heated at 80° C. for 2 hours")
    return RequiredFact(
        fact_id=fid,
        statement=statement,
        evidence=(Evidence(doc_id=doc, passage_id=pid, quote=quote),),
        **kw,
    )


def question(*facts, item_id="q1", text="At what temperature is the slurry heated?", corpus="tiny"):
    return QuestionItem(item_id=item_id, question=text, corpus_id=corpus, required_facts=facts)


@pytest.fixture(scope="module")
def corpus() -> dict[str, dict]:
    """The frozen corpus read as plain JSON, on purpose NOT through the code under test."""
    docs = {}
    with gzip.open(DATASET / "corpus.jsonl.gz", "rt", encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            docs[d["doc_id"]] = d
    return docs


@pytest.fixture(scope="module")
def drafts() -> list[QuestionItem]:
    return read_jsonl(DRAFTS, QuestionItem)


@pytest.fixture(scope="module")
def tool():
    """The check / show / freeze script, loaded from its file (it is not part of a package)."""
    path = ROOT / "benchmarks" / "evalbench" / "question_drafts.py"
    spec = importlib.util.spec_from_file_location("question_drafts", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["question_drafts"] = module
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------ the checker, by hand


def test_a_correct_question_has_no_problems():
    q = question(fact(key_terms=("heated",), key_values=("80° C", "2 hours")))
    assert check_questions([q], tiny_corpus(), corpus_id="tiny") == []


def test_passage_index_maps_passage_to_document_and_text():
    assert passage_index(tiny_corpus()) == {
        "D1:[0001]": ("D1", HEATED),
        "D2:[0001]": ("D2", NOT_HEATED),
    }


def test_a_quote_with_one_changed_character_is_not_in_the_passage():
    # "90" for "80": every other character is the same.
    q = question(fact(quote="heated at 90° C. for 2 hours"))
    assert check_questions([q], tiny_corpus(), corpus_id="tiny") == [
        "q1/f1: the quote is not in passage D1:[0001]"
    ]


def test_a_quote_typed_with_the_degree_sign_moved_is_refused():
    # The corpus prints "80° C."; a person would type "80 °C". It is not the same text.
    q = question(fact(quote="heated at 80 °C"))
    assert check_questions([q], tiny_corpus(), corpus_id="tiny") == [
        "q1/f1: the quote is not in passage D1:[0001]"
    ]


def test_passage_must_exist_and_belong_to_the_named_document():
    missing = question(fact(pid="D1:[0002]"))
    assert check_questions([missing], tiny_corpus(), corpus_id="tiny") == [
        "q1/f1: passage D1:[0002] is not in the corpus"
    ]
    # The passage and the quote are real, but the evidence says they are in D2.
    wrong_doc = question(fact(doc="D2"))
    assert check_questions([wrong_doc], tiny_corpus(), corpus_id="tiny") == [
        "q1/f1: passage D1:[0001] belongs to D1, not D2"
    ]


def test_key_terms_ignore_case_and_key_values_do_not():
    q = question(fact(key_terms=("HEATED", "stirred"), key_values=("80° C", "80° c")))
    assert check_questions([q], tiny_corpus(), corpus_id="tiny") == [
        "q1/f1: key term 'stirred' is in none of its quotes",
        "q1/f1: key value '80° c' is in none of its quotes",
    ]


def test_question_level_problems():
    no_facts = question(item_id="q1")
    twin = question(fact(), item_id="q1")
    other_corpus = question(fact(), item_id="q2", corpus="elsewhere")
    assert check_questions([no_facts, twin, other_corpus], tiny_corpus(), corpus_id="tiny") == [
        "q1: has no required fact",
        "q1: item_id is used more than once",
        "q2: corpus_id is 'elsewhere', expected 'tiny'",
    ]


def test_patentability_wording_is_refused():
    assert legal_wording("Is heating the slurry obvious or anticipated?") == [
        "obvious",
        "anticipat",
    ]
    assert legal_wording("What temperature is disclosed?") == []
    q = question(
        fact(statement="Heating at 80 °C lacks novelty."),
        text="Is heating the slurry patentable?",
    )
    assert check_questions([q], tiny_corpus(), corpus_id="tiny") == [
        "q1: the question uses patentability wording ('patentab')",
        "q1/f1: the statement uses patentability wording ('novelty')",
    ]


# ------------------------------------------------------------------ the 12 draft questions


def test_there_are_twelve_drafts_with_two_to_five_facts_each(drafts):
    assert [q.item_id for q in drafts] == [f"pcv1-q{n:02d}" for n in range(1, 13)]
    # Counted by hand from `question_drafts.py show`.
    assert [len(q.required_facts) for q in drafts] == [4, 4, 4, 4, 4, 5, 5, 3, 4, 4, 4, 5]
    assert all(2 <= len(q.required_facts) <= 5 for q in drafts)


def test_every_quote_is_in_the_passage_it_names(drafts, corpus):
    """The promise of the drafts, checked with nothing but `in` on the raw corpus text."""
    checked = 0
    for q in drafts:
        for f in q.required_facts:
            for ev in f.evidence:
                passages = {p["passage_id"]: p["text"] for p in corpus[ev.doc_id]["passages"]}
                assert ev.quote in passages[ev.passage_id], f"{q.item_id}/{f.fact_id}"
                checked += 1
    assert checked == 50  # 4+4+4+4+4+5+5+3+4+4+4+5, one piece of evidence per fact


def test_the_shared_checker_agrees(drafts):
    assert check_questions(drafts, read_jsonl(DATASET / "corpus.jsonl.gz", CorpusDocument),
                           corpus_id="patent-chem-v1") == []  # fmt: skip


def test_drafts_are_spread_over_the_six_classes(drafts, corpus):
    """Each question's home class = the main CPC subclass most of its evidence comes from."""
    home = {}
    for q in drafts:
        classes = Counter(
            corpus[ev.doc_id]["meta"]["main_subclass"]
            for f in q.required_facts
            for ev in f.evidence
        )
        home[q.item_id] = classes.most_common(1)[0][0]
    assert list(home.values()) == [
        "B01D", "B01D", "B01J", "B01J", "C01B", "C01B",
        "C01G", "C01G", "C02F", "C02F", "C25B", "C25B",
    ]  # fmt: skip
    assert set(home.values()) == SIX


def test_every_question_draws_on_at_least_two_documents(drafts):
    for q in drafts:
        docs = {ev.doc_id for f in q.required_facts for ev in f.evidence}
        assert len(docs) >= 2, q.item_id


# The sentence that replaced the DRAFT marker in every question on 2026-11-26.
UNREVIEWED = "without item-by-item expert review"


def test_the_questions_were_frozen_unreviewed_and_every_place_says_so(drafts, tool):
    # 2026-11-26: the owner ordered the freeze and did not read the questions one by one.
    # Deleting the DRAFT marker used to mean "the owner has read this one". It no longer can
    # mean that here, so each question's notes must say what really happened instead.
    assert tool.still_marked(drafts) == []
    assert [q.item_id for q in drafts if UNREVIEWED not in q.notes] == []
    assert [q.item_id for q in drafts if "Written by an AI" not in q.notes] == []
    # The frozen file is the drafts file, byte for byte, and only the frozen file is pinned.
    frozen = DATASET / "questions.jsonl"
    assert frozen.read_bytes() == (DATASET / "drafts" / "questions.jsonl").read_bytes()
    pinned = load_manifest(DATASET).files
    assert not [name for name in pinned if name.startswith("drafts/")]
    assert pinned["questions.jsonl"].records == 12
    # The three documents a reader would open must each carry the same plain statement.
    for doc in (
        DATASET / "drafts" / "README.md",
        ROOT / "docs" / "evalbench" / "LABEL-LOG.md",
        ROOT / "docs" / "evalbench" / "SPEC.md",
    ):
        text = " ".join(doc.read_text(encoding="utf-8").split()).lower()
        assert UNREVIEWED in text, doc.name
        assert "2026-11-26" in text, doc.name


# ------------------------------------------------------------------ the guide draft

EXAMPLE = re.compile(r'^- Passage: `([^`]+)`\n- Quote( \(altered on purpose\))?: "(.+)"$', re.M)


def test_guide_is_in_force_with_the_owners_rulings_and_is_pinned():
    # The guide left draft on 2026-11-25, when the owner settled its five open questions.
    # From here on it is fixed: labels are stamped with this version.
    text = GUIDE.read_text(encoding="utf-8")
    assert "Version: 1.0" in text
    assert "In force from 2026-11-25" in text
    assert text.count("**Owner ruling (2026-11-25):**") == 5
    assert "OWNER DECISION" not in text  # no open question may remain in a guide in force
    manifest = load_manifest(DATASET)
    assert manifest.guide_version == "1.0"
    assert "GUIDE.md" in manifest.files
    assert verify_manifest(DATASET) == []


def test_guide_names_every_label_and_every_reason():
    from evalbench.schema import ErrorReason, SupportLabel

    text = GUIDE.read_text(encoding="utf-8")
    for name in [*SupportLabel, *ErrorReason]:
        assert f"`{name.value}`" in text, name.value


def test_guide_examples_quote_the_corpus_exactly(corpus):
    examples = EXAMPLE.findall(GUIDE.read_text(encoding="utf-8"))
    # Seven hard cases, A to G; C and D use the same passage and quote on purpose.
    assert len(examples) == 7
    altered = 0
    for passage_id, is_altered, quote in examples:
        doc_id = passage_id.split(":")[0]
        text = {p["passage_id"]: p["text"] for p in corpus[doc_id]["passages"]}[passage_id]
        if is_altered:
            # The "quote that is not in the passage" case must really not be there.
            assert quote not in text
            altered += 1
        else:
            assert quote in text, passage_id
    assert altered == 1


def test_guide_relevance_boundary_example_is_true_of_the_corpus(corpus):
    """The guide says one document is on topic but silent on what was asked. Check both halves."""
    on_topic = corpus["US20210008501A1"]
    words = " ".join(p["text"] for p in on_topic["passages"]).lower()
    assert "reverse osmosis" in words
    for absent in ("interfacial", "polyamide", "monomer", "phenylenediamine", "acid chloride"):
        assert absent not in words, absent
    answers = " ".join(p["text"] for p in corpus["US20210001279A1"]["passages"]).lower()
    assert "m-phenylenediamine" in answers and "trimesoyl chloride" in answers


# ------------------------------------------------------------------ freezing, on a TEMP dataset


def temp_dataset(folder: Path, notes: str) -> Path:
    """A one-question dataset in a temporary folder. The real dataset is never touched."""
    (folder / "drafts").mkdir(parents=True)
    with gzip.open(folder / "corpus.jsonl.gz", "wt", encoding="utf-8") as fh:
        for doc in tiny_corpus():
            fh.write(json.dumps(doc.model_dump(mode="json")) + "\n")
    q = QuestionItem(
        item_id="q1",
        question="At what temperature is the slurry heated?",
        corpus_id="tiny",
        required_facts=(fact(),),
        notes=notes,
    )
    (folder / "drafts" / "questions.jsonl").write_text(
        json.dumps(q.model_dump(mode="json")) + "\n", encoding="utf-8"
    )
    manifest = DatasetManifest(
        name="tiny",
        version="0.1.0",
        guide_version="0.1-draft",
        files={"corpus.jsonl.gz": file_entry(folder / "corpus.jsonl.gz")},
    )
    save_manifest(folder, manifest)
    return folder


def test_freeze_refuses_a_question_still_marked_draft(tool, tmp_path, capsys):
    folder = temp_dataset(tmp_path / "ds", notes="DRAFT by AI, awaiting the owner's edits.")
    assert tool.main(["--dataset", str(folder), "freeze", "--confirm"]) == 1
    assert "REFUSED: 1 questions still say DRAFT" in capsys.readouterr().out
    assert not (folder / "questions.jsonl").exists()


def test_freeze_needs_confirm_then_writes_and_pins_and_never_overwrites(tool, tmp_path, capsys):
    folder = temp_dataset(tmp_path / "ds", notes="Reviewed.")
    # Without --confirm it is a dry run.
    assert tool.main(["--dataset", str(folder), "freeze"]) == 1
    assert not (folder / "questions.jsonl").exists()

    assert tool.main(["--dataset", str(folder), "freeze", "--confirm"]) == 0
    frozen = folder / "questions.jsonl"
    assert frozen.read_bytes() == (folder / "drafts" / "questions.jsonl").read_bytes()
    manifest = load_manifest(folder)
    assert set(manifest.files) == {"corpus.jsonl.gz", "questions.jsonl"}
    assert manifest.files["questions.jsonl"].records == 1
    assert verify_manifest(folder) == []

    # A second freeze must not replace what was frozen.
    capsys.readouterr()
    assert tool.main(["--dataset", str(folder), "freeze", "--confirm"]) == 1
    assert "already exists" in capsys.readouterr().out


def test_freeze_refuses_a_broken_quote(tool, tmp_path, capsys):
    folder = temp_dataset(tmp_path / "ds", notes="Reviewed.")
    path = folder / "drafts" / "questions.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace("2 hours", "3 hours"), "utf-8")
    assert tool.main(["--dataset", str(folder), "freeze", "--confirm"]) == 1
    out = capsys.readouterr().out
    assert "q1/f1: the quote is not in passage D1:[0001]" in out
    assert not (folder / "questions.jsonl").exists()
