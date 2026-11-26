"""PatentFlow on the ProofLayer engine (build step 15): the bridge, the setting, the client.

No test here needs a model, a key or the network. The model is PatentFlow's built-in mock or
a pretend HTTP server (`httpx.MockTransport`).
"""

from __future__ import annotations

import json

import httpx
import pytest
from conftest import QUESTION
from pydantic import BaseModel

from patentflow.engine_bridge import COLLECTION, EngineBridge, to_engine
from patentflow.llm import get_llm
from patentflow.llm.base import LLMError
from patentflow.llm.engine_client import EngineLLMClient
from patentflow.llm.mock import MockLLM
from patentflow.llm.openai_compat import OpenAICompatibleClient
from patentflow.pipeline.orchestrator import ResearchOrchestrator
from patentflow.pipeline.verification import check_fact
from patentflow.providers.offline import OfflineFixtureProvider
from patentflow.schemas import (
    ExtractedFact,
    Passage,
    PatentDocument,
    ResearchRequest,
    RunStatus,
    SupportStatus,
)
from patentflow.storage.db import RunStore
from prooflayer.models import chunk_problems
from prooflayer.verify.rule_verifier import WHOLE_CHUNK_WARNING


def made_document(n_filler: int = 30) -> PatentDocument:
    """A document long enough that passages have to be chosen: one passage is about tungsten."""
    texts = [
        f"Filler paragraph number {i} talks about housings and screws." for i in range(n_filler)
    ]
    texts[17] = "The anode was calcined at 850 °C for 2 hours under argon; tungsten was added."
    passages = [
        Passage(
            passage_id=f"MADE1:{i + 1:03d}",
            publication_number="MADE1",
            section="description",
            text=t,
        )
        for i, t in enumerate(texts)
    ]
    return PatentDocument(
        publication_number="MADE1", title="A made document", provider="test", passages=passages
    )


def fact_for(doc: PatentDocument, passage_id: str, statement: str, quote: str) -> ExtractedFact:
    return ExtractedFact(
        publication_number=doc.publication_number,
        passage_id=passage_id,
        category="condition",
        statement=statement,
        quote=quote,
        extractor="test",
    )


# ------------------------------------------------------------------ documents and chunks
def test_a_document_becomes_one_page_with_one_chunk_per_passage():
    doc = made_document()
    document, chunks = to_engine(doc)
    assert document.collection == COLLECTION and len(document.pages) == 1
    assert len(chunks) == len(doc.passages)
    for passage, chunk in zip(doc.passages, chunks, strict=True):
        # THE rule of the engine's model: the chunk text is the page text at its spans.
        assert chunk_problems(chunk, document) == []
        assert document.span_text(chunk.spans[0]) == passage.text
        assert chunk.metadata["passage_id"] == passage.passage_id


def test_the_same_document_gets_the_same_id_and_saving_twice_changes_nothing():
    bridge = EngineBridge()
    first = bridge.add(made_document())
    before = bridge.store.counts()
    second = bridge.add(made_document())
    assert first.document_id == second.document_id
    assert bridge.store.counts() == before


def test_a_passage_with_no_text_is_left_out_not_an_error():
    doc = made_document()
    doc.passages = doc.passages[:3]
    doc.passages[1].text = ""
    _document, chunks = to_engine(doc)
    assert [c.metadata["passage_id"] for c in chunks] == ["MADE1:001", "MADE1:003"]


# ------------------------------------------------------------------ which passages go to the model
def test_the_engine_ranks_the_passage_that_holds_the_words_first():
    ranked = EngineBridge.rank_passages(made_document(), ["tungsten", "argon"], 5)
    assert ranked[0] == "MADE1:018"
    # "any of these words": passages with none of the words are not returned at all.
    assert ranked == ["MADE1:018"]


def test_ranking_with_no_usable_term_returns_nothing():
    assert EngineBridge.rank_passages(made_document(), ["", "  "], 5) == []


# ------------------------------------------------------------------ checking a fact
def test_a_true_fact_gets_the_old_verdict_and_an_exact_place():
    doc = made_document()
    docs = {doc.publication_number: doc}
    quote = "calcined at 850 °C for 2 hours under argon"
    fact = fact_for(doc, "MADE1:018", "The anode was calcined at 850 °C for 2 hours.", quote)
    bridge = EngineBridge()
    document = bridge.add(doc)
    new = bridge.check_fact(fact, docs)
    old = check_fact(fact, docs)
    assert new.status == old.status == SupportStatus.supported
    assert new.checks == old.checks and new.warnings == old.warnings
    # What the old path cannot say: where on the page the quote is.
    spans = bridge.claims[fact.fact_id].evidence[0].spans
    assert len(spans) == 1 and document.span_text(spans[0]) == quote


def test_a_wrong_number_and_a_missing_passage_get_the_old_verdicts():
    doc = made_document()
    docs = {doc.publication_number: doc}
    bridge = EngineBridge()
    bridge.add(doc)
    wrong = fact_for(
        doc, "MADE1:018", "The anode was calcined at 950 °C.", "calcined at 850 °C for 2 hours"
    )
    nowhere = fact_for(doc, "MADE1:999", "Tungsten was added.", "tungsten was added")
    for fact in (wrong, nowhere):
        new, old = bridge.check_fact(fact, docs), check_fact(fact, docs)
        assert (new.status, new.checks, new.warnings) == (old.status, old.checks, old.warnings)
    assert bridge.check_fact(wrong, docs).status != SupportStatus.supported
    assert bridge.check_fact(nowhere, docs).status == SupportStatus.invalid_citation


