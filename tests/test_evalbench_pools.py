"""Freezing questions and building pools, on a temp copy of a tiny dataset.

The tiny dataset and the dummy system are described, with every ranking worked out by hand,
at the top of `tests/evalbench_dummy.py`. The real dataset is only ever read here.
"""

import hashlib
import json
from pathlib import Path

import pytest
from evalbench_dummy import (
    DummyAdapter,
    add_relevance_labels,
    build_tiny_dataset,
    tiny_questions,
)

from evalbench import cli
from evalbench.io import load_manifest, read_jsonl, verify_manifest
from evalbench.labelling import load_relevance_deck, question_hash
from evalbench.pools import (
    POOL_SEED,
    PoolError,
    build_pools,
    check_pools,
    freeze_questions,
    merge_rankings,
    pin_files,
    questions_state,
)
from evalbench.runner import validate
from evalbench.schema import PoolEntry

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-chem-v1"
DOCS = {"D1", "D2", "D3", "D4"}


def by_hand_order(question_id: str, doc_ids: set[str]) -> list[str]:
    """The pool order worked out without the code under test: sort by sha256("seed:qid:doc")."""
    return sorted(
        doc_ids, key=lambda d: hashlib.sha256(f"{POOL_SEED}:{question_id}:{d}".encode()).hexdigest()
    )


