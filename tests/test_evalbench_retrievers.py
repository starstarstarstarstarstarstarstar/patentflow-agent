"""The two pooling retrievers beside plain keyword search, and how a pool says it is partial.

Every expected ranking here is worked out by hand on the 4-document corpus of
`tests/evalbench_dummy.py`. No model file is needed: the embedding model is replaced by
`WordCounts`, a fake whose vectors can be computed on paper.

The fake encoder
    A text becomes four numbers: how often it says zeolite, membrane, catalyst, electrode.
    (The code then scales each vector to length 1; s = 1/sqrt(2) = 0.70711.)

    passage  text                                                      vector        embedded?
    D1:p1    A zeolite membrane is calcined at 500° C. for 2 hours.    (s, s, 0, 0)  yes
    D1:p2    The zeolite membrane separates water from ethanol.        (s, s, 0, 0)  yes
    D2:p1    A polymer membrane is dried at 90° C. for 5 minutes.      (0, 1, 0, 0)  yes
    D3:p1    A zeolite catalyst is calcined at 600° C.                 (s, 0, s, 0)  yes (41 chars)
    D4:p1    A copper electrode is plated at 25° C.                    -             NO: 38 chars,
                                                         under the 40-character minimum

    q1 "Which zeolite membrane calcination conditions are given?"  -> (s, s, 0, 0)
        D1 = s*s + s*s = 1.0     D2 = s*1 = 0.70711     D3 = s*s = 0.5
        ranking: D1 D2 D3        (D4 has no vector, so it cannot be ranked at all)
    q2 "Which electrode or catalyst temperature is disclosed?"     -> (0, 0, s, s)
        D3 = s*s = 0.5           D1 = 0      D2 = 0
        ranking: D3 D1 D2        (equal scores are ordered by document id)
"""

import json

import numpy as np
import pytest
from evalbench_dummy import DummyAdapter, build_tiny_dataset, tiny_corpus, tiny_questions

import evalbench.adapters.patentflow as pf
from evalbench import cli, dense
from evalbench.adapters.base import RetrieverSkipped
from evalbench.adapters.patentflow import (
    KEYWORD_QUESTION,
    PLANNED_TERMS,
    VECTOR_SEARCH,
    PatentFlowAdapter,
)
from evalbench.io import load_manifest, read_jsonl
from evalbench.labelling import load_relevance_deck, question_hash
from evalbench.pools import (
    PoolError,
    build_pools,
    coverage_text,
    freeze_questions,
    is_partial,
    load_pool,
    merge_rankings,
    overlap,
)
from evalbench.report import render
from evalbench.runner import run, validate
from evalbench.schema import CorpusDocument, CorpusPassage, PoolEntry
from patentflow.config import Settings

WORDS = ("zeolite", "membrane", "catalyst", "electrode")
MOCK = Settings(llm_backend="mock", _env_file=None)


class WordCounts:
    """The fake embedding model: see the table at the top of this file."""

    facts = {"model": "test word counts"}

    def __init__(self):
        self.passage_calls = 0

    def encode(self, texts, *, query):
        self.passage_calls += 0 if query else 1
        return np.array([[t.lower().count(w) for w in WORDS] for t in texts], dtype=np.float32)


def adapter_with_fakes(tmp_path, **more):
    a = PatentFlowAdapter(MOCK, encoder=WordCounts(), dense_cache=tmp_path / "cache", **more)
    a.prepare(tiny_corpus())
    return a


