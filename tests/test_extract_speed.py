"""The extract-stage speed options of 2026-11-27: concurrency, reply cache, early stop.

All three are off by default; these tests pin that turning one on does not change what a run
produces from the same model replies (docs/patentflow/BENCHMARK-SPEED.md).
"""

from __future__ import annotations

import json
import threading
import time

import httpx
import pytest
import respx
from conftest import QUESTION

from patentflow.config import Settings
from patentflow.llm import get_llm
from patentflow.llm.base import LLMError, LLMResponse
from patentflow.llm.cache import CachedReply, ReplyCache, request_key
from patentflow.llm.early_stop import OVERCAP_CHARS, RunawayDetector, first_trigger
from patentflow.llm.mock import MockLLM
from patentflow.llm.openai_compat import OpenAICompatibleClient
from patentflow.llm.prompts import payload_of, task_of
from patentflow.pipeline.orchestrator import ResearchOrchestrator
from patentflow.providers.offline import OfflineFixtureProvider
from patentflow.schemas import ResearchRequest, RunStatus

LM = "http://localhost:1234/v1"


# -- concurrency ---------------------------------------------------------------------------


class SlowAndChoky(MockLLM):
    """Mock model: random delays (so concurrent replies finish out of order), refuses batches
    of more than one passage (so batches split), and records the most calls in flight."""

    def __init__(self, poison: str | None = None):
        super().__init__()
        self.poison = poison
        self.in_flight = 0
        self.most_in_flight = 0
        self._lock = threading.Lock()

    def _complete(self, system, user, *, max_tokens=None, temperature=None, json_schema=None):
        if task_of(system) == "extract":
            with self._lock:
                self.in_flight += 1
                self.most_in_flight = max(self.most_in_flight, self.in_flight)
            try:
                passages = payload_of(user)["passages"]
                # Later passages answer sooner: the reverse of the order they were sent.
                time.sleep(0.02 * (len(passages) % 3) + 0.001 * (hash(user) % 7))
                if len(passages) > 1 or any(p["passage_id"] == self.poison for p in passages):
                    return LLMResponse(text="Thinking Process: no JSON here")
            finally:
                with self._lock:
                    self.in_flight -= 1
        return super()._complete(system, user, max_tokens=max_tokens, json_schema=json_schema)


def _run(service, llm, **update):
    prov = OfflineFixtureProvider(service.settings.offline_corpus)
    s = service.settings.model_copy(update={"max_llm_calls": 2000, **update})
    o = ResearchOrchestrator(s, prov, llm, service.store, sleep=lambda x: None)
    return o.execute(o.create(ResearchRequest(question=QUESTION)))


def _facts(run):
    return [(f.publication_number, f.passage_id, f.statement, f.quote) for f in run.facts]


@pytest.mark.parametrize("n", [2, 4, 8])
def test_concurrent_extract_gives_the_sequential_facts_in_the_sequential_order(
    service, completed_run, n
):
    poison = completed_run.facts[0].passage_id
    seq = _run(service, SlowAndChoky(poison), extract_concurrency=1)
    llm = SlowAndChoky(poison)
    par = _run(service, llm, extract_concurrency=n)
    assert seq.status == par.status == RunStatus.awaiting_review
    assert _facts(par) == _facts(seq)
    assert par.warnings == seq.warnings
    assert par.budget.llm_calls == seq.budget.llm_calls
    assert llm.most_in_flight > 1  # it really ran calls at the same time


def test_concurrent_extract_still_fails_when_the_server_is_down(service):
    class Down(MockLLM):
        def _complete(self, system, user, **kw):
            if task_of(system) == "extract":
                raise LLMError("cannot reach model server: refused", kind="transport")
            return super()._complete(system, user, **kw)

    run = _run(service, Down(), extract_concurrency=4)
    assert run.status == RunStatus.failed and "extract failed" in run.error


def test_speed_options_are_off_by_default():
    s = Settings(_env_file=None)
    assert s.extract_concurrency == 1
    assert s.llm_cache == "off"
    assert s.llm_early_stop == "off"
    assert s.llm_call_log is None
    llm = get_llm(s.model_copy(update={"engine_llm": "off"}), backend="openai_compatible")
    assert llm.cache is None and llm.early_stop == "off" and llm.call_log is None


