"""The circuit breaker in front of the model client. No database, no model, no waiting:
the breaker's clock is a number the test moves."""

from __future__ import annotations

import pytest
from cloud_jobs import model_down
from test_prooflayer_pipeline import ScriptedClient, drafted

from prooflayer.generate import LLMError
from prooflayer.generate.generator import DraftAnswer
from prooflayer_cloud.model_client import CircuitBreaker, GuardedClient


class Time:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def guarded(*replies, failures: int = 3, reset_s: float = 60.0):
    time = Time()
    inner = ScriptedClient(*replies)
    breaker = CircuitBreaker(failures, reset_s, clock=time)
    return GuardedClient(inner, breaker), inner, breaker, time


def ask(client):
    return client.complete("system", "user", DraftAnswer, 100)


def test_it_opens_after_failures_in_a_row_and_then_fails_fast_and_says_why():
    client, inner, breaker, time = guarded(model_down(), model_down(), model_down(), drafted())
    for _ in range(3):
        with pytest.raises(LLMError) as failed:
            ask(client)
        assert failed.value.kind == "transport"
    assert breaker.state == "open" and len(inner.prompts) == 3

    time.now += 20
    with pytest.raises(LLMError) as refused:
        ask(client)
    # Fast: the model was NOT called a fourth time.
    assert len(inner.prompts) == 3
    # And it says why, what the last failure was, and when it tries again.
    message = str(refused.value)
    assert refused.value.kind == "circuit_open" and refused.value.retryable is True
    assert "circuit breaker open" in message and "Next try in 40 s" in message
    assert "cannot reach the model server" in message
    assert client.server_failure is refused.value


def test_after_the_wait_one_trial_goes_through_and_success_closes_it():
    client, inner, breaker, time = guarded(model_down(), model_down(), drafted(), failures=2)
    for _ in range(2):
        with pytest.raises(LLMError):
            ask(client)
    time.now += 60
    assert breaker.state == "half_open"
    assert ask(client).answerable is True  # the trial
    assert breaker.state == "closed" and len(inner.prompts) == 3


def test_a_failed_trial_opens_it_again_for_a_full_wait():
    client, inner, breaker, time = guarded(model_down(), model_down(), model_down(), failures=2)
    for _ in range(2):
        with pytest.raises(LLMError):
            ask(client)
    time.now += 60
    with pytest.raises(LLMError) as trial:
        ask(client)
    assert trial.value.kind == "transport" and len(inner.prompts) == 3
    time.now += 59
    with pytest.raises(LLMError) as refused:
        ask(client)
    assert refused.value.kind == "circuit_open" and len(inner.prompts) == 3


def test_while_the_trial_is_out_nobody_else_is_let_through():
    breaker = CircuitBreaker(1, 60.0, clock=(time := Time()))
    breaker.failed(model_down())
    time.now += 61
    breaker.before_call()  # the trial is on its way
    with pytest.raises(LLMError):
        breaker.before_call()
    breaker.succeeded()
    breaker.before_call()  # closed again


def test_a_success_in_between_starts_the_count_again():
    client, _, breaker, _ = guarded(
        model_down(), model_down(), drafted(), model_down(), model_down()
    )
    for expected in ("fail", "fail", "ok", "fail", "fail"):
        if expected == "ok":
            ask(client)
        else:
            with pytest.raises(LLMError):
                ask(client)
    assert breaker.state == "closed"  # never three in a row


def test_a_reply_that_is_not_the_json_asked_for_does_not_open_it():
    bad = [LLMError("the reply holds no JSON object", retryable=False, kind="output")] * 5
    client, inner, breaker, _ = guarded(*bad, failures=2)
    for _ in range(5):
        with pytest.raises(LLMError):
            ask(client)
    # The server answered every time. The breaker is about a server that does not.
    assert breaker.state == "closed" and len(inner.prompts) == 5
    assert client.server_failure is None


def test_the_counters_the_generator_reads_are_the_inner_clients():
    client, inner, _, _ = guarded(drafted())
    ask(client)
    assert (client.calls, client.prompt_tokens, client.model) == (1, 100, inner.model)
