"""Settings of the web service, read from the environment.

Every variable starts with `PROOFLAYER_CLOUD_`, for example `PROOFLAYER_CLOUD_DATABASE_URL`.
There is no signing secret here: the tokens are random strings looked up in the database
(docs/DECISIONS.md entry 24), so the database URL is the only secret this service holds.
"""

from __future__ import annotations

import ipaddress
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Limits that are part of the published request models (they show in the OpenAPI page).
EMAIL_MAX_CHARS = 254  # the longest address the mail standards allow
PASSWORD_MIN_CHARS = 12
# argon2 reads the whole password. Without an upper limit, a megabyte-long "password" would
# make every sign-in attempt cost real processor time: a cheap way to slow the service down.
PASSWORD_MAX_CHARS = 128
QUESTION_MAX_CHARS = 1000
ASK_MAX_DOCUMENTS = 20
PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100
OFFSET_MAX = 10_000


class CloudSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PROOFLAYER_CLOUD_", extra="ignore")

    # PostgreSQL only (decision D2). No default: a service that silently starts on a
    # developer's database is worse than one that refuses to start.
    database_url: str
    host: str = "127.0.0.1"
    port: int = Field(8641, ge=1, le=65535)

    # The ONE web origin whose pages may call this API from a browser (scheme://host[:port]).
    cors_origin: str = "http://127.0.0.1:8650"
    # Send the refresh cookie only over HTTPS, and tell browsers to insist on HTTPS. Switch
    # off only for a plain-http run on this machine.
    cookie_secure: bool = True
    # The interactive /docs page loads a script from another site, which the strict content
    # policy below would block. Off unless asked for; /openapi.json is always there.
    docs_enabled: bool = False
    # Behind a proxy (the web container in deploy/compose.yaml) every caller arrives from the
    # proxy's address, so the per-address rate limits would count all of them as one person.
    # Name the proxy's address here and the server believes `X-Forwarded-For` from IT and
    # from nobody else. Empty (the default) = believed from nobody. One address only: a
    # range, a name or "*" is refused, because each could let a stranger choose the address
    # the limits count.
    trusted_proxy: str = ""

    # How long a token lives. The access token is sent with every request, so it is short;
    # the refresh token is sent to one path only and is replaced each time it is used.
    access_ttl_s: int = Field(15 * 60, ge=30, le=24 * 3600)
    refresh_ttl_s: int = Field(14 * 24 * 3600, ge=60, le=90 * 24 * 3600)

    # However often it is refreshed, a session ends this long after the sign-in (30 days).
    session_max_age_s: int = Field(30 * 24 * 3600, ge=300)

    # argon2id cost. The defaults are the library's (64 MiB, 3 passes, 4 lanes). The lower
    # bounds are the smallest setting OWASP lists (19 MiB, 2 passes): nothing weaker can be set.
    argon2_memory_kib: int = Field(65536, ge=19456)
    argon2_time_cost: int = Field(3, ge=2)
    argon2_parallelism: int = Field(4, ge=1)

    # Rate limits: how many requests one key may make inside one window.
    rate_window_s: int = Field(60, ge=1)
    signin_per_address: int = Field(20, ge=1)
    signin_per_email: int = Field(5, ge=1)
    signup_per_address: int = Field(5, ge=1)
    refresh_per_address: int = Field(30, ge=1)
    ask_per_user: int = Field(20, ge=1)
    ask_per_address: int = Field(60, ge=1)

    upload_per_user: int = Field(30, ge=1)

    # The largest JSON body accepted. An upload has its own, larger limit below.
    max_body_bytes: int = Field(64 * 1024, ge=1024)

    # ---- uploads ----
    # Where uploaded files are kept: one folder per user below this one. No route serves a
    # file from here by its path; the service has no static-file route at all.
    data_dir: Path = Path("var/prooflayer_cloud")
    # The largest file accepted. 25 MiB holds a long scanned paper (the engine's API uses the same).
    max_upload_bytes: int = Field(25 * 1024 * 1024, ge=1)
    # All files of one user together. Without it, one account could fill the disk at the
    # upload rate limit times the file limit.
    user_storage_bytes: int = Field(500 * 1024 * 1024, ge=1)

    # ---- background jobs ----
    # A job is tried this many times in all, then it is `failed` for good.
    job_max_attempts: int = Field(3, ge=1, le=20)
    # Wait before try 2, 3, 4...: base, 2 x base, 4 x base, never more than the cap.
    job_backoff_base_s: float = Field(10.0, gt=0)
    job_backoff_cap_s: float = Field(600.0, gt=0)
    # A `running` job that gave no sign of life for this long is taken for dead (its worker
    # crashed or hangs) and is queued again by the sweeper. The worker gives a sign of life
    # between the parts of a job, NOT during one: a single model call or a single parse that
    # honestly takes longer than this is taken for dead too, and its late result is discarded.
    job_stuck_after_s: float = Field(30 * 60.0, gt=0)
    # How long an idle worker sleeps before it looks at the queue again.
    worker_poll_s: float = Field(1.0, gt=0)
    worker_sweep_every_s: float = Field(30.0, gt=0)

    # ---- the model ----
    # The circuit breaker around the model client: after this many failed calls in a row the
    # model is not called for `breaker_reset_s` seconds and every job that needs it fails at
    # once with the reason, instead of each one waiting for its own timeout.
    breaker_failures: int = Field(3, ge=1)
    breaker_reset_s: float = Field(60.0, gt=0)
    # Passages shown to the model for one question.
    ask_top_k: int = Field(8, ge=1, le=24)

    # ---- the evaluation dashboard ----
    # The folder that holds EvalBench's run registry (`index.jsonl`) and one result file per
    # run (`<run id>.json`); `var/evalbench/runs` when EvalBench ran in this repository. Not
    # set: the dashboard says so in words and shows nothing. The service only READS it.
    eval_dir: Path | None = None

    # ---- tracing, cost and latency ----
    # Print every finished span as one JSON line on the error stream. On by default: with
    # nothing else configured, this is where the traces are.
    trace_console: bool = True
    # The full address of an OpenTelemetry collector for traces, for example
    # `http://127.0.0.1:4318/v1/traces`. Empty: nothing is sent. (OpenTelemetry's own
    # `OTEL_EXPORTER_OTLP_ENDPOINT` is honoured too. Langfuse is switched on by ITS two
    # variables, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`, see `telemetry.py`.)
    otlp_endpoint: str = ""
    # The price file. Not set: the tracked `prices.json` beside the code.
    prices_file: Path | None = None

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @field_validator("cors_origin")
    @classmethod
    def _one_exact_origin(cls, value: str) -> str:
        # "*" would let any web page call the API with the visitor's cookie. An origin is
        # scheme + host + optional port and nothing after it.
        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
            or "*" in value
        ):
            raise ValueError("cors_origin must be one origin such as https://app.example.org")
        return value.rstrip("/")

    @field_validator("trusted_proxy")
    @classmethod
    def _one_address(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        try:
            ipaddress.ip_address(value)
        except ValueError:
            raise ValueError(
                "trusted_proxy must be ONE IP address such as 172.31.86.10 (no range, no name, no *)"
            ) from None
        return value

    @field_validator("database_url")
    @classmethod
    def _postgres_only(cls, value: str) -> str:
        if not value.startswith("postgresql"):
            raise ValueError("database_url must be a PostgreSQL URL (postgresql+psycopg://...)")
        return value
