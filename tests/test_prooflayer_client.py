"""The engine's model client against a pretend server: retries, backoff, timeout, bad replies.

`httpx.MockTransport` is a pretend network: every request the client sends is handed to a
function in the test, which answers it or raises the error a real network would raise. The
client's `sleep` is replaced by a function that only writes the wait down, so the test of
"wait 1 s, then 2 s" takes no time at all.
"""

import json

import httpx
import pytest
from pydantic import BaseModel, Field

from prooflayer.generate import LLMError, ModelClient, OpenAICompatibleClient


class Verdict(BaseModel):
    label: str
    score: int = Field(ge=0, le=10)


def reply(content: str, finish: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        },
    )


GOOD = '{"label": "ok", "score": 3}'


def client_with(script: list, **settings):
    """A client whose server answers with the next item of `script` on each request."""
    seen: list[dict] = []
    waits: list[float] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    client = OpenAICompatibleClient(
        "http://model.test/v1",
        model="m",
        transport=httpx.MockTransport(server),
        sleep=waits.append,
        **settings,
    )
    return client, seen, waits


def test_it_returns_an_object_and_sends_the_schema():
    client, seen, waits = client_with([reply(GOOD)])
    assert isinstance(client, ModelClient)
    answer = client.complete("system words", "user words", Verdict, max_tokens=50)
    assert answer == Verdict(label="ok", score=3)
    body = seen[0]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"]["required"] == ["label", "score"]
    assert body["temperature"] == 0 and body["max_tokens"] == 50
    assert (client.calls, client.prompt_tokens, client.completion_tokens) == (1, 11, 7)
    assert waits == [] and client.retries == 0


def test_a_failing_server_is_tried_again_with_longer_waits():
    down = httpx.ConnectError("connection refused")
    client, seen, waits = client_with([down, httpx.Response(503, text="loading"), reply(GOOD)])
    assert client.complete("s", "u", Verdict).label == "ok"
    assert len(seen) == 3
    assert waits == [1.0, 2.0]  # backoff: each wait is twice the one before
    assert client.retries == 2


def test_it_gives_up_after_the_last_retry_and_says_how_often_it_tried():
    client, seen, waits = client_with([httpx.Response(500, text="boom")] * 3)
    with pytest.raises(LLMError, match="HTTP 500.*gave up after 3 tries") as caught:
        client.complete("s", "u", Verdict)
    assert caught.value.kind == "transport"
    assert len(seen) == 3 and waits == [1.0, 2.0]


def test_a_timeout_is_its_own_kind_of_error():
    slow = httpx.ReadTimeout("timed out")
    client, _, waits = client_with([slow, slow], max_retries=1, timeout_s=5)
    with pytest.raises(LLMError, match="did not answer within 5 s") as caught:
        client.complete("s", "u", Verdict)
    assert caught.value.kind == "timeout"
    assert waits == [1.0]


def test_a_request_the_server_refuses_is_not_sent_twice():
    client, seen, waits = client_with([httpx.Response(400, text="bad request")])
    with pytest.raises(LLMError, match="HTTP 400") as caught:
        client.complete("s", "u", Verdict)
    assert caught.value.retryable is False and len(seen) == 1 and waits == []

    too_long = httpx.Response(400, text="tokens greater than the context length")
    client, _, _ = client_with([too_long])
    with pytest.raises(LLMError) as caught:
        client.complete("s", "u", Verdict)
    assert caught.value.kind == "context"


def test_a_reply_that_is_not_json_gives_a_clear_error_and_no_retry():
    client, seen, _ = client_with([reply("Thinking Process: first I will consider")])
    with pytest.raises(LLMError) as caught:
        client.complete("s", "u", Verdict)
    assert caught.value.kind == "output"
    assert "holds no JSON object" in str(caught.value)
    assert "Thinking Process" in str(caught.value)  # the message shows what came back
    assert len(seen) == 1  # the same request would get the same reply


def test_a_reply_cut_off_at_the_token_limit_says_so():
    client, _, _ = client_with([reply('{"label": "ok", "sco', finish="length")])
    with pytest.raises(LLMError, match="cut off at max_tokens=40"):
        client.complete("s", "u", Verdict, max_tokens=40)


def test_json_of_the_wrong_shape_names_the_field():
    client, _, _ = client_with([reply('{"label": "ok", "score": 99}')])
    with pytest.raises(LLMError, match="does not fit Verdict") as caught:
        client.complete("s", "u", Verdict)
    assert "score" in str(caught.value) and caught.value.kind == "output"


def test_thinking_text_in_front_of_the_json_is_ignored():
    client, _, _ = client_with([reply("<think>let me see</think>\n" + GOOD)])
    assert client.complete("s", "u", Verdict).score == 3


def test_settings_come_from_the_environment_and_the_key_stays_out_of_errors(monkeypatch):
    monkeypatch.setenv("PROOFLAYER_LLM_BASE_URL", "http://elsewhere.test/v1/")
    monkeypatch.setenv("PROOFLAYER_LLM_MODEL", "some-model")
    monkeypatch.setenv("PROOFLAYER_LLM_API_KEY", "secret-key-123")
    monkeypatch.setenv("PROOFLAYER_LLM_MAX_RETRIES", "0")
    seen: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(500, text="boom")

    client = OpenAICompatibleClient(transport=httpx.MockTransport(server), sleep=lambda s: None)
    assert client.model == "some-model" and client.max_retries == 0
    with pytest.raises(LLMError) as caught:
        client.complete("s", "u", Verdict)
    assert str(seen[0].url) == "http://elsewhere.test/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer secret-key-123"
    assert "secret-key-123" not in str(caught.value)
