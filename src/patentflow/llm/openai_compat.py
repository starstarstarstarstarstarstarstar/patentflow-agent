"""OpenAI-compatible chat completions client (LM Studio by default; also vLLM, Ollama, OpenAI)."""

from __future__ import annotations

import time

import httpx

from patentflow.llm.base import LLMClient, LLMError, LLMResponse, strip_thinking


class OpenAICompatibleClient(LLMClient):
    name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "lm-studio",
        temperature: float = 0.0,
        max_tokens: int = 4096,
        timeout_s: float = 120.0,
        strip_think: bool = True,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
    ):
        super().__init__()
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.strip_think = strip_think
        self.max_retries = max_retries
        self.client = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            timeout=timeout_s,
            headers={"Authorization": f"Bearer {api_key}"},
            transport=transport,
        )

    def list_models(self) -> list[str]:
        r = self.client.get("models")
        r.raise_for_status()
        return [m.get("id", "") for m in r.json().get("data", [])]

    def _complete(
        self, system: str, user: str, *, max_tokens: int | None, temperature: float | None
    ) -> LLMResponse:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.max_tokens,
            "stream": False,
        }
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                r = self.client.post("chat/completions", json=body)
            except httpx.TransportError as e:
                last = LLMError(f"cannot reach model server: {e}")
            else:
                if r.status_code >= 500 or r.status_code == 429:
                    last = LLMError(f"model server HTTP {r.status_code}")
                elif r.is_error:
                    raise LLMError(
                        f"model server HTTP {r.status_code}: {r.text[:300]}", retryable=False
                    )
                else:
                    data = r.json()
                    try:
                        msg = data["choices"][0]["message"]
                    except (KeyError, IndexError) as e:
                        raise LLMError(f"unexpected response shape: {e}") from e
                    text = msg.get("content") or ""
                    if self.strip_think:
                        text = strip_thinking(text)
                    usage = data.get("usage") or {}
                    return LLMResponse(
                        text=text,
                        prompt_tokens=int(usage.get("prompt_tokens") or 0),
                        completion_tokens=int(usage.get("completion_tokens") or 0),
                    )
            if attempt < self.max_retries:
                time.sleep(min(2**attempt, 10))
        assert last is not None
        raise last
