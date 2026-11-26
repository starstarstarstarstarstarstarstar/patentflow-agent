"""Tracing, logs, and the cost and latency table of the web service and the worker.

The database is real (PostgreSQL). The spans are read from memory (`spans` fixture). The
model server is a function that answers what the test scripted, reached through the engine's
REAL model client, so the tokens and seconds on a span come from the code that runs in
production and not from a stand-in.
"""

from __future__ import annotations

import base64
import io
import json
import logging
from decimal import Decimal

import httpx
import pytest
from cloud_fixtures import SAMPLE_ID
from cloud_jobs import CALCINED, QUESTION, Jobs, drafted
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExportResult
from opentelemetry.trace import StatusCode

from prooflayer import tracing
from prooflayer.generate import OpenAICompatibleClient
from prooflayer_cloud import telemetry
from prooflayer_cloud.telemetry import ATTR_JOB, ATTR_OWNER, JsonLogFormatter
from prooflayer_cloud.usage import Prices, UsageExporter, charges_in_words

LOCAL_MODEL = "qwen/qwen3.5-9b"  # listed in the tracked price file as local, on a GPU


def model_client(model: str, *replies, max_retries: int = 0):
    """A factory of real model clients whose "server" answers the scripted replies in order.

    A reply that is an int is that HTTP status; anything else is the model's answer, sent the
    way a model server sends it, with 1000 tokens in and 500 out on the bill.
    """
    waiting = list(replies)

    def answer(_request: httpx.Request) -> httpx.Response:
        reply = waiting.pop(0)
        if isinstance(reply, int):
            return httpx.Response(reply, text="the server is busy")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(reply)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
            },
        )

    return lambda: OpenAICompatibleClient(
        "http://127.0.0.1:9/v1",
        model=model,
        transport=httpx.MockTransport(answer),
        max_retries=max_retries,
        sleep=lambda _seconds: None,
    )


@pytest.fixture
def record_usage(cloud, spans):
    """Switch the usage table on for this test: `record_usage()` or `record_usage(price file)`."""
    made: list[UsageExporter] = []

    def start(prices_file=None) -> UsageExporter:
        exporter = UsageExporter(cloud.db, Prices(prices_file))
        spans.provider.add_span_processor(SimpleSpanProcessor(exporter))
        made.append(exporter)
        return exporter

    yield start
    for exporter in made:
        exporter.shutdown()  # the next test's spans are not written to this test's database


