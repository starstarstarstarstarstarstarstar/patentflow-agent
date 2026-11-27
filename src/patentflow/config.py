"""Environment-based configuration (PATENTFLOW_* variables or a .env file)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PATENTFLOW_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # data providers
    provider: str = Field(
        "offline", description="offline | uspto_bulk_xml | uspto_odp | patentsview (retired)"
    )
    bulk_xml_dir: Path = REPO_ROOT / "data/uspto_bulk"
    bulk_index_path: Path = REPO_ROOT / "var/bulk_index.sqlite3"
    offline_corpus: Path = REPO_ROOT / "data/fixtures/sodium_ion_anode_snippets.json"
    patentsview_base_url: str = "https://search.patentsview.org/api/v1"
    patentsview_api_key: SecretStr | None = None
    patentsview_requests_per_minute: int = 45
    uspto_odp_base_url: str = "https://api.uspto.gov/api/v1"
    uspto_odp_api_key: SecretStr | None = Field(
        None, validation_alias=AliasChoices("PATENTFLOW_USPTO_ODP_API_KEY", "USPTO_ODP_API_KEY")
    )
    pgpub_product: str = Field(
        "APPXML", description="ODP bulk product: APPXML (text only) | APPDT (with drawings)"
    )
    uspto_odp_requests_per_minute: int = 30
    http_timeout_s: float = 30.0
    http_max_retries: int = 3
    http_concurrency: int = 4

    # model backend
    llm_backend: str = Field("mock", description="mock | openai_compatible")
    llm_base_url: str = "http://localhost:1234/v1"
    llm_model: str = "qwen/qwen3.5-9b"
    llm_api_key: SecretStr = SecretStr("lm-studio")
    llm_temperature: float = Field(0.0, ge=0.0, le=2.0)
    llm_max_tokens: int = Field(4096, ge=64, le=32768)
    llm_timeout_s: float = 120.0
    llm_context_length: int = 16384
    llm_strip_thinking: bool = True
    llm_structured_output: bool = Field(
        True, description="Send response_format json_schema so the server constrains output to JSON"
    )
    llm_json_retries: int = 2
    # Speed options for the extract stage (2026-11-27). All off by default, so the default
    # path sends exactly what it sent before. docs/patentflow/BENCHMARK-SPEED.md has the
    # measurements that go with each.
    extract_concurrency: int = Field(
        1,
        ge=1,
        le=16,
        description="extract requests in flight at once; 1 = one after another (default). "
        "Needs a server with that many parallel slots (LM Studio: lms load --parallel N)",
    )
    llm_cache: Literal["off", "on"] = Field(
        "off",
        description="on = replies are stored under a hash of the full request and the loaded "
        "model, and an identical request is answered from the store",
    )
    llm_cache_dir: Path = REPO_ROOT / "var/cache/llm"
    llm_early_stop: Literal["off", "loop", "overcap"] = Field(
        "off",
        description="stop a streamed reply that is running away: loop = a field repeats a "
        "block not found in the prompt; overcap = loop, or a field already longer than any "
        "schema cap allows. off = no streaming, as before",
    )
    llm_call_log: Path | None = Field(
        None, description="if set, one JSON line per model call is appended to this file"
    )
    use_model_judge: bool = Field(
        False, description="Ask the model to second-check supported facts"
    )

    # research budget
    max_steps: int = Field(40, ge=7)
    max_llm_calls: int = Field(200, ge=1)
    max_documents: int = Field(25, ge=1, le=200)
    stage_max_retries: int = Field(2, ge=0, le=5)
    passages_per_document: int = 40

    # the ProofLayer engine (build step 15; docs/prooflayer/PATENTFLOW.md)
    # Both are "on" since step 15: four recorded arms matched the same 7 of 17 required facts
    # with no failed question, and the checker's verdicts are the same on 200 of 200 items
    # (docs/prooflayer/EVAL.md section 6, with what that does NOT show). "off" is the old path.
    engine_retrieval: Literal["off", "on"] = Field(
        "on",
        description="on = passages are chosen, stored and checked through the ProofLayer "
        "engine; off = PatentFlow's own code, as before step 15",
    )
    engine_llm: Literal["off", "on"] = Field(
        "on",
        description="on = model calls go through the engine's model client; off = PatentFlow's own",
    )
    engine_store_path: Path = REPO_ROOT / "var/patentflow_engine.sqlite3"

    # storage
    db_path: Path = REPO_ROOT / "var/patentflow.sqlite3"
    cache_dir: Path = REPO_ROOT / "var/cache"
    api_url: str = "http://127.0.0.1:8000"
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