# -- reply cache ---------------------------------------------------------------------------

BODY = {
    "model": "m",
    "messages": [{"role": "system", "content": "TASK: extract"}, {"role": "user", "content": "x"}],
    "temperature": 0.0,
    "max_tokens": 100,
    "stream": False,
}
IDENT = {"server_model": {"id": "m", "quantization": "Q4_K_M"}, "early_stop": "off"}


@pytest.mark.parametrize(
    "change",
    [
        lambda b, i: b["messages"][1].update(content="y"),  # document text / prompt
        lambda b, i: b["messages"][0].update(content="TASK: plan"),  # template
        lambda b, i: b.update(temperature=0.1),
        lambda b, i: b.update(max_tokens=101),
        lambda b, i: b.update(response_format={"type": "json_schema"}),  # schema
        lambda b, i: b.update(model="other"),
        lambda b, i: i["server_model"].update(quantization="Q8_0"),  # model file
        lambda b, i: i.update(early_stop="loop"),
        lambda b, i: i.update(concurrency=4),
    ],
)
def test_cache_key_changes_with_everything_that_can_change_a_reply(change):
    b, i = json.loads(json.dumps(BODY)), json.loads(json.dumps(IDENT))
    change(b, i)
    assert request_key(b, i) != request_key(BODY, IDENT)


def test_cache_key_ignores_dict_order():
    b = dict(reversed(list(BODY.items())))
    assert request_key(b, IDENT) == request_key(BODY, IDENT)


def test_cache_writes_are_atomic_under_concurrency(tmp_path):
    cache = ReplyCache(tmp_path)
    key = request_key(BODY, IDENT)
    big = "z" * 200_000

    def write(i):
        cache.put(
            key,
            CachedReply(
                text=big + str(i % 10), prompt_tokens=i, completion_tokens=1, finish_reason="stop"
            ),
        )

    threads = [threading.Thread(target=write, args=(i,)) for i in range(32)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    got = cache.get(key)
    assert got is not None and got.text.startswith(big) and len(got.text) == len(big) + 1
    assert not list(tmp_path.rglob(".tmp-*"))  # no temporary file left behind


def _ok(text, finish="stop"):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": text}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 5},
        },
    )


@respx.mock
def test_cache_hit_returns_the_stored_fresh_reply_and_never_stores_errors(tmp_path):
    respx.get("http://localhost:1234/api/v0/models/m").mock(
        return_value=httpx.Response(200, json={"id": "m", "quantization": "Q4", "state": "loaded"})
    )
    route = respx.post(f"{LM}/chat/completions").mock(
        side_effect=[httpx.Response(400, text="bad"), _ok('{"a": 1}'), _ok('{"a": 2}')]
    )
    log = tmp_path / "calls.jsonl"
    c = OpenAICompatibleClient(base_url=LM, model="m", cache_dir=tmp_path / "c", call_log=log)
    with pytest.raises(LLMError):
        c.complete("TASK: x", "u")  # an error: not stored
    fresh = c.complete("TASK: x", "u")
    hit = c.complete("TASK: x", "u")
    assert route.call_count == 2  # the third call never reached the server
    assert (hit.text, hit.prompt_tokens, hit.completion_tokens) == (
        fresh.text,
        fresh.prompt_tokens,
        fresh.completion_tokens,
    )
    assert (c.cache_hits, c.cache_misses) == (1, 2)
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert [r["cached"] for r in rows] == [False, True]
    assert rows[0]["task"] == "x" and rows[0]["finish_reason"] == "stop"
    assert rows[0]["request_sha256"] == rows[1]["request_sha256"]


@respx.mock
def test_cache_off_sends_every_request():
    route = respx.post(f"{LM}/chat/completions").mock(return_value=_ok('{"a": 1}'))
    c = OpenAICompatibleClient(base_url=LM, model="m")
    c.complete("s", "u")
    c.complete("s", "u")
    assert route.call_count == 2 and c.cache_hits == 0
    assert json.loads(route.calls[0].request.content)["stream"] is False


