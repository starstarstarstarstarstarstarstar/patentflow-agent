"""Model client interface plus robust JSON-output handling shared by every backend."""

from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """A model call failed.

    `kind` says why, so a caller can react: "output" (the reply was not usable JSON),
    "context" (the prompt did not fit the model's context window), "transport" (the server is
    down or overloaded) or "other". Only "output" and "context" are worth retrying with a
    smaller input.
    """

    def __init__(self, message: str, *, retryable: bool = True, kind: str = "other"):
        super().__init__(message)
        self.retryable = retryable
        self.kind = kind


@dataclass
class LLMResponse:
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


class LLMClient(ABC):
    name: str = "base"
    model: str = ""

    def __init__(self) -> None:
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    @abstractmethod
    def _complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int | None,
        temperature: float | None,
        json_schema: dict | None = None,
    ) -> LLMResponse: ...

    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict | None = None,
    ) -> LLMResponse:
        kwargs = {"json_schema": json_schema} if json_schema is not None else {}
        resp = self._complete(
            system, user, max_tokens=max_tokens, temperature=temperature, **kwargs
        )
        self.calls += 1
        self.prompt_tokens += resp.prompt_tokens
        self.completion_tokens += resp.completion_tokens
        return resp

    def complete_json(
        self,
        system: str,
        user: str,
        schema: type[T],
        *,
        retries: int = 2,
        max_tokens: int | None = None,
    ) -> T:
        """Call the model and validate its JSON against `schema`, retrying with the error."""
        prompt = user
        last: Exception | None = None
        for attempt in range(retries + 1):
            resp = self.complete(
                system, prompt, max_tokens=max_tokens, json_schema=schema.model_json_schema()
            )
            try:
                return schema.model_validate(extract_json_object(resp.text))
            except (LLMError, ValidationError) as e:
                last = e
                log.warning(
                    "invalid JSON from %s (attempt %d): %s", self.name, attempt + 1, str(e)[:300]
                )
                prompt = (
                    user + "\n\nYour previous reply was rejected: "
                    f"{str(e)[:500]}\nReply with ONLY one valid JSON object."
                )
        raise LLMError(f"model never produced valid {schema.__name__}: {last}", kind="output")

    def describe(self) -> dict:
        return {"backend": self.name, "model": self.model}
