"""Model client interface plus robust JSON-output handling shared by every backend."""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from prooflayer.generate.client import (
    LLMError,
    LLMResponse,
    extract_json_object,
    strip_thinking,
)

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


# `LLMError`, `LLMResponse`, `strip_thinking` and `extract_json_object` were written here and
# MOVED to the engine in build step 12 (`prooflayer/generate/client.py`), so that the engine's
# own model client and this one share one copy. They are imported back under their old names:
# `from patentflow.llm.base import LLMError` still works and is the very same class, so an
# `except LLMError` here also catches an error raised by the engine's client.


class LLMClient(ABC):
    name: str = "base"
    model: str = ""

    def __init__(self) -> None:
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        # Replies answered from the reply cache (patentflow.llm.cache); they are also counted
        # in `calls` and the token totals, so a cached run reports what the run needed.
        self.cache_hits = 0
        self.cache_misses = 0
        # The extract stage may call `complete` from several threads at once
        # (PATENTFLOW_EXTRACT_CONCURRENCY); the counters are updated under this lock.
        self._count_lock = threading.Lock()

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
        with self._count_lock:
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


__all__ = [
    "LLMClient",
    "LLMError",
    "LLMResponse",
    "extract_json_object",
    "strip_thinking",
]
