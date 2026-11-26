"""Cost and latency: from finished spans to rows in PostgreSQL, and from rows to a table.

Three kinds of span become a row of the table `usage_spans`:

- `request`:  one HTTP request (the span `TraceMiddleware` opened);
- `job`:      one try of one background job (the span `job_trace` opened);
- `llm_call`: one call to the model (the engine's span `prooflayer.llm.call`).

`UsageExporter` is an OpenTelemetry exporter like the console one: it is handed finished
spans, and instead of printing them it writes those three kinds to the database.

WHAT A CHARGE IS, AND IS NOT. A price comes from the tracked file `prices.json` and from
nowhere else. A model that runs on the operator's own machine has no provider bill: its calls
are shown as "$0 in API charges" with the measured seconds beside them. That is never called
the total cost; the machine and its electricity are not priced. A model that is not in the
file has NO price: its calls are "unknown", never $0. The charge is worked out when the row
is written and stored with the version of the price file, so a later price change does not
rewrite history.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from pydantic import BaseModel, Field

from prooflayer import tracing
from prooflayer_cloud import telemetry
from prooflayer_cloud.db import CloudDb

log = logging.getLogger("prooflayer_cloud.usage")

DEFAULT_PRICES = Path(__file__).with_name("prices.json")
MILLION = Decimal(1_000_000)
ZERO_API = "$0 in API charges"
NO_CALL = "no model call"

GPU_SECONDS_MEANING = (
    "Seconds inside HTTP requests to the local model server, measured by the client with a "
    "wall clock and added up. It is how long the calls held the server, with any wait in the "
    "server's own queue; it is not read from the graphics card. Whether that server computes "
    "on a GPU is what the price file says, not something the service checks."
)
CHARGES_MEANING = (
    "What a model provider would bill for the tokens, from the tracked price file. Local "
    "inference has no provider bill, so it shows as $0 in API charges; hardware and "
    "electricity are not priced, so this is not the total cost. A model with no entry in the "
    "price file has no price and is shown as unknown."
)
LATENCY_MEANING = (
    "p50 is the middle value: half of the day's requests (or jobs) were faster. p95: 95 in "
    "100 were faster. With fewer than about 20 in a day, p95 is close to the slowest one."
)


class Prices:
    """The price file, read once. `charge(...)` says what one model call costs and why."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_PRICES
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.version: str = data["version"]
        self.local_hosts: frozenset[str] = frozenset(data.get("local_hosts", []))
        self.models: dict[str, dict[str, Any]] = data["models"]
        for name, entry in self.models.items():
            # Found at start-up, not at the first bill: a typing mistake in the file.
            if entry.get("where") not in ("local", "api"):
                raise ValueError(f"{self.path}: model {name!r} needs where = local or api")
            if entry["where"] == "api":
                Decimal(entry["usd_per_million_input_tokens"])
                Decimal(entry["usd_per_million_output_tokens"])

    def charge(
        self, model: str, server: str, tokens_in: int, tokens_out: int
    ) -> tuple[str, Decimal | None, str]:
        """(where, charge in USD or None, the reason in words).

        `where` is "local-gpu", "local-cpu", "api" or "unknown". The charge is `None` exactly
        when it is not known. It is `Decimal`, not `float`: money is added up over many rows,
        and binary fractions drift (0.1 + 0.2 is not 0.3 in float).
        """
        entry = self.models.get(model)
        if entry is None:
            return "unknown", None, f"no entry for model {model!r} in the price file"
        if entry["where"] == "local":
            if server not in self.local_hosts:
                return (
                    "unknown",
                    None,
                    f"model {model!r} is listed as local, but it was called at {server!r}",
                )
            device = entry.get("device", "gpu")
            return f"local-{device}", Decimal(0), f"local inference on {device}: no provider bill"
        cost = (
            Decimal(tokens_in) * Decimal(entry["usd_per_million_input_tokens"])
            + Decimal(tokens_out) * Decimal(entry["usd_per_million_output_tokens"])
        ) / MILLION
        return "api", cost, f"price file {self.version}, source {entry.get('source', 'not given')}"