@pytest.fixture
def log_lines():
    """The service's log lines as the JSON objects `serve` would print."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    logger = logging.getLogger("prooflayer_cloud")
    before = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    logger.removeHandler(handler)
    logger.setLevel(before)


def upload_and_ask(cloud, jobs, client, headers) -> tuple[dict, dict]:
    uploaded = jobs.upload(client, headers).json()
    assert jobs.worker.run_once()["status"] == "done"
    asked = client.post("/v1/ask", json={"question": QUESTION}, headers=headers)
    assert asked.status_code == 202, asked.text
    assert jobs.worker.run_once() is not None
    return uploaded, asked.json()


# ------------------------------------------------------------------ one trace per request


def test_a_request_is_one_trace_and_its_id_is_in_the_header_the_error_body_and_the_log(
    cloud, spans, log_lines
):
    ada, client, headers = cloud.person("ada@example.org")
    spans.clear()
    answer = client.get(f"/v1/documents/{SAMPLE_ID}", headers=headers)
    assert answer.status_code == 404

    trace_id = answer.headers["x-trace-id"]
    assert len(trace_id) == 32 and int(trace_id, 16) > 0
    assert answer.json()["error"]["trace_id"] == trace_id

    # The span is named by the ROUTE, not by the id in the address.
    span = spans.one("GET /v1/documents/{document_id}")
    assert telemetry.hex_trace_id(span) == trace_id and span.parent is None
    got = span.attributes
    assert got["http.route"] == "/v1/documents/{document_id}"
    assert got["http.response.status_code"] == 404
    assert got[ATTR_OWNER] == ada["user_id"]
    assert got[telemetry.ATTR_REQUEST_ID] == answer.headers["x-request-id"]

    # One line per request, written from inside the span. (The lines before it belong to the
    # sign-up and the sign-in above, each with a trace id of its own.)
    line = next(one for one in log_lines() if one["message"].startswith("GET /v1/documents/"))
    assert line["logger"] == "prooflayer_cloud.access"
    assert line["trace_id"] == trace_id and len(line["span_id"]) == 16
    assert line["message"].startswith("GET /v1/documents/{document_id} -> 404 in ")
    # The audit line of the sign-up and the access line of the same request share one id.
    by_message = {one["message"].split(" ")[0]: one["trace_id"] for one in log_lines()}
    assert by_message["sign-up"] and by_message["sign-up"] != trace_id
    assert all(one["trace_id"] for one in log_lines())
    assert len({one["trace_id"] for one in log_lines()}) == 3  # sign-up, sign-in, this one


def test_two_requests_are_two_traces_and_what_a_caller_sends_is_not_followed(cloud, spans):
    # A caller may send OpenTelemetry's own headers: "continue MY trace" (`traceparent`) and
    # "carry these values along" (`baggage`). This is a public API: neither is believed.
    chosen = "4bf92f3577b34da6a3ce929d0e0e4736"
    client = cloud.client()
    spans.clear()
    first = client.get(
        "/health",
        headers={
            "traceparent": f"00-{chosen}-00f067aa0ba902b7-01",
            "baggage": f"{ATTR_OWNER}=somebody-else",
        },
    )
    second = client.get("/health")
    ids = {first.headers["x-trace-id"], second.headers["x-trace-id"]}
    assert len(ids) == 2 and chosen not in ids
    # No span hangs under the trace id the caller chose, the owner the caller wrote is on no
    # span, and each request made exactly one span (found by this test: DEBUGGING-NOTES 28).
    assert chosen not in {telemetry.hex_trace_id(s) for s in spans.all()}
    assert not any(s.attributes.get(ATTR_OWNER) for s in spans.all())
    assert [s.name for s in spans.all()] == ["GET /health", "GET /health"]


def test_an_unexpected_error_keeps_its_trace_id_in_the_body_the_header_and_the_log(
    cloud, spans, log_lines, monkeypatch
):
    def broken(*_args, **_kwargs):
        raise RuntimeError("secret detail")

    cloud.sign_up("ada@example.org")
    client, headers, _ = cloud.sign_in(
        "ada@example.org", client=cloud.client(raise_server_exceptions=False)
    )
    monkeypatch.setattr(cloud.db, "list_jobs", broken)
    spans.clear()
    answer = client.get("/v1/jobs", headers=headers)
    assert answer.status_code == 500

    trace_id = answer.headers["x-trace-id"]
    assert answer.json()["error"]["trace_id"] == trace_id
    span = spans.one("GET /v1/jobs")
    assert telemetry.hex_trace_id(span) == trace_id
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes["http.response.status_code"] == 500
    # The handler for a bug runs after the span has ended; its log line still names the trace.
    line = next(one for one in log_lines() if one["message"].startswith("unhandled error"))
    assert line["trace_id"] == trace_id and "secret detail" in line["exception"]


def test_a_body_that_is_refused_for_its_size_also_names_its_trace(cloud, spans):
    too_large = b"x" * (cloud.settings.max_body_bytes + 1)
    answer = cloud.client().post("/v1/auth/sign-in", content=too_large)
    assert answer.status_code == 413
    assert answer.json()["error"]["trace_id"] == answer.headers["x-trace-id"]


def test_a_log_line_always_has_the_trace_keys_and_they_are_empty_outside_a_trace():
    record = logging.LogRecord(
        "prooflayer_cloud", logging.INFO, "f.py", 1, "hello %s", ("you",), None
    )
    outside = json.loads(JsonLogFormatter().format(record))
    assert outside["message"] == "hello you" and outside["level"] == "INFO"
    assert outside["trace_id"] == "" and outside["span_id"] == ""
    with tracing.span("made.up") as span:
        inside = json.loads(JsonLogFormatter().format(record))
    assert inside["trace_id"] == telemetry.hex_trace_id(span)


# ---------------------------------------------------------------------- one trace per job


def test_a_job_is_one_trace_with_the_engines_spans_inside_and_the_owner_on_each(cloud, spans):
    jobs = Jobs(cloud, client_factory=model_client(LOCAL_MODEL, drafted(CALCINED)))
    try:
        ada, client, headers = cloud.person("ada@example.org")
        spans.clear()
        uploaded, asked = upload_and_ask(cloud, jobs, client, headers)
    finally:
        jobs.close()

    # ---- the ingest job: its own trace, the four stages inside it
    ingest = spans.one("job ingest")
    inside = spans.in_trace_of(ingest)
    assert ingest.parent is None
    assert {s.name for s in inside} == {
        "job ingest",
        "ingest.parse",
        "ingest.chunk",
        "ingest.save",
        "ingest.embed",
    }
    assert ingest.attributes[telemetry.ATTR_JOB_STATUS] == "done"
    assert ingest.attributes[telemetry.ATTR_JOB_ATTEMPT] == 1
    assert all(s.attributes[ATTR_OWNER] == ada["user_id"] for s in inside)

    # ---- the request that queued it is ANOTHER trace, and names the job
    upload = spans.one("POST /v1/documents")
    assert upload.context.trace_id != ingest.context.trace_id
    assert upload.attributes[ATTR_JOB] == uploaded["job_id"] == ingest.attributes[ATTR_JOB]

    # ---- the ask job: search, model call and checking, all in one trace
    ask = spans.one("job ask")
    inside = spans.in_trace_of(ask)
    names = [s.name for s in inside]
    for needed in (
        tracing.SPAN_ANSWER,
        tracing.SPAN_RETRIEVE,
        tracing.SPAN_LLM_CALL,
        tracing.SPAN_VERIFY,
    ):
        assert needed in names, names
    assert all(s.attributes[ATTR_OWNER] == ada["user_id"] for s in inside)
    assert all(s.attributes[ATTR_JOB] == asked["job_id"] for s in inside)

    call = spans.one(tracing.SPAN_LLM_CALL)
    assert call.attributes[tracing.ATTR_MODEL] == LOCAL_MODEL
    assert call.attributes[tracing.ATTR_TOKENS_IN] == 1000
    assert call.attributes[tracing.ATTR_TOKENS_OUT] == 500
    assert call.attributes[tracing.ATTR_RETRIES] == 0

    verify = spans.one(tracing.SPAN_VERIFY)
    assert verify.attributes[tracing.ATTR_CLAIMS] == 1
    assert verify.attributes["prooflayer.verdict.supported"] == 1
    retrievers = {s.attributes[tracing.ATTR_RETRIEVER] for s in spans.named(tracing.SPAN_RETRIEVE)}
    assert retrievers == {"hybrid", "keyword", "vector"}


def test_a_job_that_will_be_tried_again_is_not_an_error_but_its_model_call_is(cloud, spans):
    jobs = Jobs(cloud, client_factory=model_client(LOCAL_MODEL, 503, 503, max_retries=1))
    try:
        _, client, headers = cloud.person("ada@example.org")
        spans.clear()
        upload_and_ask(cloud, jobs, client, headers)
    finally:
        jobs.close()
    call = spans.one(tracing.SPAN_LLM_CALL)
    assert call.attributes[tracing.ATTR_OUTCOME] == "transport"
    assert call.attributes[tracing.ATTR_RETRIES] == 1
    assert call.status.status_code is StatusCode.ERROR
    ask = spans.one("job ask")
    assert ask.attributes[telemetry.ATTR_JOB_STATUS] == "queued"  # waiting for its next try
    assert ask.status.status_code is not StatusCode.ERROR


# ------------------------------------------------------------- the cost and latency table


def usage_of(cloud, email: str | None) -> dict:
    _, client, headers = cloud.admin()
    answer = client.get("/v1/admin/usage", headers=headers)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    return body, next(day for day in body["by_day"] if day["email"] == email)


def test_local_inference_is_zero_dollars_in_api_charges_with_measured_seconds(
    cloud, spans, record_usage
):
    record_usage()
    jobs = Jobs(cloud, client_factory=model_client(LOCAL_MODEL, drafted(CALCINED)))
    try:
        ada, client, headers = cloud.person("ada@example.org")
        _, asked = upload_and_ask(cloud, jobs, client, headers)
    finally:
        jobs.close()

    rows = cloud.rows("usage_spans")
    call = next(r for r in rows if r["kind"] == "llm_call")
    assert call["owner_id"] == ada["user_id"] and call["job_id"] == asked["job_id"]
    assert (call["model"], call["model_where"]) == (LOCAL_MODEL, "local-gpu")
    assert (call["tokens_in"], call["tokens_out"], call["retries"]) == (1000, 500, 0)
    assert call["api_cost_usd"] == 0 and call["model_seconds"] > 0  # measured, not assumed
    assert {r["name"] for r in rows if r["kind"] == "job"} == {"job ingest", "job ask"}

    body, day = usage_of(cloud, "ada@example.org")
    assert (day["requests"], day["jobs"], day["model_calls"]) == (2, 2, 1)  # upload, ask
    assert (day["tokens_in"], day["tokens_out"], day["retries"]) == (1000, 500, 0)
    assert day["charges"] == "$0 in API charges"
    assert Decimal(day["api_charges_usd"]) == 0
    assert day["request_p50_s"] > 0 and day["job_p95_s"] >= day["job_p50_s"] > 0
    assert "not the total cost" in body["definitions"]["charges"]
    # A request made before signing in belongs to nobody, and is counted, not dropped.
    nobody = next(d for d in body["by_day"] if d["email"] is None)
    assert nobody["requests"] >= 2 and nobody["charges"] == "no model call"
    # The latest rows carry the trace id, so a row can be looked up among the traces.
    latest = next(r for r in body["recent"] if r["kind"] == "llm_call")
    assert latest["trace_id"] == call["trace_id"] and latest["charges"] == "$0 in API charges"
    assert next(r for r in body["recent"] if r["kind"] == "request")["charges"] is None


def test_an_api_model_is_charged_from_the_price_file_to_the_cent_fraction(
    cloud, spans, record_usage, tmp_path
):
    # A MADE-UP model and price, to check the sum: 1000 tokens in at 2.00 a million plus
    # 500 out at 8.00 a million = 0.002 + 0.004 = 0.006 dollars.
    prices = tmp_path / "prices.json"
    prices.write_text(
        json.dumps(
            {
                "version": "test-1",
                "local_hosts": ["127.0.0.1"],
                "models": {
                    "made-up/priced": {
                        "where": "api",
                        "usd_per_million_input_tokens": "2.00",
                        "usd_per_million_output_tokens": "8.00",
                        "source": "made up for a test",
                    }
                },
            }
        )
    )
    record_usage(prices)
    jobs = Jobs(cloud, client_factory=model_client("made-up/priced", drafted(CALCINED)))
    try:
        _, client, headers = cloud.person("ada@example.org")
        upload_and_ask(cloud, jobs, client, headers)
    finally:
        jobs.close()
    call = next(r for r in cloud.rows("usage_spans") if r["kind"] == "llm_call")
    assert call["api_cost_usd"] == Decimal("0.006000") and call["prices_version"] == "test-1"
    _, day = usage_of(cloud, "ada@example.org")
    assert day["charges"] == "$0.0060 in API charges" and day["gpu_seconds"] == 0


def test_a_model_with_no_price_is_unknown_and_never_zero(cloud, spans, record_usage):
    record_usage()
    jobs = Jobs(cloud, client_factory=model_client("made-up/unlisted", drafted(CALCINED)))
    try:
        _, client, headers = cloud.person("ada@example.org")
        upload_and_ask(cloud, jobs, client, headers)
    finally:
        jobs.close()
    call = next(r for r in cloud.rows("usage_spans") if r["kind"] == "llm_call")
    assert call["api_cost_usd"] is None and call["model_where"] == "unknown"
    _, day = usage_of(cloud, "ada@example.org")
    assert day["api_charges_usd"] is None
    assert day["charges"].startswith("unknown: 1 of 1 model call(s)")
    assert "$0" not in day["charges"]


def test_the_words_for_charges():
    def words(calls, unpriced, api, cost):
        return charges_in_words(
            model_calls=calls, unpriced_calls=unpriced, api_calls=api, api_cost_usd=cost
        )

    assert words(0, 0, 0, None) == "no model call"
    assert words(3, 0, 0, Decimal(0)) == "$0 in API charges"
    assert words(3, 0, 2, Decimal("1.5")) == "$1.5000 in API charges"
    mixed = words(3, 1, 2, Decimal("1.5"))
    assert mixed.startswith("unknown: 1 of 3") and mixed.endswith(
        "the other 2: $1.5000 in API charges"
    )


def test_a_local_model_name_on_another_host_has_no_price():
    prices = Prices()
    assert prices.charge(LOCAL_MODEL, "127.0.0.1", 10, 10)[:2] == ("local-gpu", Decimal(0))
    where, cost, why = prices.charge(LOCAL_MODEL, "api.example.com", 10, 10)
    assert (where, cost) == ("unknown", None) and "api.example.com" in why


def test_the_same_span_delivered_twice_is_one_row_and_a_dead_database_does_not_raise(
    cloud, spans, record_usage
):
    exporter = record_usage()
    cloud.client().get("/v1/me")  # 401: a request by nobody
    cloud.client().get("/health")  # traced, but kept out of the table
    finished = [s for s in spans.all() if s.name.startswith("GET ")]
    assert exporter.export(finished) is SpanExportResult.SUCCESS  # a second delivery
    rows = cloud.rows("usage_spans")
    assert [(r["name"], r["status"], r["owner_id"]) for r in rows] == [("GET /v1/me", "401", None)]

    class Dead:
        def record_usage(self, _rows):
            raise ConnectionError("the database went away")

    broken = UsageExporter(Dead(), Prices())
    assert broken.export(finished) is SpanExportResult.FAILURE  # reported, not raised


def test_usage_is_for_admins_only(cloud):
    _, client, headers = cloud.person("ada@example.org")
    assert client.get("/v1/admin/usage", headers=headers).status_code == 403
    assert cloud.client().get("/v1/admin/usage").status_code == 401


# ------------------------------------------------------------------- where the spans go


def test_the_console_is_the_default_and_the_others_need_to_be_configured(cloud):
    plain = cloud.settings
    assert list(telemetry.exporters_for(plain, {})) == ["console"]
    assert (
        list(telemetry.exporters_for(plain.model_copy(update={"trace_console": False}), {})) == []
    )

    ours = plain.model_copy(update={"otlp_endpoint": "http://127.0.0.1:8699/v1/traces"})
    assert telemetry.exporters_for(ours, {})["otlp"]._endpoint == "http://127.0.0.1:8699/v1/traces"
    standard = telemetry.exporters_for(plain, {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://c:4318/"})
    assert standard["otlp"]._endpoint == "http://c:4318/v1/traces"


def test_langfuse_is_used_only_when_both_of_its_keys_are_set(cloud):
    one_key = {"LANGFUSE_PUBLIC_KEY": "pk-made-up"}
    assert "langfuse" not in telemetry.exporters_for(cloud.settings, one_key)

    both = {
        **one_key,
        "LANGFUSE_SECRET_KEY": "sk-made-up",
        "LANGFUSE_HOST": "http://127.0.0.1:8698/",
    }
    exporter = telemetry.exporters_for(cloud.settings, both)["langfuse"]
    assert exporter._endpoint == "http://127.0.0.1:8698/api/public/otel/v1/traces"
    login = base64.b64encode(b"pk-made-up:sk-made-up").decode()
    assert exporter._client._headers["authorization"] == f"Basic {login}"


def test_a_trace_can_be_drawn_as_text(spans):
    with tracing.span("outer", size=2), tracing.span("inner"):
        pass
    lines = [json.loads(telemetry.span_as_line(s)) for s in spans.all()]
    assert {line["kind"] for line in lines} == {"span"}
    drawn = telemetry.trace_as_text(lines).splitlines()
    assert drawn[0] == f"trace {lines[0]['trace_id']}"
    assert drawn[1].startswith("  outer  ") and drawn[1].endswith("size=2")
    assert drawn[2].startswith("    inner  ")
