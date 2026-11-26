"""The ProofLayer adapter (engine retrievers as a system under test) and topping up pools.

No model is needed: the adapter is handed the five-word embedder and the word-count reranker
from `prooflayer_retrieval_fakes.py`, so the right document order is known by hand.
"""

from __future__ import annotations

import json

import pytest
from evalbench_dummy import DummyAdapter, build_tiny_dataset
from prooflayer_retrieval_fakes import WordAxisEmbedder, WordCountReranker

from evalbench import cli
from evalbench.adapters import prooflayer as adapter_module
from evalbench.adapters.base import (
    Adapter,
    AdapterError,
    QuestionRun,
    RankedDocs,
    RetrieverSkipped,
    check_ranking,
)
from evalbench.adapters.prooflayer import (
    PL_HYBRID,
    PL_HYBRID_RERANK,
    PL_KEYWORD,
    PL_VECTOR,
    PLANNED,
    ProofLayerAdapter,
    document_text,
)
from evalbench.adapters.prooflayer_agent import ProofLayerAgentAdapter
from evalbench.io import read_jsonl
from evalbench.pools import PoolError, build_pools, freeze_questions, top_up_pools
from evalbench.runner import validate
from evalbench.schema import CorpusDocument, CorpusPassage, PoolEntry, QuestionItem
from prooflayer.agent import AgentTrace
from prooflayer.generate import LLMError
from prooflayer.retrieve import ModelNotInstalled


def doc(doc_id: str, title: str, *passages: str) -> CorpusDocument:
    return CorpusDocument(
        doc_id=doc_id,
        title=title,
        passages=tuple(
            CorpusPassage(passage_id=f"{doc_id}:p{i}", section="description", text=text)
            for i, text in enumerate(passages, start=1)
        ),
    )


CORPUS = [
    doc("P1", "Copper smelting", "Copper ore was heated in the furnace.", "The slag was removed."),
    doc("P2", "Desalination", "The membrane separates salt from water.", "Water flows through."),
    doc("P3", "Galvanising", "Zinc was melted in the furnace.", "Steel was dipped in the zinc."),
    doc("P4", "A note on wire", "Copper wire was drawn.", "Copper wire was coiled."),
]


def question(text: str, item_id: str = "q1") -> QuestionItem:
    # model_construct: only the id and the text matter to a retriever; the other fields of a
    # real question (required facts and their evidence) are not needed to rank documents.
    return QuestionItem.model_construct(item_id=item_id, question=text)


def adapter(tmp_path, **changes) -> ProofLayerAdapter:
    settings = {"embedder": WordAxisEmbedder(), "reranker": WordCountReranker("wire")}
    made = ProofLayerAdapter(cache=tmp_path / "cache", **{**settings, **changes})
    made.prepare(CORPUS)
    return made


def test_each_retriever_ranks_documents_by_their_best_chunk(tmp_path):
    system = adapter(tmp_path)
    assert isinstance(system, Adapter)
    assert system.retrievers() == PLANNED and system.retrievers_not_built() == {}
    known = {d.doc_id for d in CORPUS}

    # Keyword: only P2 holds the word.
    assert system.retrieve(question("membrane"), PL_KEYWORD, 10).doc_ids == ("P2",)
    # Vector: the question points along "zinc"; P3 is the only document with that word, then
    # documents that share nothing (cosine 0) follow in a fixed order. P3 must be first.
    ranked = system.retrieve(question("zinc"), PL_VECTOR, 10)
    assert ranked.doc_ids[0] == "P3" and check_ranking(ranked, known, 10) == []
    # Hybrid: "copper furnace". P1 has both words in one chunk: first for both lists.
    ranked = system.retrieve(question("copper furnace"), PL_HYBRID, 3)
    assert isinstance(ranked, RankedDocs) and ranked.retriever == PL_HYBRID
    assert ranked.doc_ids[0] == "P1" and len(ranked.doc_ids) == 3
    assert check_ranking(ranked, known, 3) == []
    # Rerank: the double scores a chunk by how often it says "wire", so P4 jumps to the top
    # of the same hybrid list.
    assert system.retrieve(question("copper furnace"), PL_HYBRID_RERANK, 2).doc_ids[0] == "P4"
    # A document is listed once however many of its chunks were found.
    ranked = system.retrieve(question("copper wire water zinc furnace"), PL_KEYWORD, 10)
    assert sorted(ranked.doc_ids) == ["P1", "P2", "P3", "P4"]

    with pytest.raises(AdapterError, match="no retriever"):
        system.retrieve(question("x"), "keyword_question", 10)
    for name in PLANNED:
        assert system.retriever_config(name)["chunker"] == "structure/1:1200:150"
    assert system.retriever_config(PL_VECTOR)["embedder"] == "fake-word-axis/1"