class UsageExporter(SpanExporter):
    """Writes request, job and model-call spans to `usage_spans`. Never raises.

    A failure to record usage must not fail the request or the job that was measured, so a
    database error here is logged and reported to OpenTelemetry as a failed export.
    """

    def __init__(self, db: CloudDb, prices: Prices) -> None:
        self.db, self.prices = db, prices
        self.closed = False

    def row_of(self, span: ReadableSpan) -> dict[str, Any] | None:
        """The table row for one span, or None when the span is not one of the three kinds."""
        got = dict(span.attributes or {})
        start, end = span.start_time or 0, span.end_time or 0
        row: dict[str, Any] = {
            "trace_id": telemetry.hex_trace_id(span),
            "span_id": format(span.get_span_context().span_id, "016x"),
            "owner_id": got.get(telemetry.ATTR_OWNER),
            "job_id": got.get(telemetry.ATTR_JOB),
            "started_at": datetime.fromtimestamp(start / 1e9, UTC),
            "seconds": (end - start) / 1e9,
            "prices_version": self.prices.version,
        }
        if span.name == tracing.SPAN_LLM_CALL:
            model = str(got.get(tracing.ATTR_MODEL, ""))
            tokens_in = int(got.get(tracing.ATTR_TOKENS_IN, 0))
            tokens_out = int(got.get(tracing.ATTR_TOKENS_OUT, 0))
            where, cost, why = self.prices.charge(
                model, str(got.get(tracing.ATTR_SERVER, "")), tokens_in, tokens_out
            )
            return row | {
                "kind": "llm_call",
                "name": model,
                "status": str(got.get(tracing.ATTR_OUTCOME, "")),
                "model": model,
                "model_where": where,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "retries": int(got.get(tracing.ATTR_RETRIES, 0)),
                "model_seconds": float(got.get(tracing.ATTR_REQUEST_SECONDS, 0.0)),
                "api_cost_usd": cost,
                "price_note": why,
            }
        kind = got.get(telemetry.ATTR_USAGE_KIND)
        if kind == "request":
            # The health check is asked every few seconds by whatever watches the service.
            # It is traced like any request but kept out of the table: it would be most rows.
            if got.get("http.route") == "/health":
                return None
            return row | {
                "kind": "request",
                "name": span.name,
                "status": str(got.get("http.response.status_code", "")),
            }
        if kind == "job":
            return row | {
                "kind": "job",
                "name": span.name,
                "status": str(got.get(telemetry.ATTR_JOB_STATUS, "")),
            }
        return None

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        if self.closed:
            return SpanExportResult.SUCCESS
        rows = [row for row in map(self.row_of, spans) if row is not None]
        try:
            if rows:
                self.db.record_usage(rows)
        except Exception:  # noqa: BLE001  (measuring must never break what is measured)
            log.exception("usage: %s row(s) could not be written", len(rows))
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        self.closed = True

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


# ------------------------------------------------------------------- what an admin reads


def charges_in_words(
    *, model_calls: int, unpriced_calls: int, api_calls: int, api_cost_usd: Decimal | None
) -> str:
    """One day's (or one call's) charges as words that cannot be read as more than was measured.

    The order matters. "Unknown" comes before any sum: a sum that leaves calls out would look
    like the whole bill. A day with only local calls says "$0 in API charges" and nothing
    shorter: "$0" alone would read as "it cost nothing".
    """
    if model_calls == 0:
        return NO_CALL
    known = api_cost_usd if api_cost_usd is not None else Decimal(0)
    if unpriced_calls:
        rest = model_calls - unpriced_calls
        tail = f"; the other {rest}: ${known:.4f} in API charges" if rest else ""
        return (
            f"unknown: {unpriced_calls} of {model_calls} model call(s) went to a model "
            f"with no price in the price file{tail}"
        )
    if api_calls == 0:
        return ZERO_API
    return f"${known:.4f} in API charges"


def _seconds(value: float | None) -> float | None:
    """A duration to the microsecond; `None` (nothing to measure) stays `None`, never 0."""
    return None if value is None else round(value, 6)