# -- early stop ----------------------------------------------------------------------------


def test_loop_rule_stops_a_reply_repeating_text_it_was_not_given():
    reply = '{"facts": [{"statement": "' + "the layer is formed and then " * 40
    hit = first_trigger(reply, prompt="unrelated input", mode="loop")
    assert hit is not None and hit[0] < len(reply)


def test_loop_rule_leaves_a_repetitive_quote_copied_from_the_prompt():
    claim = "wherein R1 is hydrogen, deuterium, halogen, alkyl or aryl; " * 40
    reply = '{"facts": [{"quote": "' + claim
    assert first_trigger(reply, prompt="claim 1: " + claim, mode="loop") is None
    hit = first_trigger(reply, prompt="claim 1: " + claim, mode="overcap")
    assert hit is not None and "overcap" in hit[1] and hit[0] > OVERCAP_CHARS


def test_no_rule_fires_on_ordinary_json_structure():
    item = '{"passage_id": "p%d", "category": "composition", "statement": "A %d", "quote": "q"}'
    reply = '{"facts": [' + ", ".join(item % (i, i) for i in range(300)) + "]}"
    for mode in ("loop", "overcap"):
        assert first_trigger(reply, prompt="", mode=mode) is None
    assert RunawayDetector("", "off").feed(reply) is None


def _sse(pieces, finish="stop"):
    lines = [
        "data: " + json.dumps({"choices": [{"delta": {"content": p}, "finish_reason": None}]})
        for p in pieces
    ]
    lines.append(
        "data: "
        + json.dumps(
            {
                "choices": [{"delta": {}, "finish_reason": finish}],
                "usage": {"prompt_tokens": 9, "completion_tokens": len(pieces)},
            }
        )
    )
    lines.append("data: [DONE]")
    return httpx.Response(200, text="\n\n".join(lines) + "\n\n")


@respx.mock
def test_streamed_reply_matches_the_plain_reply_when_nothing_fires():
    route = respx.post(f"{LM}/chat/completions").mock(
        return_value=_sse(["<think>", '{"a"', ": 1}"])
    )
    c = OpenAICompatibleClient(base_url=LM, model="m", early_stop="loop")
    r = c.complete("s", "u")
    assert r.text == '{"a": 1}'  # LM Studio's leading "<think>" removed, as in the plain reply
    assert (r.prompt_tokens, r.completion_tokens) == (9, 3)
    assert json.loads(route.calls[0].request.content)["stream"] is True


@respx.mock
def test_streamed_runaway_is_cut_and_rejected_like_a_truncated_reply(tmp_path):
    pieces = ['{"facts": [{"statement": "'] + ["the layer is formed and then "] * 200
    respx.post(f"{LM}/chat/completions").mock(return_value=_sse(pieces, finish="length"))
    log = tmp_path / "log.jsonl"
    c = OpenAICompatibleClient(base_url=LM, model="m", early_stop="loop", call_log=log)
    r = c.complete("s", "input text")
    assert len(r.text) < len("".join(pieces))
    row = json.loads(log.read_text())
    assert row["finish_reason"] == "early_stop" and row["early_stop"].startswith("loop")
    from patentflow.llm.base import extract_json_object

    with pytest.raises(LLMError) as cut:
        extract_json_object(r.text)
    with pytest.raises(LLMError) as full:
        extract_json_object("".join(pieces))
    assert str(cut.value) == str(full.value)  # the retry prompt is the same either way


# -- queue cap -----------------------------------------------------------------------------


def test_queue_cap_comes_from_the_slowest_measured_full_run():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "benchmarks/retrieval_round2/queue_cap.py"
    spec = importlib.util.spec_from_file_location("queue_cap", path)
    qc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(qc)
    c = qc.compute()
    measured = [s for s in c["full_runs_s"].values() if s is not None]
    assert c["slowest_full_run_s"] == max(measured)
    assert c["cap_s"] >= c["slowest_full_run_s"] * (1 + qc.MARGIN) + qc.OTHER_WORK_S
    assert c["cap_s"] % 300 == 0
