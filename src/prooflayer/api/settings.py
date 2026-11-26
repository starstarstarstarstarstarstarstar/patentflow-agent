"""Settings of the engine's HTTP API, read from the environment.

Every variable starts with `PROOFLAYER_API_`, for example `PROOFLAYER_API_MAX_UPLOAD_BYTES`.
The model server has its own variables (`PROOFLAYER_LLM_*`), read by
`prooflayer.generate.OpenAICompatibleClient`; they are not repeated here.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Limits that are part of the published request models (they show in the OpenAPI page), so
# they are constants and not settings: a client can read them once and rely on them.
QUERY_MAX_CHARS = 1000  # a search query or a question
SEARCH_MAX_TOP_K = 50
SEARCH_MAX_OFFSET = 150  # top_k + offset stays within the engine's own limit of 200
ASK_MAX_TOP_K = 24  # passages shown to the model per query; more does not fit its context
PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100


class ApiSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PROOFLAYER_API_", extra="ignore")

    # Where the SQLite file and the agent traces are kept.
    data_dir: Path = Path("var/prooflayer/api")
    # Set to a PostgreSQL URL to use PostgreSQL instead of the SQLite file in `data_dir`.
    database_url: str | None = None
    # The largest upload accepted, in bytes. 25 MB holds a long scanned paper.
    max_upload_bytes: int = Field(25 * 1024 * 1024, ge=1)
    # `POST /v1/documents/register` reads a file that is already on this machine. It only
    # reads below this folder, and it is switched off while this is not set.
    register_root: Path | None = None
    # Loopback only by default: there is no sign-in in this API (the web service adds it).
    host: str = "127.0.0.1"
    port: int = Field(8640, ge=1, le=65535)

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "store.sqlite3"

    @property
    def trace_dir(self) -> Path:
        return self.data_dir / "traces"