class UsageDayOut(BaseModel):
    """One user's use on one day (UTC). `user_id` is null for requests made without signing in."""

    day: str = Field(description="The UTC date, YYYY-MM-DD")
    user_id: str | None
    email: str | None = Field(description="null: not signed in, or the account was removed")
    requests: int
    request_p50_s: float | None = Field(description="null when the day has no request")
    request_p95_s: float | None
    jobs: int = Field(description="Tries of background jobs; a job tried twice counts twice")
    job_p50_s: float | None
    job_p95_s: float | None
    model_calls: int
    tokens_in: int
    tokens_out: int
    retries: int = Field(description="Extra requests to the model server after a failed one")
    gpu_seconds: float = Field(description="See `definitions.gpu_seconds`")
    local_cpu_seconds: float
    api_charges_usd: str | None = Field(
        description="A decimal as text. null when some call has no price, or no call was made"
    )
    charges: str = Field(description="The charges in words; show these, not a bare number")


class UsageSpanOut(BaseModel):
    """One row of the table: one request, one try of a job, or one model call."""

    started_at: datetime
    kind: str
    name: str
    status: str
    user_id: str | None
    email: str | None
    seconds: float
    trace_id: str
    job_id: str | None
    model: str | None
    tokens_in: int | None
    tokens_out: int | None
    retries: int | None
    model_seconds: float | None
    charges: str | None = Field(description="Words; null for a row that is not a model call")


class UsageOut(BaseModel):
    days: int
    since: datetime
    prices_version: str
    definitions: dict[str, str]
    by_day: list[UsageDayOut]
    recent: list[UsageSpanOut]


def usage_report(db: CloudDb, prices: Prices, *, now: datetime, days: int, recent: int) -> UsageOut:
    from datetime import timedelta

    # "The last 7 days" = today and the six days before it, by the UTC calendar.
    since = (now.astimezone(UTC) - timedelta(days=days - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    by_day = []
    for row in db.admin_usage_by_day(since):
        whole = row["unpriced_calls"] == 0 and row["model_calls"] > 0
        by_day.append(
            UsageDayOut(
                day=row["day"].isoformat(),
                user_id=row["owner_id"],
                email=row["email"],
                requests=row["requests"],
                request_p50_s=_seconds(row["request_p50_s"]),
                request_p95_s=_seconds(row["request_p95_s"]),
                jobs=row["jobs"],
                job_p50_s=_seconds(row["job_p50_s"]),
                job_p95_s=_seconds(row["job_p95_s"]),
                model_calls=row["model_calls"],
                tokens_in=row["tokens_in"] or 0,
                tokens_out=row["tokens_out"] or 0,
                retries=row["retries"] or 0,
                gpu_seconds=round(row["gpu_seconds"] or 0.0, 3),
                local_cpu_seconds=round(row["local_cpu_seconds"] or 0.0, 3),
                api_charges_usd=str(row["api_cost_usd"] or Decimal(0)) if whole else None,
                charges=charges_in_words(
                    model_calls=row["model_calls"],
                    unpriced_calls=row["unpriced_calls"],
                    api_calls=row["api_calls"],
                    api_cost_usd=row["api_cost_usd"],
                ),
            )
        )
    latest = []
    for row in db.admin_usage_recent(recent):
        is_call = row["kind"] == "llm_call"
        latest.append(
            UsageSpanOut(
                started_at=row["started_at"],
                kind=row["kind"],
                name=row["name"],
                status=row["status"],
                user_id=row["owner_id"],
                email=row["email"],
                seconds=round(row["seconds"], 6),
                trace_id=row["trace_id"],
                job_id=row["job_id"],
                model=row["model"],
                tokens_in=row["tokens_in"],
                tokens_out=row["tokens_out"],
                retries=row["retries"],
                model_seconds=row["model_seconds"],
                charges=charges_in_words(
                    model_calls=1,
                    unpriced_calls=1 if row["model_where"] == "unknown" else 0,
                    api_calls=1 if row["model_where"] == "api" else 0,
                    api_cost_usd=row["api_cost_usd"],
                )
                if is_call
                else None,
            )
        )
    return UsageOut(
        days=days,
        since=since,
        prices_version=prices.version,
        definitions={
            "gpu_seconds": GPU_SECONDS_MEANING,
            "charges": CHARGES_MEANING,
            "latency": LATENCY_MEANING,
        },
        by_day=by_day,
        recent=latest,
    )
