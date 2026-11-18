"""Model backends: LM Studio / OpenAI-compatible, and a deterministic mock."""

from __future__ import annotations

from patentflow.config import Settings
from patentflow.llm.base import LLMClient, LLMError

BACKENDS = ("mock", "openai_compatible", "lmstudio")


def get_llm(settings: Settings, backend: str | None = None, model: str | None = None) -> LLMClient:
    backend = (backend or settings.llm_backend).lower()
    if backend == "mock":
        from patentflow.llm.mock import MockLLM

        return MockLLM()
    if backend in ("openai_compatible", "lmstudio", "openai"):
        from patentflow.llm.openai_compat import OpenAICompatibleClient

        return OpenAICompatibleClient(
            base_url=settings.llm_base_url,
            model=model or settings.llm_model,
            api_key=settings.llm_api_key.get_secret_value(),
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
            timeout_s=settings.llm_timeout_s,
            strip_think=settings.llm_strip_thinking,
            structured_output=settings.llm_structured_output,
        )
    raise LLMError(
        f"unknown model backend {backend!r}; choose one of {', '.join(BACKENDS)}", retryable=False
    )


__all__ = ["BACKENDS", "LLMClient", "LLMError", "get_llm"]
