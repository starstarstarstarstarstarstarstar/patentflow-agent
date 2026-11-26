"""The engine's spans: what a trace says about a model call, a search and a rerank.

Every test reads the spans from memory (`spans` fixture, `tests/tracing_fixtures.py`). No test
needs a model: the model server is a function that answers what the test scripted.
"""

from __future__ import annotations

import httpx
import pytest
from opentelemetry.trace import StatusCode
from pydantic import BaseModel
from test_prooflayer_retrieve import (
    ListRetriever,
    WordAxisEmbedder,
    WordCountReranker,
    four_chunks,
    tiny_corpus,
)

from prooflayer import tracing
from prooflayer.generate import LLMError, OpenAICompatibleClient
from prooflayer.models import RetrievalQuery
from prooflayer.retrieve import (
    HybridRetriever,
    KeywordRetriever,
    RerankingRetriever,
    VectorRetriever,
)


class Reply(BaseModel):
    word: str


def model_server(*replies: int | dict) -> httpx.MockTransport:
    """A pretend model server: an int is answered as that HTTP status, a dict as a reply."""
    waiting = list(replies)

    def answer(_request: httpx.Request) -> httpx.Response:
        reply = waiting.pop(0)
        if isinstance(reply, int):
            return httpx.Response(reply, text="the server is busy")
        return httpx.Response(200, json=reply)

    return httpx.MockTransport(answer)


def chat(content: str, tokens_in: int, tokens_out: int) -> dict:
    return {
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out},
    }


def client(*replies: int | dict, **settings) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(
        "http://127.0.0.1:9/v1",
        model="made-up/model",
        transport=model_server(*replies),
        sleep=lambda _seconds: None,  # no real waiting between tries
        **settings,
    )


def test_a_model_call_is_one_span_with_model_tokens_retries_and_time(spans):
    asked = client(503, chat('{"word": "yes"}', tokens_in=1200, tokens_out=7))
    assert asked.complete("system", "user", Reply, 50).word == "yes"

    span = spans.one(tracing.SPAN_LLM_CALL)
    got = span.attributes
    assert got[tracing.ATTR_MODEL] == "made-up/model"
    assert got[tracing.ATTR_OPERATION] == "chat"
    assert got[tracing.ATTR_SERVER] == "127.0.0.1"
    assert got[tracing.ATTR_TOKENS_IN] == 1200 and got[tracing.ATTR_TOKENS_OUT] == 7
    assert got[tracing.ATTR_RETRIES] == 1  # the 503 was tried again once
    assert got[tracing.ATTR_OUTCOME] == "ok"
    # Time inside the two HTTP requests: measured, so more than nothing and no more than the
    # whole span.
    seconds = (span.end_time - span.start_time) / 1e9
    assert 0 < got[tracing.ATTR_REQUEST_SECONDS] <= seconds
    assert span.status.status_code is not StatusCode.ERROR
    # Neither the prompt nor the reply is on the span: they can hold a private document.
    assert not any(value == "user" or "yes" in str(value) for value in got.values())


def test_the_numbers_on_a_span_are_that_calls_own_not_the_clients_running_total(spans):
    asked = client(chat('{"word": "a"}', 100, 1), chat('{"word": "b"}', 30, 2))
    asked.complete("s", "u", Reply, 50)
    asked.complete("s", "u", Reply, 50)
    first, second = spans.named(tracing.SPAN_LLM_CALL)
    assert (
        first.attributes[tracing.ATTR_TOKENS_IN],
        second.attributes[tracing.ATTR_TOKENS_IN],
    ) == (
        100,
        30,
    )
    assert asked.prompt_tokens == 130  # the client's own total still adds up


def test_a_failed_model_call_says_why_on_its_span_and_is_marked_as_an_error(spans):
    asked = client(503, 503, max_retries=1)
    with pytest.raises(LLMError):
        asked.complete("s", "u", Reply, 50)
    span = spans.one(tracing.SPAN_LLM_CALL)
    assert span.attributes[tracing.ATTR_OUTCOME] == "transport"
    assert span.attributes[tracing.ATTR_RETRIES] == 1
    assert span.attributes[tracing.ATTR_TOKENS_IN] == 0  # no reply, so no tokens were counted
    assert span.status.status_code is StatusCode.ERROR


def test_a_hybrid_search_is_one_span_with_one_span_of_each_part_inside(spans, prooflayer_store):
    embedder = WordAxisEmbedder()
    tiny_corpus(prooflayer_store, embedder)
    keyword = KeywordRetriever(prooflayer_store, prooflayer_store.keyword_index)
    vector = VectorRetriever(prooflayer_store, prooflayer_store.vector_index, embedder)
    spans.clear()
    hits = HybridRetriever([keyword, vector]).retrieve(
        RetrievalQuery(text="copper furnace", top_k=3)
    )

    found = {s.attributes[tracing.ATTR_RETRIEVER]: s for s in spans.named(tracing.SPAN_RETRIEVE)}
    assert set(found) == {"hybrid", "keyword", "vector"}
    assert found["hybrid"].attributes[tracing.ATTR_TOP_K] == 3
    assert found["hybrid"].attributes[tracing.ATTR_RESULTS] == len(hits) == 3
    for part in ("keyword", "vector"):
        assert spans.parent_of(found[part]) is found["hybrid"]
    # The question is not on any span.
    assert not any("copper" in str(v) for s in spans.all() for v in s.attributes.values())


def test_reranking_is_its_own_span_inside_the_retrieve_span(spans):
    a, b, c, d = four_chunks()
    retriever = RerankingRetriever(
        ListRetriever("keyword", [b, c, d, a]), WordCountReranker("copper"), depth=4
    )
    retriever.retrieve(RetrievalQuery(text="copper", top_k=2))

    rerank = spans.one(tracing.SPAN_RERANK)
    outer = spans.parent_of(rerank)
    assert outer is not None and outer.name == tracing.SPAN_RETRIEVE
    assert outer.attributes[tracing.ATTR_RETRIEVER] == "keyword+rerank"
    assert (
        rerank.attributes["prooflayer.candidates"] == 4
        and outer.attributes[tracing.ATTR_RESULTS] == 2
    )


def test_an_exception_inside_a_span_is_written_on_it_and_still_reaches_the_caller(spans):
    with pytest.raises(ZeroDivisionError), tracing.span("made.up", size=3, missing=None):
        1 / 0  # noqa: B018
    span = spans.one("made.up")
    assert span.status.status_code is StatusCode.ERROR
    assert dict(span.attributes) == {"size": 3}  # an unknown value is left out, not "None"
    assert span.events[0].name == "exception"
    assert tracing.current_trace_id() == ""  # outside any span: no id, and no error