def test_the_title_is_searchable_and_the_text_is_the_documents_own(tmp_path):
    assert document_text(CORPUS[1]).split("\n\n") == [
        "Desalination",
        "The membrane separates salt from water.",
        "Water flows through.",
    ]
    assert adapter(tmp_path).retrieve(question("desalination"), PL_KEYWORD, 10).doc_ids == ("P2",)


def test_the_store_is_built_once_and_a_changed_corpus_gets_a_new_one(tmp_path):
    first = adapter(tmp_path)
    first.retrieve(question("copper"), PL_KEYWORD, 5)
    assert first.store_built and first.chunks >= 4

    again = adapter(tmp_path)
    assert again.retrieve(question("membrane"), PL_KEYWORD, 5).doc_ids == ("P2",)
    assert not again.store_built and again.chunks == first.chunks  # read from the cache

    other = ProofLayerAdapter(cache=tmp_path / "cache", embedder=WordAxisEmbedder())
    other.prepare(CORPUS[:2])  # another corpus: its own folder, built from nothing
    other.retrieve(question("copper"), PL_KEYWORD, 5)
    assert other.store_built
    assert len(list((tmp_path / "cache").iterdir())) == 2

    twins = ProofLayerAdapter(cache=tmp_path / "twins", embedder=WordAxisEmbedder())
    twins.prepare([CORPUS[0], CORPUS[0].model_copy(update={"doc_id": "P9"})])
    with pytest.raises(AdapterError, match="identical text"):
        twins.retrieve(question("copper"), PL_KEYWORD, 5)


def test_without_the_models_only_keyword_search_runs_and_nothing_stands_in(tmp_path, monkeypatch):
    def absent(*args, **kwargs):
        raise ModelNotInstalled("BAAI/bge-small-en-v1.5 is not in the Hugging Face cache")

    monkeypatch.setattr(adapter_module, "OnnxEmbedder", absent)
    system = ProofLayerAdapter(cache=tmp_path / "cache")
    system.prepare(CORPUS)
    assert system.retrievers() == (PL_KEYWORD,)
    assert set(system.retrievers_not_built()) == {PL_VECTOR, PL_HYBRID, PL_HYBRID_RERANK}
    assert system.retrieve(question("membrane"), PL_KEYWORD, 5).doc_ids == ("P2",)
    with pytest.raises(RetrieverSkipped, match="not in the Hugging Face cache"):
        system.retrieve(question("membrane"), PL_HYBRID, 5)

    # The embedder is there but the reranker is not: only the reranked retriever is missing.
    monkeypatch.setattr(adapter_module, "reranker_status", lambda: "NOT INSTALLED: no files")
    system = ProofLayerAdapter(cache=tmp_path / "cache2", embedder=WordAxisEmbedder())
    system.prepare(CORPUS)
    assert system.retrievers() == (PL_KEYWORD, PL_VECTOR, PL_HYBRID)
    assert system.retrievers_not_built() == {
        PL_HYBRID_RERANK: "skipped: reranker NOT INSTALLED: no files"
    }


# ------------------------------------------------------------------ topping up pools


class LateAdapter(DummyAdapter):
    """A system that arrives after the pools were built, with one retriever and fixed answers."""

    name = "late"
    ANSWERS = {"q1": ("D4", "D1"), "q2": ("D1", "D3")}

    def retrievers(self) -> tuple[str, ...]:
        return ("late_search",)

    def retrievers_not_built(self) -> dict[str, str]:
        return {}

    def retriever_config(self, retriever: str) -> dict:
        return {"method": "fixed answers"}

    def retrieve(self, question: QuestionItem, retriever: str, k: int) -> RankedDocs:
        return RankedDocs(
            question_id=question.item_id,
            retriever=retriever,
            doc_ids=self.ANSWERS[question.item_id][:k],
        )


