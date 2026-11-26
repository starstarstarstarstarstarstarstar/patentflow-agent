"""The one model client of the engine: any server that speaks the OpenAI chat API.

LM Studio on this machine by default; vLLM, Ollama, llama.cpp's server and OpenAI itself speak
the same protocol, so the base URL and the key decide where a request goes and no code changes.

What this file promises a caller:

- `complete(system, user, answer_model, max_tokens)` returns an OBJECT of `answer_model` (a
  Pydantic class) or raises `LLMError`. It never returns a string for the caller to parse.
- A server that is down, slow, overloaded (HTTP 429) or failing (HTTP 5xx) is tried again, with
  a longer wait before each new try ("backoff": 1 s, 2 s, 4 s, ...). The waits are there so that
  a server that is restarting is not hammered.
- Every request has a timeout. A model that never answers becomes an error, not a hang.
- A reply that is not the JSON that was asked for raises `LLMError(kind="output")` whose
  message shows the first characters of what came back. It is NOT tried again: the request is
  sent with temperature 0 and a fixed seed, so the same request gets the same broken reply
  (met in build step 03, `docs/evalbench/DEBUGGING-NOTES.md` note 18).

`LLMError`, `LLMResponse`, `strip_thinking`, `extract_json_object` and `grammar_safe_schema`
were written for PatentFlow and moved here in build step 12. `patentflow.llm.base` and
`patentflow.llm.openai_compat` import them back, so there is one copy of each.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar, runtime_checkable

import httpx
from pydantic import BaseModel, ValidationError

from prooflayer import tracing

M = TypeVar("M", bound=BaseModel)

DEFAULT_BASE_URL = "http://127.0.0.1:1234/v1"  # LM Studio's local server
DEFAULT_MODEL = "qwen/qwen3.5-9b"
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_MAX_RETRIES = 2  # so at most 3 requests for one call
LONGEST_WAIT_S = 30.0
SHOWN_REPLY_CHARS = 300


class LLMError(RuntimeError):
    """A model call failed.

    `kind` says why, so a caller can react:
    - "transport": the server could not be reached, or answered 429 or 5xx;
    - "timeout":   the server did not answer within the time limit;
    - "output":    an answer came back but it was not the JSON that was asked for;
    - "context":   the prompt did not fit the model's context window;
    - "other":     anything else (a 4xx that is the caller's mistake).
    `retryable` is False when sending the same request again cannot help.
    """

    def __init__(self, message: str, *, retryable: bool = True, kind: str = "other"):
        super().__init__(message)
        self.retryable = retryable
        self.kind = kind


@dataclass
class LLMResponse:
    """The raw text of one reply and what it cost in tokens."""

    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


_THINK_TAGS = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def strip_thinking(text: str) -> str:
    """Remove reasoning text some local models put in `content`.

    Handles <think>...</think> blocks, an unterminated <think> preamble, and plain-text
    "Thinking Process:" preambles (Qwen 3.x in LM Studio writes these even with /no_think).
    """
    text = _THINK_TAGS.sub("", text)
    if "</think>" in text.lower():
        text = re.split(r"</think>", text, flags=re.IGNORECASE)[-1]
    return text.strip()


def extract_json_object(text: str) -> dict:
    """Return the last complete top-level JSON object in `text` (answers follow reasoning)."""
    text = strip_thinking(text)
    candidates: list[str] = [m.strip() for m in _FENCE.findall(text)]
    # Scan for balanced {...} spans, respecting strings.
    depth, start, in_str, esc = 0, None, False, False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(text[start : i + 1])
    for cand in reversed(candidates):
        try:
            obj = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise LLMError("model output contained no JSON object")


# JSON-schema keywords LM Studio's grammar cannot express. Sending any of them makes it drop
# the constraint silently (Qwen 3.5 then "thinks" until max_tokens; checked 2026-11-18).
# Pydantic still enforces them when the reply is validated. `maxItems` is NOT in this list:
# the grammar can express it, and it is what stops a list from running on to max_tokens.
_UNSUPPORTED_SCHEMA_KEYS = frozenset({"maxLength", "minLength", "pattern", "format"})


def grammar_safe_schema(node: Any) -> Any:
    """Copy of a JSON schema without keywords the server's grammar cannot express."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in ("properties", "$defs") and isinstance(v, dict):
                # keys here are field/definition NAMES, not keywords: keep them all
                out[k] = {name: grammar_safe_schema(sub) for name, sub in v.items()}
            elif k not in _UNSUPPORTED_SCHEMA_KEYS:
                out[k] = grammar_safe_schema(v)
        return out
    if isinstance(node, list):
        return [grammar_safe_schema(v) for v in node]
    return node


@runtime_checkable
class ModelClient(Protocol):
    """Anything that can answer one question in the shape of a Pydantic model.

    The real client below fits, and so does a scripted stand-in in a test. It is the same shape
    as `prooflayer.verify.JudgeClient`, so one client object serves both.
    """

    model: str

    def complete(self, system: str, user: str, answer_model: type[M], max_tokens: int) -> M: ...


class OpenAICompatibleClient:
    """Talks to `{base_url}/chat/completions`.

    Settings come from the arguments, then from the environment, then from the defaults:
    `PROOFLAYER_LLM_BASE_URL`, `PROOFLAYER_LLM_API_KEY`, `PROOFLAYER_LLM_MODEL`,
    `PROOFLAYER_LLM_TIMEOUT_S`, `PROOFLAYER_LLM_MAX_RETRIES`. The key is never logged and never
    put into an error message.

    `transport` and `sleep` exist for tests: a test hands in a pretend server and a pretend
    clock, so no test needs a model or waits a real second.
    """

    name = "openai_compatible"

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        *,
        timeout_s: float | None = None,
        max_retries: int | None = None,
        backoff_s: float = 1.0,
        temperature: float = 0.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        env = os.environ
        self.base_url = (base_url or env.get("PROOFLAYER_LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip(
            "/"
        )
        self.model = model or env.get("PROOFLAYER_LLM_MODEL") or DEFAULT_MODEL
        key = api_key or env.get("PROOFLAYER_LLM_API_KEY") or "not-needed"
        self.timeout_s = float(
            timeout_s or env.get("PROOFLAYER_LLM_TIMEOUT_S") or DEFAULT_TIMEOUT_S
        )
        retries = max_retries if max_retries is not None else env.get("PROOFLAYER_LLM_MAX_RETRIES")
        self.max_retries = DEFAULT_MAX_RETRIES if retries is None else int(retries)
        if self.max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        self.backoff_s = backoff_s
        self.temperature = temperature
        self._sleep = sleep
        self._http = httpx.Client(
            timeout=self.timeout_s,
            headers={"Authorization": f"Bearer {key}", "User-Agent": "prooflayer"},
            transport=transport,
        )
        # Running totals, so a caller can say what an answer cost.
        self.calls = 0  # calls that got a reply from the server
        self.retries = 0  # extra requests made because one failed
        self.prompt_tokens = 0
        self.completion_tokens = 0
        # Seconds spent inside HTTP requests to the model server, all calls and tries added up.
        self.request_seconds = 0.0

    def close(self) -> None:
        self._http.close()

    def _wait_before_retry(self, attempt: int) -> None:
        # attempt 0 failed -> wait backoff_s; attempt 1 failed -> twice that; and so on.
        self._sleep(min(self.backoff_s * (2**attempt), LONGEST_WAIT_S))
        self.retries += 1

    def _post(self, body: dict) -> dict:
        """One request, tried again on failures that may pass. Returns the decoded reply."""
        url = f"{self.base_url}/chat/completions"
        last: LLMError | None = None
        for attempt in range(self.max_retries + 1):
            if attempt:
                self._wait_before_retry(attempt - 1)
            sent = time.perf_counter()
            try:
                response = self._http.post(url, json=body)
            except httpx.TimeoutException:
                self.request_seconds += time.perf_counter() - sent
                # Must come before TransportError: a timeout IS a transport error in httpx,
                # and the caller should be told which of the two it was.
                last = LLMError(
                    f"the model server at {self.base_url} did not answer within "
                    f"{self.timeout_s:g} s",
                    kind="timeout",
                )
                continue
            except httpx.TransportError as e:
                self.request_seconds += time.perf_counter() - sent
                last = LLMError(
                    f"cannot reach the model server at {self.base_url}: {e}", kind="transport"
                )
                continue
            self.request_seconds += time.perf_counter() - sent
            if response.status_code == 429 or response.status_code >= 500:
                last = LLMError(
                    f"the model server answered HTTP {response.status_code}: "
                    f"{response.text[:SHOWN_REPLY_CHARS]}",
                    kind="transport",
                )
                continue
            if response.is_error:
                # A 4xx is the request's fault. Sending it again cannot help.
                too_long = response.status_code == 400 and "context length" in response.text.lower()
                raise LLMError(
                    f"the model server refused the request, HTTP {response.status_code}: "
                    f"{response.text[:SHOWN_REPLY_CHARS]}",
                    retryable=False,
                    kind="context" if too_long else "other",
                )
            try:
                return response.json()
            except ValueError as e:
                raise LLMError(
                    f"the model server's reply is not JSON: {response.text[:SHOWN_REPLY_CHARS]!r}",
                    retryable=False,
                    kind="output",
                ) from e
        assert last is not None  # the loop ran at least once and did not return
        tries = self.max_retries + 1
        raise LLMError(f"{last} (gave up after {tries} tries)", kind=last.kind)

    def complete(self, system: str, user: str, answer_model: type[M], max_tokens: int = 1500) -> M:
        """Ask once and return the reply as an `answer_model` object, or raise `LLMError`.

        The call is one span (`prooflayer.llm.call`): which model, tokens in and out, how many
        retries, seconds inside the HTTP requests, and how it ended. The numbers are the
        DIFFERENCE of this client's running totals before and after, so they are this call's
        own even when the client has served other calls. Neither the prompt nor the reply is
        put on the span: they can hold a user's private document.
        """
        before = (self.prompt_tokens, self.completion_tokens, self.retries, self.request_seconds)
        with tracing.span(
            tracing.SPAN_LLM_CALL,
            **{
                tracing.ATTR_OPERATION: "chat",
                tracing.ATTR_MODEL: self.model,
                tracing.ATTR_SERVER: httpx.URL(self.base_url).host,
            },
        ) as current:
            outcome = "ok"
            try:
                return self._complete(system, user, answer_model, max_tokens)
            except LLMError as error:
                outcome = error.kind
                raise
            finally:
                current.set_attribute(tracing.ATTR_TOKENS_IN, self.prompt_tokens - before[0])
                current.set_attribute(tracing.ATTR_TOKENS_OUT, self.completion_tokens - before[1])
                current.set_attribute(tracing.ATTR_RETRIES, self.retries - before[2])
                current.set_attribute(
                    tracing.ATTR_REQUEST_SECONDS, round(self.request_seconds - before[3], 6)
                )
                current.set_attribute(tracing.ATTR_OUTCOME, outcome)

    def _complete(self, system: str, user: str, answer_model: type[M], max_tokens: int) -> M:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "seed": 0,
            "max_tokens": max_tokens,
            "stream": False,
            # Grammar-constrained JSON. Without it a reasoning model such as Qwen 3.5 spends
            # the whole token budget "thinking aloud" and never reaches the answer.
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": answer_model.__name__,
                    "strict": True,
                    "schema": grammar_safe_schema(answer_model.model_json_schema()),
                },
            },
        }
        data = self._post(body)
        try:
            choice = data["choices"][0]
            content = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise LLMError(
                f"the model server's reply has an unexpected shape: {str(data)[:SHOWN_REPLY_CHARS]}",
                retryable=False,
                kind="output",
            ) from e
        usage = data.get("usage") or {}
        self.calls += 1
        self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.completion_tokens += int(usage.get("completion_tokens") or 0)

        cut_off = choice.get("finish_reason") == "length"
        hint = (
            f" The reply was cut off at max_tokens={max_tokens}, so the JSON never closed."
            if cut_off
            else ""
        )
        shown = content[:SHOWN_REPLY_CHARS]
        try:
            return answer_model.model_validate(extract_json_object(content))
        except LLMError as e:
            raise LLMError(
                f"the model's reply holds no JSON object.{hint} It began: {shown!r}",
                retryable=False,
                kind="output",
            ) from e
        except ValidationError as e:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc']) or '(top)'}: {err['msg']}"
                for err in e.errors()[:3]
            )
            raise LLMError(
                f"the model's reply does not fit {answer_model.__name__} ({problems}).{hint} "
                f"It began: {shown!r}",
                retryable=False,
                kind="output",
            ) from e