@pytest.fixture
def frozen(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    return folder


# ------------------------------------------------------------------ dense.py on its own


def test_a_document_scores_as_its_best_passage_and_ties_go_by_id():
    # Four passages in two dimensions. Document "B" owns the first two, "C" the third, "A" the
    # fourth; "Z" owns none.
    matrix = np.array([[1, 0], [0, 1], [0.6, 0.8], [1, 0]], dtype=np.float32)
    doc_of, ids = [0, 0, 1, 2], ["B", "C", "A", "Z"]
    # Question (1, 0): B's best passage scores 1.0, C scores 0.6, A scores 1.0.
    assert dense.rank_documents(matrix, doc_of, ids, np.array([1, 0]), 10) == [
        ("A", 1.0),
        ("B", 1.0),
        ("C", pytest.approx(0.6, abs=1e-5)),
    ]
    # Question (0, 2) is scaled to (0, 1): B = 1.0 (its second passage), C = 0.8, A = 0.
    ranked = dense.rank_documents(matrix, doc_of, ids, np.array([0, 2]), 2)
    assert ranked == [("B", 1.0), ("C", pytest.approx(0.8, abs=1e-5))]
    # "Z" has no passage vector: it is absent, not ranked last with a zero.
    assert "Z" not in [
        d for d, _ in dense.rank_documents(matrix, doc_of, ids, np.array([1, 1]), 10)
    ]
    with pytest.raises(dense.DenseError, match="4 passage vectors for 3 passages"):
        dense.rank_documents(matrix, [0, 0, 1], ids, np.array([1, 0]), 10)


def test_vectors_come_back_in_text_order_although_short_texts_are_encoded_first():
    seen = []

    def by_length(batch):
        seen.append(list(batch))
        return np.array([[len(t), 1.0] for t in batch], dtype=np.float32)

    out = dense.encode_all(["cccc", "a", "bb"], by_length, batch=2)
    assert seen == [["a", "bb"], ["cccc"]]  # shortest first, two per call
    # Row 0 belongs to "cccc": (4, 1) scaled to length 1 = (4, 1) / sqrt(17).
    assert out[0] == pytest.approx([4 / 17**0.5, 1 / 17**0.5])
    assert out[1] == pytest.approx([1 / 2**0.5, 1 / 2**0.5])
    # A text the model maps to all zeros keeps a zero vector instead of dividing by zero.
    assert dense.unit_rows(np.zeros((1, 3))).tolist() == [[0.0, 0.0, 0.0]]


def test_short_passages_get_no_vector():
    doc_of, texts = dense.passage_rows(tiny_corpus())
    # D1 has two passages, D2 and D3 one each; D4's only passage is 38 characters long.
    assert doc_of == [0, 0, 1, 2]
    assert len(texts) == 4 and all("copper" not in t for t in texts)


def test_the_cache_is_reused_only_for_the_same_corpus_and_model(tmp_path):
    corpus = tiny_corpus()
    _, texts = dense.passage_rows(corpus)
    enc = WordCounts()

    def encode(batch):
        return enc.encode(batch, query=False)

    facts = {"corpus_sha256": dense.corpus_checksum(corpus), "model": "m1"}
    first, built = dense.load_or_build(tmp_path, facts, texts, encode)
    assert built and enc.passage_calls == 1 and first.shape == (4, 4)
    again, built = dense.load_or_build(tmp_path, facts, texts, encode)
    assert not built and enc.passage_calls == 1  # the model was not asked again
    assert np.array_equal(first, again)  # a fresh build and a cached load are the same numbers

    # One changed character in one passage changes the checksum, so the old vectors are not used.
    doc = corpus[1]
    edited = CorpusPassage(
        passage_id="D2:p1", section="description", text=doc.passages[0].text + "!"
    )
    changed = [
        corpus[0],
        CorpusDocument(doc_id="D2", title=doc.title, passages=(edited,)),
        *corpus[2:],
    ]
    assert dense.corpus_checksum(changed) != dense.corpus_checksum(corpus)
    facts2 = {**facts, "corpus_sha256": dense.corpus_checksum(changed)}
    assert dense.cache_folder(tmp_path, facts2) != dense.cache_folder(tmp_path, facts)
    _, built = dense.load_or_build(tmp_path, facts2, dense.passage_rows(changed)[1], encode)
    assert built and enc.passage_calls == 2
    # Another model: rebuilt too.
    _, built = dense.load_or_build(tmp_path, {**facts, "model": "m2"}, texts, encode)
    assert built and enc.passage_calls == 3

    # A cache folder whose record was tampered with is not trusted.
    folder = dense.cache_folder(tmp_path, {"schema": dense.CACHE_SCHEMA, **facts, "passages": 4})
    assert (folder / dense.META_FILE).is_file()
    (folder / dense.META_FILE).write_text("{}", encoding="utf-8")
    _, built = dense.load_or_build(tmp_path, facts, texts, encode)
    assert built and enc.passage_calls == 4


# ------------------------------------------------------------------ vector_search


def test_vector_search_by_hand(tmp_path):
    a = adapter_with_fakes(tmp_path)
    q1, q2 = tiny_questions()
    assert VECTOR_SEARCH in a.retrievers() and a.retrievers_not_built() == {}
    assert a.retrieve(q1, VECTOR_SEARCH, 10).doc_ids == ("D1", "D2", "D3")
    assert a.retrieve(q2, VECTOR_SEARCH, 10).doc_ids == ("D3", "D1", "D2")
    assert a.retrieve(q2, VECTOR_SEARCH, 2).doc_ids == ("D3", "D1")
    assert a.vectors_built is True
    # A second adapter over the same corpus reads the cache and ranks the same.
    b = adapter_with_fakes(tmp_path)
    assert b.retrieve(q1, VECTOR_SEARCH, 10).doc_ids == ("D1", "D2", "D3")
    assert b.vectors_built is False and b._encoder.passage_calls == 0
    config = a.retriever_config(VECTOR_SEARCH)
    assert (config["model"], config["local_only"]) == ("test word counts", True)


@pytest.mark.parametrize("what", ["package", "model"])
def test_vector_search_without_its_pieces_is_skipped_and_says_why(
    what, frozen, tmp_path, monkeypatch
):
    if what == "package":
        monkeypatch.setattr(pf, "EMBEDDING_PACKAGES", ("a_package_nobody_installed",))
        reason = "optional package(s) not installed: a_package_nobody_installed"
    else:

        def no_model():
            raise RuntimeError("BAAI/bge-small-en-v1.5 is not in the Hugging Face cache")

        # The adapter looks for the optional packages FIRST and stops there if one is missing.
        # On a machine without them (a clean clone, CI) this case would then report the
        # packages and never reach the model check it is here to test. So pretend the packages
        # are present, by naming one that every Python has.
        monkeypatch.setattr(pf, "EMBEDDING_PACKAGES", ("json",))
        monkeypatch.setattr(pf.vectors, "model_dir", no_model)
        reason = "is not in the Hugging Face cache"
    a = PatentFlowAdapter(MOCK, dense_cache=tmp_path / "cache", allow_mock_plans=True)
    assert a.retrievers() == (KEYWORD_QUESTION, PLANNED_TERMS)
    assert reason in a.retrievers_not_built()[VECTOR_SEARCH]
    a.prepare(tiny_corpus())
    # Asked for directly, it refuses. It does not hand back keyword results under its name.
    with pytest.raises(RetrieverSkipped, match="skipped: "):
        a.retrieve(tiny_questions()[0], VECTOR_SEARCH, 10)
    with pytest.raises(PoolError, match="vector_search"):
        build_pools(frozen, a, retrievers=[VECTOR_SEARCH], k=3)

    built = build_pools(frozen, a, k=3)
    assert built.coverage == {
        "q1": "partial pool (2 of 3 retrievers)",
        "q2": "partial pool (2 of 3 retrievers)",
    }
    tag = json.loads((frozen / "pools" / "index.json").read_text("utf-8"))["pools"]["q2"]
    assert set(tag["retrievers"]) == {KEYWORD_QUESTION, PLANNED_TERMS}
    assert reason in tag["skipped"][VECTOR_SEARCH]
    # No pool entry carries a nomination from the retriever that did not run.
    assert all(
        n.retriever != VECTOR_SEARCH
        for qid in ("q1", "q2")
        for e in load_pool(frozen, qid)
        for n in e.nominations
    )
    assert not (tmp_path / "cache").exists()  # nothing was embedded


# ------------------------------------------------------------------ keyword_planned_terms


def write_plan(folder, question, terms, **changes):
    plan = {
        "schema": pf.PLAN_SCHEMA,
        "question_id": question.item_id,
        "question_sha256": question_hash(question.question),
        "model": "a model named in the test",
        "is_result": True,
        "search_terms": terms,
        **changes,
    }
    path = folder / "pools" / "plans" / f"{question.item_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan), encoding="utf-8")


def test_planned_terms_come_from_the_recorded_plan_not_from_the_question(tmp_path):
    a = adapter_with_fakes(tmp_path)
    q1 = tiny_questions()[0]
    a.use_dataset(tmp_path, may_write=False)
    # q1 is about zeolite membranes. The recorded plan says "copper": only D4 holds that word.
    # So an answer of D4 can only have come from the plan.
    write_plan(tmp_path, q1, ["copper"])
    assert a.retrieve(q1, PLANNED_TERMS, 10).doc_ids == ("D4",)
    assert a.retrieve(q1, KEYWORD_QUESTION, 10).doc_ids[0] == "D1"
    assert a.files_written() == ()


def test_without_a_usable_plan_or_a_model_the_retriever_is_skipped_with_the_reason(tmp_path):
    a = adapter_with_fakes(tmp_path)
    q1 = tiny_questions()[0]
    with pytest.raises(RetrieverSkipped, match="not told the dataset folder"):
        a.retrieve(q1, PLANNED_TERMS, 10)

    # A scoring run (may_write=False) never writes a plan, model or no model.
    a.use_dataset(tmp_path, may_write=False)
    with pytest.raises(RetrieverSkipped, match="no plan is recorded.*only written by build-pools"):
        a.retrieve(q1, PLANNED_TERMS, 10)
    # While building pools, the mock model is still not a model.
    a.use_dataset(tmp_path, may_write=True)
    with pytest.raises(
        RetrieverSkipped, match="no plan is recorded.*no language model is configured"
    ):
        a.retrieve(q1, PLANNED_TERMS, 10)
    assert not (tmp_path / "pools").exists() and a.files_written() == ()

    # A plan recorded for another wording of the question is not used.
    write_plan(tmp_path, q1, ["copper"], question_sha256=question_hash("An older wording?"))
    with pytest.raises(RetrieverSkipped, match="another wording"):
        a.retrieve(q1, PLANNED_TERMS, 10)
    # Nor is a plan the mock wrote, nor an empty one.
    write_plan(tmp_path, q1, ["copper"], is_result=False)
    with pytest.raises(RetrieverSkipped, match="written by the mock model"):
        a.retrieve(q1, PLANNED_TERMS, 10)
    write_plan(tmp_path, q1, [])
    with pytest.raises(RetrieverSkipped, match="holds no search term"):
        a.retrieve(q1, PLANNED_TERMS, 10)


def test_a_plan_is_recorded_once_and_then_read_back(tmp_path):
    a = adapter_with_fakes(tmp_path, allow_mock_plans=True)
    q1 = tiny_questions()[0]
    a.use_dataset(tmp_path, may_write=True)
    first = a.retrieve(q1, PLANNED_TERMS, 10)
    assert a.files_written() == ("pools/plans/q1.json",)
    plan = json.loads((tmp_path / "pools" / "plans" / "q1.json").read_text("utf-8"))
    # The mock "plans" by keeping the question's words minus its own stop list (which, are):
    assert plan["search_terms"] == ["zeolite", "membrane", "calcination", "conditions", "given"]
    assert plan["question_sha256"] == question_hash(q1.question)
    assert (plan["model"], plan["is_result"]) == ("mock (no language model)", False)
    # The same five words as the question's own, so the same three documents, D1 first.
    assert set(first.doc_ids) == {"D1", "D2", "D3"} and first.doc_ids[0] == "D1"

    # Read back: nothing is written a second time.
    assert a.retrieve(q1, PLANNED_TERMS, 10) == first
    assert a.files_written() == ("pools/plans/q1.json",)
    # An adapter outside the tests refuses this mock plan.
    strict = adapter_with_fakes(tmp_path)
    strict.use_dataset(tmp_path, may_write=False)
    with pytest.raises(RetrieverSkipped, match="mock model"):
        strict.retrieve(q1, PLANNED_TERMS, 10)


# ------------------------------------------------------------------ pools from three retrievers


def test_a_full_pool_from_three_retrievers_by_hand(frozen, tmp_path):
    built = build_pools(frozen, adapter_with_fakes(tmp_path, allow_mock_plans=True), k=3)
    assert built.coverage == {
        "q1": "full pool (3 of 3 retrievers)",
        "q2": "full pool (3 of 3 retrievers)",
    }
    assert built.skipped == {"q1": {}, "q2": {}}
    # q1: all three retrievers name D1 D2 D3 (see the tables above) -> 3 documents, none alone.
    # q2: both keyword retrievers find D3 (catalyst) and D4 (electrode); vector search ranks
    #     D3 D1 D2 -> 4 documents, and D1, D2 are in the pool only because of vector search.
    assert built.built == {"q1": 3, "q2": 4}
    q2 = load_pool(frozen, "q2")
    assert {e.doc_id for e in q2} == {"D1", "D2", "D3", "D4"}
    assert overlap(q2) == {
        KEYWORD_QUESTION: {"nominated": 2, "alone": 0},
        PLANNED_TERMS: {"nominated": 2, "alone": 0},
        VECTOR_SEARCH: {"nominated": 3, "alone": 2},
    }
    assert all(row["alone"] == 0 for row in overlap(load_pool(frozen, "q1")).values())

    tag = json.loads((frozen / "pools" / "index.json").read_text("utf-8"))["pools"]["q2"]
    assert tag["planned"] == [KEYWORD_QUESTION, PLANNED_TERMS, VECTOR_SEARCH]
    assert tag["contributed"] == {KEYWORD_QUESTION: 2, PLANNED_TERMS: 2, VECTOR_SEARCH: 3}
    assert tag["skipped"] == {} and not is_partial(tag)

    # The recorded plans are pinned like the pools, and the dataset still validates.
    pinned = set(load_manifest(frozen).files)
    assert {"pools/plans/q1.json", "pools/plans/q2.json", "pools/q2.jsonl"} <= pinned
    report = validate(frozen)
    assert report.problems == () and report.partial_pools == 0
    assert not any("partial pool" in note for note in report.notes)
    # The labelling page reads the same format as before.
    deck = load_relevance_deck(frozen)
    assert deck.problems == () and len(deck.order) == 7


def test_a_partial_pool_is_called_partial_everywhere(frozen, capsys):
    # The dummy plans three retrievers and can run two ("crystal_ball" is not built).
    built = build_pools(frozen, DummyAdapter(), k=2)
    assert built.planned == ["word_overlap", "reverse_id", "crystal_ball"]
    assert built.coverage["q1"] == "partial pool (2 of 3 retrievers)"
    tag = json.loads((frozen / "pools" / "index.json").read_text("utf-8"))["pools"]["q1"]
    assert tag["skipped"] == {"crystal_ball": "not built: this is a test double"}
    assert tag["contributed"] == {"word_overlap": 2, "reverse_id": 2}

    report = validate(frozen)
    assert report.problems == () and report.partial_pools == 2
    assert (
        "pools: q1: partial pool (2 of 3 retrievers). "
        "Missing: crystal_ball: not built: this is a test double"
    ) in report.notes
    assert cli.main(["validate", "--dataset", str(frozen)]) == 0  # a warning, not an error
    assert "PARTIAL  2 of 2 current pools are partial pools" in capsys.readouterr().out

    result = run(frozen, DummyAdapter())
    pools = result["retrieval"]["pools"]
    page = render(result, [])
    assert "PARTIAL POOLS" in page and "q1</code>: partial pool (2 of 3 retrievers)" in page
    assert (pools["current"], pools["partial"]) == (2, 2)
    assert pools["warning"].startswith("A partial pool")
    assert pools["per_question"]["q2"]["status"] == "partial pool (2 of 3 retrievers)"
    assert pools["per_question"]["q2"]["skipped"] == {
        "crystal_ball": "not built: this is a test double"
    }


def test_leaving_a_retriever_out_on_purpose_also_makes_the_pool_partial(frozen):
    built = build_pools(frozen, DummyAdapter(), retrievers=["word_overlap"], k=2)
    assert built.coverage["q1"] == "partial pool (1 of 3 retrievers)"
    assert built.skipped["q1"] == {
        "reverse_id": "not asked for (--retriever named others)",
        "crystal_ball": "not built: this is a test double",
    }


class MoodyAdapter(DummyAdapter):
    """Two planned retrievers, both runnable; `reverse_id` cannot answer q2."""

    def retrievers_not_built(self):
        return {}

    def retrieve(self, question, retriever, k):
        if retriever == "reverse_id" and question.item_id == "q2":
            raise RetrieverSkipped("skipped: nothing recorded for q2")
        return super().retrieve(question, retriever, k)


def test_a_retriever_skipped_for_one_question_only(frozen):
    built = build_pools(frozen, MoodyAdapter(), k=2)
    assert built.coverage == {
        "q1": "full pool (2 of 2 retrievers)",
        "q2": "partial pool (1 of 2 retrievers)",
    }
    assert built.skipped == {"q1": {}, "q2": {"reverse_id": "skipped: nothing recorded for q2"}}
    # q2's pool holds word_overlap's nominations only: D3 then D4.
    q2 = {e.doc_id: [(n.retriever, n.rank) for n in e.nominations] for e in load_pool(frozen, "q2")}
    assert q2 == {"D3": [("word_overlap", 1)], "D4": [("word_overlap", 2)]}

    result = run(frozen, MoodyAdapter())["retrieval"]
    assert (result["pools"]["current"], result["pools"]["partial"]) == (2, 1)
    q1_row, q2_row = result["retrievers"]["reverse_id"]["per_question"]
    assert q1_row["status"] != "retriever skipped"
    # Skipped is not a score of zero: the recall is None and the reason is kept.
    assert (q2_row["status"], q2_row["recall"]) == ("retriever skipped", None)
    assert q2_row["reason"] == "skipped: nothing recorded for q2"


def test_overlap_and_coverage_words_by_hand():
    # a: D1 D2    b: D2 D3    c: D2
    entries = merge_rankings("q", {"a": ["D1", "D2"], "b": ["D2", "D3"], "c": ["D2"]})
    assert overlap(entries) == {
        "a": {"nominated": 2, "alone": 1},  # D1 is a's alone
        "b": {"nominated": 2, "alone": 1},  # D3 is b's alone
        "c": {"nominated": 1, "alone": 0},  # D2 was named by all three
    }
    assert overlap([]) == {}
    assert isinstance(entries[0], PoolEntry)

    full = {"planned": ["a", "b", "c"], "retrievers": {"a": {}, "b": {}, "c": {}}}
    assert coverage_text(full) == "full pool (3 of 3 retrievers)" and not is_partial(full)
    one = {"planned": ["a", "b", "c"], "retrievers": {"b": {}}}
    assert coverage_text(one) == "partial pool (1 of 3 retrievers)" and is_partial(one)
    # A pool written before this was recorded: its completeness is unknown, and it is not
    # called full.
    old = {"retrievers": {"a": {}}}
    assert coverage_text(old).startswith("pool of unknown completeness") and not is_partial(old)


def test_every_real_question_has_a_recorded_plan_written_for_its_exact_wording():
    # State since 2026-11-26. A plan is the list of search terms the local model wrote for one
    # question. It is recorded once, so a later run reads it and needs no model.
    real = pf.Path(__file__).resolve().parents[1] / "datasets" / "patent-chem-v1"
    questions = read_jsonl(real / "questions.jsonl", pf.QuestionItem)
    assert len(questions) == 12
    for q in questions:
        plan = json.loads((real / "pools" / "plans" / f"{q.item_id}.json").read_text("utf-8"))
        assert plan["question_sha256"] == pf.question_hash(q.question), q.item_id
        # is_result False would mean the mock wrote it, which is never fit for a real pool.
        assert plan["is_result"] is True, q.item_id
        assert plan["model"] == "qwen/qwen3.5-9b", q.item_id
        assert plan["search_terms"], q.item_id