@pytest.fixture
def frozen(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    return folder


# ------------------------------------------------------------------ freezing


def test_freeze_command_refuses_drafts_then_freezes_reviewed_questions(tmp_path, capsys):
    marked = build_tiny_dataset(tmp_path / "marked", notes="DRAFT by AI.")
    assert cli.main(["freeze-questions", "--dataset", str(marked), "--confirm"]) == 1
    assert "REFUSED: 2 questions still say DRAFT" in capsys.readouterr().out
    assert questions_state(marked)[0] == "none"

    reviewed = build_tiny_dataset(tmp_path / "reviewed")
    assert cli.main(["freeze-questions", "--dataset", str(reviewed)]) == 1  # dry run
    assert not (reviewed / "questions.jsonl").exists()
    assert cli.main(["freeze-questions", "--dataset", str(reviewed), "--confirm"]) == 0
    assert questions_state(reviewed)[0] == "frozen"
    assert load_manifest(reviewed).files["questions.jsonl"].records == 2
    assert verify_manifest(reviewed) == []


def test_a_hand_edit_after_freezing_is_noticed(frozen):
    path = frozen / "questions.jsonl"
    path.write_text(path.read_text("utf-8").replace("are given", "are stated"), "utf-8")
    state, why = questions_state(frozen)
    assert state == "broken" and "differs from the checksum" in why
    with pytest.raises(PoolError, match="not frozen"):
        build_pools(frozen, DummyAdapter(), k=2)
    assert any("questions.jsonl" in p for p in validate(frozen).problems)


# ------------------------------------------------------------------ merging, by hand


def test_merge_keeps_one_entry_per_document_with_every_nomination():
    entries = merge_rankings("q1", {"word_overlap": ["D1", "D2"], "reverse_id": ["D3", "D2"]})
    assert [e.doc_id for e in entries] == by_hand_order("q1", {"D1", "D2", "D3"})
    nominations = {e.doc_id: [(n.retriever, n.rank) for n in e.nominations] for e in entries}
    assert nominations == {
        "D1": [("word_overlap", 1)],
        "D2": [("reverse_id", 2), ("word_overlap", 2)],  # proposed twice, listed once
        "D3": [("reverse_id", 1)],
    }


def test_pool_order_does_not_follow_any_retrievers_rank():
    # Ten documents, one retriever ranking them d00..d09. If the pool kept that order the
    # labeller could read the rank off the screen.
    ranked = [f"d{i:02d}" for i in range(10)]
    pooled = [e.doc_id for e in merge_rankings("q1", {"r": ranked})]
    assert sorted(pooled) == ranked and pooled != ranked and pooled != ranked[::-1]
    assert pooled == by_hand_order("q1", set(ranked))


# ------------------------------------------------------------------ building


def test_pools_need_frozen_questions(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    with pytest.raises(PoolError, match="not frozen"):
        build_pools(folder, DummyAdapter(), k=2)
    assert not (folder / "pools").exists()


def test_build_pools_by_hand(frozen):
    built = build_pools(frozen, DummyAdapter(), k=2)
    # q1: word_overlap D1 D2, reverse_id D3 D2 -> 3 documents. q2: D3 D4 and D4 D3 -> 2.
    assert built.built == {"q1": 3, "q2": 2}
    assert built.kept == []
    assert built.not_built == {"crystal_ball": "not built: this is a test double"}

    q1 = read_jsonl(frozen / "pools" / "q1.jsonl", PoolEntry)
    assert [e.doc_id for e in q1] == by_hand_order("q1", {"D1", "D2", "D3"})
    q2 = {
        e.doc_id: [(n.retriever, n.rank) for n in e.nominations]
        for e in read_jsonl(frozen / "pools" / "q2.jsonl", PoolEntry)
    }
    assert q2 == {
        "D3": [("reverse_id", 2), ("word_overlap", 1)],
        "D4": [("reverse_id", 1), ("word_overlap", 2)],
    }

    index = json.loads((frozen / "pools" / "index.json").read_text("utf-8"))
    questions = {q.item_id: q.question for q in tiny_questions()}
    assert (
        index["pools"]["q1"]["question_sha256"]
        == hashlib.sha256(questions["q1"].encode("utf-8")).hexdigest()
        == question_hash(questions["q1"])
    )
    assert (index["pools"]["q1"]["k"], index["pools"]["q1"]["entries"]) == (2, 3)
    assert sorted(index["pools"]["q1"]["retrievers"]) == ["reverse_id", "word_overlap"]

    # Pools are pinned, and the dataset still validates.
    assert {"pools/q1.jsonl", "pools/q2.jsonl", "pools/index.json"} <= set(
        load_manifest(frozen).files
    )
    assert verify_manifest(frozen) == []
    assert validate(frozen).problems == ()


def test_the_labelling_page_reads_what_build_pools_writes(frozen):
    build_pools(frozen, DummyAdapter(), k=2)
    deck = load_relevance_deck(frozen)
    assert deck.problems == ()
    assert sorted(deck.order) == [
        ("q1", "D1"),
        ("q1", "D2"),
        ("q1", "D3"),
        ("q2", "D3"),
        ("q2", "D4"),
    ]


def test_one_retriever_only_and_a_current_pool_is_never_rebuilt(frozen):
    first = build_pools(frozen, DummyAdapter(), retrievers=["word_overlap"], k=2)
    assert first.built == {"q1": 2, "q2": 2}  # q1 is D1 D2 only now
    before = (frozen / "pools" / "q1.jsonl").read_bytes()
    again = build_pools(frozen, DummyAdapter(), k=2)  # both retrievers this time
    assert (again.built, again.kept) == ({}, ["q1", "q2"])
    assert (frozen / "pools" / "q1.jsonl").read_bytes() == before


def test_a_retriever_that_is_not_built_is_refused_with_its_reason(frozen):
    with pytest.raises(PoolError, match="crystal_ball.*not built"):
        build_pools(frozen, DummyAdapter(), retrievers=["crystal_ball"], k=2)
    with pytest.raises(PoolError, match="no retriever 'nonsense'"):
        build_pools(frozen, DummyAdapter(), retrievers=["nonsense"], k=2)
    assert not (frozen / "pools").exists()


# ------------------------------------------------------------------ stale pools


def edit_question_and_repin(folder: Path) -> None:
    """Somebody changes the text of q1 and updates the manifest: the file is 'frozen' again,
    but the pool of q1 was built for the old text."""
    path = folder / "questions.jsonl"
    path.write_text(path.read_text("utf-8").replace("are given", "are stated"), "utf-8")
    pin_files(folder, ["questions.jsonl"])


def test_a_changed_question_makes_its_pool_stale_and_the_validator_says_so(frozen):
    build_pools(frozen, DummyAdapter(), k=2)
    edit_question_and_repin(frozen)

    report = validate(frozen)
    assert report.problems == (
        "pools: q1: its pool is stale (the question text changed after the pool was built)",
    )
    assert report.counts["pools_current"] == 1  # q2 is untouched
    # The labelling page stops showing the stale question.
    assert {q for q, _ in load_relevance_deck(frozen).order} == {"q2"}

    with pytest.raises(PoolError, match="stale pools: q1"):
        build_pools(frozen, DummyAdapter(), k=2)
    rebuilt = build_pools(frozen, DummyAdapter(), k=2, rebuild_stale=True)
    assert (rebuilt.built, rebuilt.kept) == ({"q1": 3}, ["q2"])
    assert validate(frozen).problems == ()


def test_a_judged_question_cannot_get_a_new_pool(frozen):
    build_pools(frozen, DummyAdapter(), k=2)
    add_relevance_labels(frozen)
    edit_question_and_repin(frozen)
    with pytest.raises(PoolError, match="q1: already has relevance judgments"):
        build_pools(frozen, DummyAdapter(), k=2, rebuild_stale=True)


def test_pool_problems_are_named(frozen):
    build_pools(frozen, DummyAdapter(), k=2)
    questions = tiny_questions()
    # A document that is not in the corpus, and a pool for a question nobody asked.
    assert check_pools(frozen, questions, DOCS - {"D4"}).problems == (
        "q2: its pool names documents that are not in the corpus (D4)",
    )
    (frozen / "pools" / "q9.jsonl").write_text("", "utf-8")
    assert check_pools(frozen, questions, DOCS).problems == (
        "q9: a pool exists for a question that is not in questions.jsonl",
    )


def test_a_relevance_label_outside_the_pool_is_a_problem(frozen):
    from evalbench_dummy import relevance_label

    from evalbench.io import append_jsonl

    build_pools(frozen, DummyAdapter(), k=2)
    # D1 is not in the pool of q2 (q2 pooled D3 and D4 only).
    append_jsonl(frozen / "labels" / "relevance.jsonl", relevance_label("r9", "q2", "D1", 2))
    problems = validate(frozen).problems
    assert (
        len(problems) == 1
        and "labelled targets do not exist" in problems[0]
        and "q2/D1" in problems[0]
    )


# ------------------------------------------------------------------ the real dataset is left alone


THREE = ["keyword_planned_terms", "keyword_question", "vector_search"]
PL_FOUR = ["pl_hybrid", "pl_hybrid_rerank", "pl_keyword", "pl_vector"]


def test_real_pools_are_full_pools_of_three_retrievers():
    # State since 2026-11-26: 12 frozen questions (frozen without expert review, see
    # docs/evalbench/LABEL-LOG.md), each with a pool built from all three retrievers.
    index = json.loads((REAL / "pools" / "index.json").read_text("utf-8"))
    assert index["not_built"] == {}
    assert sorted(index["pools"]) == [f"pcv1-q{n:02d}" for n in range(1, 13)]
    for qid, tag in index["pools"].items():
        assert sorted(tag["retrievers"]) == THREE, qid
        assert sorted(tag["planned"]) == THREE, qid
        assert tag["skipped"] == {}, qid  # a skipped retriever would make the pool partial
        assert tag["k"] == 10, qid
        entries = read_jsonl(REAL / "pools" / f"{qid}.jsonl", PoolEntry)
        doc_ids = [e.doc_id for e in entries]
        assert len(doc_ids) == len(set(doc_ids)) == tag["entries"], qid
        # Documents appended later by `evalbench top-up-pools` (build step 11: the four
        # ProofLayer retrievers) are written down in `top_ups` and sit at the END of the file.
        added = [d for top_up in tag.get("top_ups", []) for d in top_up["added"]]
        assert doc_ids[len(doc_ids) - len(added) :] == added, qid
        for top_up in tag.get("top_ups", []):
            # Two top-ups were made: the four SQLite-backed retrievers, then the same keyword
            # search on PostgreSQL. A question either of them added nothing to has no record.
            assert top_up["k"] == 10, qid
            assert (top_up["adapter"], sorted(top_up["retrievers"])) in (
                ("prooflayer", PL_FOUR),
                ("prooflayer-postgres", ["pl_keyword_pg"]),
            ), qid
        first = entries[: len(entries) - len(added)]
        # The first build: three top-10 lists merged, so at least 10 documents (all agree)
        # and at most 30 (none do), nominated by the three original retrievers only.
        assert 10 <= len(first) <= 30, qid
        assert {n.retriever for e in first for n in e.nominations} <= set(THREE), qid
        # An appended document is one the first three had not proposed.
        late = {n.retriever for e in entries[len(first) :] for n in e.nominations}
        assert late <= {*PL_FOUR, "pl_keyword_pg"}, qid
        # A retriever that ran may have found fewer than 10, never more, never none.
        assert all(1 <= n <= 10 for n in tag["contributed"].values()), qid
    report = validate(REAL)
    assert report.problems == ()
    assert (report.counts["pools_current"], report.partial_pools) == (12, 0)


def test_tests_cannot_change_the_real_questions_or_pools(capsys):
    # These assertions come FIRST on purpose. build-pools writes when a frozen question has
    # no current pool. Only when every one of the 12 has a current pool can the command do
    # nothing but report "kept", so the commands below are reached only in that case.
    report = validate(REAL)
    assert report.problems == ()
    assert report.counts["pools_current"] == 12
    before = {p.relative_to(REAL): p.read_bytes() for p in REAL.rglob("*") if p.is_file()}

    # Frozen questions are never replaced, with or without --confirm.
    assert cli.main(["freeze-questions", "--dataset", str(REAL)]) == 1
    assert "already exists" in capsys.readouterr().out
    assert cli.main(["freeze-questions", "--dataset", str(REAL), "--confirm"]) == 1
    assert "already exists" in capsys.readouterr().out
    # A pool that is built is never rebuilt: judgments may already hang on it.
    assert cli.main(["build-pools", "--dataset", str(REAL)]) == 0
    out = capsys.readouterr().out
    assert out.count("its pool is current and was left alone") == 12
    assert "built " not in out
    after = {p.relative_to(REAL): p.read_bytes() for p in REAL.rglob("*") if p.is_file()}
    assert after == before
