"""OpenAI-compatible chat completions client (LM Studio by default; also vLLM, Ollama, OpenAI)."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import httpx

from patentflow.llm.base import LLMClient, LLMError, LLMResponse, strip_thinking
from patentflow.llm.cache import CachedReply, ReplyCache, request_key
from patentflow.llm.early_stop import RunawayDetector
from prooflayer.generate.client import grammar_safe_schema

# `grammar_safe_schema` (the copy of a JSON schema without the keywords LM Studio's grammar
# cannot express) moved to the engine in build step 12 and is imported back above.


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
        structured_output: bool = True,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
        cache_dir: Path | None = None,
        early_stop: str = "off",
        call_log: Path | None = None,
        concurrency: int = 1,
    ):
        """`cache_dir`, `early_stop` and `call_log` are off unless given (2026-11-27).

        `concurrency` is how many requests the caller may send at once; it changes nothing
        here except the cache key, because the server batches concurrent requests and a
        batched reply is not the same text as the same request answered alone.
        """
        super().__init__()
        self.cache = ReplyCache(cache_dir) if cache_dir is not None else None
        self.early_stop = early_stop
        self.call_log = Path(call_log) if call_log is not None else None
        self.concurrency = concurrency
        self._log_lock = threading.Lock()
        self._identity: dict | None = None
        self.base_url = base_url.rstrip("/") + "/"
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.strip_think = strip_think
        self.structured_output = structured_output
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
        self,
        system: str,
        user: str,
        *,
        max_tokens: int | None,
        temperature: float | None,
        json_schema: dict | None = None,
    ) -> LLMResponse:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.max_tokens,
            "stream": False,
        }
        if json_schema is not None and self.structured_output:
            # Grammar-constrained JSON. Without it, reasoning models such as Qwen 3.5 in
            # LM Studio spend the whole token budget on "Thinking Process" text and never
            # reach the JSON answer (seen on real USPTO data, 2026-11-18).
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": grammar_safe_schema(json_schema)},
            }
        key = None
        if self.cache is not None:
            key = request_key(body, self.identity())
            hit = self.cache.get(key)
            if hit is not None:
                with self._count_lock:
                    self.cache_hits += 1
                self._log(body, key, hit, time.time(), time.time(), cached=True, stopped=None)
                return LLMResponse(hit.text, hit.prompt_tokens, hit.completion_tokens)
            with self._count_lock:
                self.cache_misses += 1
        t0 = time.time()
        if self.early_stop != "off":
            reply, stopped = self._post_streaming(body, user)
        else:
            reply, stopped = self._post(body), None
        if key is not None:
            self.cache.put(key, reply)
        self._log(body, key, reply, t0, time.time(), cached=False, stopped=stopped)
        return LLMResponse(reply.text, reply.prompt_tokens, reply.completion_tokens)

    # -- the request itself ----------------------------------------------------------------

    def _retrying(self, send):
        """Run `send()` with the transport retries; `send` returns a reply or raises."""
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                return send()
            except httpx.TransportError as e:
                last = LLMError(f"cannot reach model server: {e}", kind="transport")
            except _Retry as e:
                last = e.error
            if attempt < self.max_retries:
                time.sleep(min(2**attempt, 10))
        assert last is not None
        raise last

    def _check_status(self, status: int, text: str) -> None:
        if status >= 500 or status == 429:
            raise _Retry(LLMError(f"model server HTTP {status}", kind="transport"))
        if status >= 400:
            # LM Studio answers 400 "... greater than the context length ..." when the
            # prompt does not fit; the caller can split the input and try again.
            too_long = status == 400 and "context length" in text.lower()
            raise LLMError(
                f"model server HTTP {status}: {text[:300]}",
                retryable=False,
                kind="context" if too_long else "other",
            )

    def _post(self, body: dict) -> CachedReply:
        def send() -> CachedReply:
            r = self.client.post("chat/completions", json=body)
            self._check_status(r.status_code, r.text)
            data = r.json()
            try:
                choice = data["choices"][0]
                msg = choice["message"]
            except (KeyError, IndexError) as e:
                raise LLMError(f"unexpected response shape: {e}") from e
            text = msg.get("content") or ""
            if self.strip_think:
                text = strip_thinking(text)
            usage = data.get("usage") or {}
            return CachedReply(
                text=text,
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                finish_reason=choice.get("finish_reason"),
            )

        return self._retrying(send)

    def _post_streaming(self, body: dict, prompt: str) -> tuple[CachedReply, str | None]:
        """Stream the reply and close the connection when the detector fires.

        LM Studio stops generating when the client disconnects (checked 2026-11-27,
        docs/patentflow/BENCHMARK-SPEED.md section 4). A streamed reply starts with an
        unclosed "<think>" tag that the non-streamed reply does not have; it is removed, so
        the text is the same as the non-streamed text for the same request.
        """
        sbody = {**body, "stream": True, "stream_options": {"include_usage": True}}

        def send() -> tuple[CachedReply, str | None]:
            det = RunawayDetector(prompt, self.early_stop)
            usage: dict = {}
            finish = None
            stopped = None
            with self.client.stream("POST", "chat/completions", json=sbody) as r:
                if r.status_code >= 400:
                    r.read()
                    self._check_status(r.status_code, r.text)
                for line in r.iter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    d = json.loads(line[6:])
                    usage = d.get("usage") or usage
                    for ch in d.get("choices") or []:
                        finish = ch.get("finish_reason") or finish
                        piece = (ch.get("delta") or {}).get("content") or ""
                        if piece:
                            stopped = det.feed(piece)
                    if stopped:
                        break  # leaving the block closes the connection
            text = det.text
            if text.startswith("<think>") and "</think>" not in text:
                text = text[len("<think>") :]
            if self.strip_think:
                text = strip_thinking(text)
            if stopped:
                finish = "early_stop"
            return (
                CachedReply(
                    text=text,
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                    finish_reason=finish,
                ),
                stopped,
            )

        return self._retrying(send)

    # -- what the cache key and the call log need ------------------------------------------

    def identity(self) -> dict:
        """The loaded model as the server reports it, plus the client options that shape a reply."""
        if self._identity is None:
            server: dict = {}
            try:
                root = self.base_url.rsplit("/v1/", 1)[0]
                r = self.client.get(f"{root}/api/v0/models/{self.model}")
                if r.status_code == 200:
                    d = r.json()
                    server = {
                        k: d.get(k)
                        for k in (
                            "id",
                            "arch",
                            "quantization",
                            "compatibility_type",
                            "loaded_context_length",
                            "max_context_length",
                            "state",
                        )
                    }
            except (httpx.HTTPError, ValueError):
                server = {}
            if server.get("state") not in (None, "loaded"):
                server = {}  # the model is not loaded: no stable identity, do not pin one
            self._identity = {
                "base_url": self.base_url,
                "server_model": server or None,
                "strip_think": self.strip_think,
                "structured_output": self.structured_output,
                "early_stop": self.early_stop,
                "concurrency": self.concurrency,
            }
        return self._identity

    def _log(self, body, key, reply: CachedReply, t0, t1, *, cached, stopped) -> None:
        if self.call_log is None:
            return
        system = body["messages"][0]["content"]
        task = next((ln[5:].strip() for ln in system.splitlines() if ln.startswith("TASK:")), None)
        request_hash = hashlib.sha256(
            json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        rec = {
            "t_start": round(t0, 3),
            "t_end": round(t1, 3),
            "secs": round(t1 - t0, 3),
            "task": task,
            "request_sha256": request_hash,
            "cache_key": key,
            "cached": cached,
            "early_stop": stopped,
            "finish_reason": reply.finish_reason,
            "prompt_tokens": reply.prompt_tokens,
            "completion_tokens": reply.completion_tokens,
            "text": reply.text,
        }
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with self._log_lock:
            self.call_log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.call_log, "a", encoding="utf-8") as f:
                f.write(line)


class _Retry(Exception):
    """A server answer that is worth another try (429 or 5xx)."""

    def __init__(self, error: LLMError):
        super().__init__(str(error))
        self.error = error