# ------------------------------------------------------------------ the whole pipeline, both paths
def run_offline(settings, tmp_path, **update):
    s = settings.model_copy(update=update)
    orchestrator = ResearchOrchestrator(
        s,
        OfflineFixtureProvider(s.offline_corpus),
        MockLLM(),
        RunStore(tmp_path / f"{len(update)}.sqlite3"),
    )
    return orchestrator, orchestrator.execute(
        orchestrator.create(ResearchRequest(question=QUESTION))
    )


def test_the_offline_run_gives_the_same_facts_and_verdicts_on_both_paths(settings, tmp_path):
    _, old = run_offline(settings, tmp_path, passages_per_document=40)
    orchestrator, new = run_offline(
        settings, tmp_path, passages_per_document=40, engine_retrieval="on"
    )
    assert old.status == new.status == RunStatus.awaiting_review
    assert [d.publication_number for d in new.documents] == [
        d.publication_number for d in old.documents
    ]

    def verdicts(run):
        by_fact = {f.fact_id: (f.passage_id, f.statement) for f in run.facts}
        return sorted(
            (
                *by_fact[fact_id],
                v.status,
                tuple(v.checks),
                tuple(w for w in v.warnings if w != WHOLE_CHUNK_WARNING),
            )
            for fact_id, v in run.verifications.items()
        )

    assert len(new.facts) >= 10
    assert verdicts(new) == verdicts(old)
    # Storage: every document of the run is in the engine store, one chunk per passage.
    counts = orchestrator.engine.store.counts()
    # (One fixture document is metadata only, with no passage: there is nothing to store.)
    with_text = [d for d in new.documents if d.passages]
    assert len(with_text) < len(new.documents)
    assert counts["documents"] == len(with_text)
    assert counts["chunks"] == sum(len(d.passages) for d in new.documents)
    assert settings.engine_store_path.is_file()


def test_with_the_setting_off_no_engine_store_is_made(settings, tmp_path):
    orchestrator, run = run_offline(settings, tmp_path, engine_retrieval="off")
    assert run.status == RunStatus.awaiting_review
    assert orchestrator._engine is None and not settings.engine_store_path.exists()


def test_a_long_document_is_cut_down_by_the_engine_retriever(settings, tmp_path):
    s = settings.model_copy(update={"engine_retrieval": "on", "passages_per_document": 3})
    orchestrator = ResearchOrchestrator(
        s, OfflineFixtureProvider(s.offline_corpus), MockLLM(), RunStore(":memory:")
    )
    kept = orchestrator._select_passages(made_document(), ["tungsten"])
    assert len(kept.passages) <= 3
    assert "MADE1:018" in [p.passage_id for p in kept.passages]


def test_the_defaults_are_the_ones_step_15_measured(settings):
    # Decided by the comparison in docs/prooflayer/EVAL.md section 6. Change a default only
    # with a new measurement beside it.
    assert (settings.engine_retrieval, settings.engine_llm) == EXPECTED_DEFAULTS


EXPECTED_DEFAULTS = ("on", "on")


# ------------------------------------------------------------------ the model client
class Shape(BaseModel):
    a: int


def pretend_server(replies: list[httpx.Response], seen: list[dict]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return replies.pop(0)

    return httpx.MockTransport(handler)


def reply(content: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        },
    )


def client(transport) -> EngineLLMClient:
    return EngineLLMClient(
        base_url="http://model.test/v1", model="m", max_retries=0, transport=transport
    )


def test_the_engine_client_answers_in_the_schema_and_counts():
    seen: list[dict] = []
    llm = client(pretend_server([reply('{"a": 1}')], seen))
    assert llm.complete_json("sys", "user", Shape) == Shape(a=1)
    assert (llm.calls, llm.prompt_tokens, llm.completion_tokens) == (1, 7, 3)
    assert seen[0]["response_format"]["type"] == "json_schema"


def test_a_bad_reply_is_asked_for_again_with_the_reason():
    seen: list[dict] = []
    llm = client(pretend_server([reply("not json"), reply('{"a": 2}')], seen))
    assert llm.complete_json("sys", "user", Shape, retries=1) == Shape(a=2)
    assert llm.calls == 2
    assert "previous reply was rejected" in seen[1]["messages"][1]["content"]


def test_a_reply_that_never_fits_ends_as_an_output_error():
    llm = client(pretend_server([reply("x"), reply("y")], []))
    with pytest.raises(LLMError) as caught:
        llm.complete_json("sys", "user", Shape, retries=1)
    assert caught.value.kind == "output"


def test_a_prompt_that_does_not_fit_is_not_asked_again():
    seen: list[dict] = []
    too_long = httpx.Response(400, text="tokens greater than the context length")
    llm = client(pretend_server([too_long], seen))
    with pytest.raises(LLMError) as caught:
        llm.complete_json("sys", "user", Shape, retries=2)
    # "context" is what makes the extract stage split its batch. One request only.
    assert caught.value.kind == "context" and len(seen) == 1


def test_the_setting_picks_the_client(settings):
    real = settings.model_copy(update={"llm_backend": "openai_compatible"})
    assert isinstance(
        get_llm(real.model_copy(update={"engine_llm": "off"})), OpenAICompatibleClient
    )
    assert isinstance(get_llm(real.model_copy(update={"engine_llm": "on"})), EngineLLMClient)
    # The engine's client always constrains the output; a user who switched that off keeps the old one.
    loose = real.model_copy(update={"engine_llm": "on", "llm_structured_output": False})
    assert isinstance(get_llm(loose), OpenAICompatibleClient)