@pytest.fixture
def pooled(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    # q1: D1 D2 D3. q2: D3 D4 (worked out in test_evalbench_pools.py).
    build_pools(folder, DummyAdapter(), k=2)
    return folder


def test_top_up_appends_the_unjudged_documents_and_touches_nothing_else(pooled):
    before = {qid: (pooled / "pools" / f"{qid}.jsonl").read_bytes() for qid in ("q1", "q2")}
    done = top_up_pools(pooled, LateAdapter(), k=2)
    # q1: D4 is new, D1 was already pooled. q2: D1 is new, D3 was already pooled.
    assert done.added == {"q1": ["D4"], "q2": ["D1"]}
    assert done.contributed == {"q1": {"late_search": 2}, "q2": {"late_search": 2}}

    for qid, new_doc in (("q1", "D4"), ("q2", "D1")):
        after = (pooled / "pools" / f"{qid}.jsonl").read_bytes()
        assert after.startswith(before[qid]) and len(after) > len(before[qid])  # old bytes intact
        entries = read_jsonl(pooled / "pools" / f"{qid}.jsonl", PoolEntry)
        assert entries[-1].doc_id == new_doc
        assert [(n.retriever, n.rank) for n in entries[-1].nominations] == [("late_search", 1)]

    index = json.loads((pooled / "pools" / "index.json").read_text("utf-8"))
    tag = index["pools"]["q1"]
    assert tag["entries"] == 4
    assert sorted(tag["retrievers"]) == ["reverse_id", "word_overlap"]  # the original record stays
    assert tag["top_ups"] == [
        {
            "adapter": "late",
            "k": 2,
            "retrievers": {"late_search": {"method": "fixed answers"}},
            "contributed": {"late_search": 2},
            "skipped": {},
            "added": ["D4"],
        }
    ]
    # The manifest was pinned again: the dataset still validates.
    assert validate(pooled).problems == ()

    # A second top-up finds nothing new and writes nothing.
    snapshot = {p: p.read_bytes() for p in pooled.rglob("*") if p.is_file()}
    assert top_up_pools(pooled, LateAdapter(), k=2).added == {"q1": [], "q2": []}
    assert {p: p.read_bytes() for p in pooled.rglob("*") if p.is_file()} == snapshot


def test_top_up_refuses_what_it_cannot_do_honestly(tmp_path, pooled, capsys):
    no_pools = build_tiny_dataset(tmp_path / "no-pools")
    assert freeze_questions(no_pools, confirm=True)[0] == 0
    with pytest.raises(PoolError, match="only a current pool"):
        top_up_pools(no_pools, LateAdapter())
    with pytest.raises(PoolError, match="has no retriever"):
        top_up_pools(pooled, LateAdapter(), retrievers=["crystal_ball"])

    class Outside(LateAdapter):
        ANSWERS = {"q1": ("D99",), "q2": ("D1",)}

    snapshot = {p: p.read_bytes() for p in pooled.rglob("*") if p.is_file()}
    with pytest.raises(PoolError, match="not in the corpus"):
        top_up_pools(pooled, Outside(), k=2)
    # q2's ranking was fine, but nothing is written unless EVERY ranking passed.
    assert {p: p.read_bytes() for p in pooled.rglob("*") if p.is_file()} == snapshot

    # The command: the dummy system's own top 2 are all pooled already, so nothing is added.
    assert (
        cli.main(
            [
                "top-up-pools",
                "--dataset",
                str(pooled),
                "--adapter",
                "evalbench_dummy:DummyAdapter",
                "--k",
                "2",
            ]
        )
        == 0
    )
    assert "waiting for a judgment: 0" in capsys.readouterr().out


# ------------------------------------------------------------------ the PostgreSQL adapter


def test_postgres_adapter_runs_the_same_chunks_through_the_other_keyword_index(postgres_url):
    from evalbench.adapters.prooflayer import PL_KEYWORD_PG, ProofLayerPostgresAdapter

    system = ProofLayerPostgresAdapter(url=postgres_url)
    system.prepare(CORPUS)
    assert system.retrievers() == (PL_KEYWORD_PG,) and system.retrievers_not_built() == {}
    assert system.retrieve(question("membrane"), PL_KEYWORD_PG, 10).doc_ids == ("P2",)
    assert system.retrieve(question("desalination"), PL_KEYWORD_PG, 10).doc_ids == ("P2",)
    ranked = system.retrieve(question("copper wire water zinc furnace"), PL_KEYWORD_PG, 10)
    assert sorted(ranked.doc_ids) == ["P1", "P2", "P3", "P4"]
    assert system.store_built and "ts_rank" in system.retriever_config(PL_KEYWORD_PG)["method"]
    with pytest.raises(AdapterError, match="no retriever"):
        system.retrieve(question("membrane"), PL_KEYWORD, 10)

    # A second adapter finds the same documents already stored and saves nothing.
    again = ProofLayerPostgresAdapter(url=postgres_url)
    again.prepare(CORPUS)
    assert again.retrieve(question("membrane"), PL_KEYWORD_PG, 10).doc_ids == ("P2",)
    assert not again.store_built
    # Another corpus: the stored documents are replaced, not mixed with the new ones.
    other = ProofLayerPostgresAdapter(url=postgres_url)
    other.prepare(CORPUS[:1])
    assert other.retrieve(question("membrane"), PL_KEYWORD_PG, 10).doc_ids == ()
    assert other.store_built


def test_postgres_adapter_says_why_when_the_database_is_not_there():
    from evalbench.adapters.prooflayer import PL_KEYWORD_PG, ProofLayerPostgresAdapter

    # Port 1 on this machine: nothing listens there.
    system = ProofLayerPostgresAdapter(url="postgresql+psycopg://u:p@127.0.0.1:1/nowhere")
    system.prepare(CORPUS)
    with pytest.raises(RetrieverSkipped, match="PostgreSQL is not reachable at 127.0.0.1:1"):
        system.retrieve(question("membrane"), PL_KEYWORD_PG, 10)
    assert "deploy/dev/pg.sh up" in system.retrievers_not_built()[PL_KEYWORD_PG]


# ---------------------------------------------------------------------------------------
# (c) a full question: the engine's plain pipeline behind `run_question` (build step 12)
# ---------------------------------------------------------------------------------------


class PromptReadingClient:
    """A pretend model that READS the prompt: for each (statement, quote, words) it cites the
    numbered passage that holds `words`. So the test does not depend on the ranking."""

    model = "scripted"

    def __init__(self, *claims: tuple[str, str, str], fail: Exception | None = None):
        self._claims, self._fail = claims, fail
        self.calls = self.prompt_tokens = self.completion_tokens = 0

    def complete(self, system, user, answer_model, max_tokens):
        if self._fail:
            raise self._fail
        self.calls += 1
        blocks = user.split("\n[")[1:]  # each block starts "3] ..." then the passage text
        number_of = {block: int(block.split("]")[0]) for block in blocks}
        drafted = []
        for statement, quote, words in self._claims:
            passage = next((n for block, n in number_of.items() if words in block), 1)
            drafted.append({"statement": statement, "passage": passage, "quote": quote})
        return answer_model.model_validate({"answerable": True, "reason": "", "claims": drafted})


def test_a_full_question_runs_the_pipeline_and_hands_over_kept_and_dropped_claims(tmp_path):
    client = PromptReadingClient(
        ("Copper ore was heated in the furnace.", "Copper ore was heated in the furnace.", "ore"),
        ("Copper ore was heated to 900 C.", "Copper ore was heated to 900 C.", "ore"),  # made up
    )
    made = adapter(tmp_path, client=client)
    run = made.run_question(question("copper furnace"))
    assert isinstance(run, QuestionRun)
    kept, dropped = run.claims
    assert (kept.reported, kept.verdict.value, kept.doc_id) == (True, "supported", "P1")
    # The harness matches a claim to a required fact by the BENCHMARK's passage id. The engine
    # knows chunks, not benchmark passages, so the adapter has to translate (DEBUGGING-NOTES).
    assert kept.passage_id == "P1:p1"
    assert run.details["claims_without_benchmark_passage"] == 0
    assert (dropped.reported, dropped.verdict.value) == (False, "unsupported")
    assert "P1" in run.retrieved_doc_ids
    assert run.details["abstained"] is False and run.details["answer_support"] == "supported"
    # A stand-in is never a result, and its token counts are not passed off as measured.
    assert made.model_facts()["is_result"] is False
    assert run.prompt_tokens is None and run.completion_tokens is None
    assert made.run_settings()["retriever"] == PL_HYBRID


def test_a_model_failure_is_a_failed_question_not_an_empty_answer(tmp_path):
    down = LLMError("cannot reach the model server", kind="transport")
    made = adapter(tmp_path, client=PromptReadingClient(fail=down))
    with pytest.raises(AdapterError, match="the model failed: transport"):
        made.run_question(question("copper furnace"))


# ---------------------------------------------------------------------------------------
# (d) the same question through the AGENT workflow (build step 13)
# ---------------------------------------------------------------------------------------


class AgentReadingClient(PromptReadingClient):
    """The pretend model above, plus the agent's two small calls: a plan and a rewrite."""

    def __init__(self, *claims, fail=None):
        super().__init__(*claims, fail=fail)
        self.asked: list[str] = []

    def complete(self, system, user, answer_model, max_tokens):
        self.asked.append(answer_model.__name__)
        if self._fail:
            raise self._fail
        if answer_model.__name__ == "PlanDraft":
            self.calls += 1
            return answer_model.model_validate({"queries": []})
        if answer_model.__name__ == "RewriteDraft":
            self.calls += 1
            rewrites = self.asked.count("RewriteDraft")
            return answer_model.model_validate({"query": f"zinc steel wire {rewrites}"})
        return super().complete(system, user, answer_model, max_tokens)


def test_the_agent_adapter_retries_and_hands_over_the_same_shapes(tmp_path):
    client = AgentReadingClient(
        ("Copper ore was heated in the furnace.", "Copper ore was heated in the furnace.", "ore"),
        ("Copper ore was heated to 900 C.", "Copper ore was heated to 900 C.", "ore"),  # made up
    )
    made = ProofLayerAgentAdapter(
        cache=tmp_path / "cache",
        embedder=WordAxisEmbedder(),
        client=client,
        answer_top_k=1,  # one chunk a search, so every extra round reads a new document
        trace_dir=tmp_path / "traces",
    )
    made.prepare(CORPUS)
    run = made.run_question(question("copper ore furnace"))

    reported = [c for c in run.claims if c.reported]
    assert [(c.verdict.value, c.passage_id) for c in reported] == [("supported", "P1:p1")]
    # The made-up claim failed in round 0, so the agent searched again, twice, and stopped.
    assert run.details["rewrites"] == 2 and run.details["rounds"] == 3
    assert run.details["ended_in"] == "draft"
    assert run.details["claims_dropped"] == len(run.claims) - 1 >= 1
    assert client.asked.count("RewriteDraft") == 2 and client.asked.count("PlanDraft") == 1
    # The time is split by node of the graph, and the run left a trace that reads back.
    assert {"plan", "retrieve", "extract", "verify", "decide", "rewrite"} <= set(
        run.stage_latency_s
    )
    trace = AgentTrace.model_validate_json(
        (tmp_path / "traces" / "q1.repeat1.trace.json").read_text(encoding="utf-8")
    )
    assert trace.path.count("rewrite") == 2
    # It is a different experiment from the plain pipeline, and the manifest must say so.
    plain = adapter(tmp_path, client=client)
    assert made.run_settings()["pipeline"] != plain.run_settings()["pipeline"]
    assert made.model_facts()["prompt_hash"] != plain.model_facts()["prompt_hash"]
    assert made.run_settings()["max_extra_rounds"] == 2


def test_the_agent_adapter_reports_a_model_that_is_down_as_a_failed_question(tmp_path):
    down = LLMError("cannot reach the model server", kind="transport")
    made = ProofLayerAgentAdapter(
        cache=tmp_path / "cache",
        embedder=WordAxisEmbedder(),
        client=AgentReadingClient(fail=down),
        trace_dir=None,
    )
    made.prepare(CORPUS)
    with pytest.raises(AdapterError, match="the model failed: transport"):
        made.run_question(question("copper furnace"))
