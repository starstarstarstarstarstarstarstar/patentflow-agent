"""Settings of the web service, read from the environment.

Every variable starts with `PROOFLAYER_CLOUD_`, for example `PROOFLAYER_CLOUD_DATABASE_URL`.
There is no signing secret here: the tokens are random strings looked up in the database
(docs/DECISIONS.md entry 24), so the database URL is the only secret this service holds.
"""

from __future__ import annotations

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

    # How long a token lives. The access token is sent with every request, so it is short;
    # the refresh token is sent to one path only and is replaced each time it is used.
    access_ttl_s: int = Field(15 * 60, ge=30, le=24 * 3600)
    refresh_ttl_s: int = Field(14 * 24 * 3600, ge=60, le=90 * 24 * 3600)

    # A refresh token works once. A second use this soon after the first is refused without
    # ending the session (two tabs refreshing together); later than this, the session ends.
    refresh_reuse_grace_s: int = Field(10, ge=0, le=60)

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

    # The largest JSON body accepted. Uploads (step 18) get their own, larger limit.
    max_body_bytes: int = Field(64 * 1024, ge=1024)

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

    @field_validator("database_url")
    @classmethod
    def _postgres_only(cls, value: str) -> str:
        if not value.startswith("postgresql"):
            raise ValueError("database_url must be a PostgreSQL URL (postgresql+psycopg://...)")
        return value
