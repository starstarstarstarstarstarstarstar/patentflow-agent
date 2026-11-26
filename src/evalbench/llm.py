"""One small client for a model served over the OpenAI-compatible HTTP API.

EvalBench must not import the system it grades, so it cannot borrow PatentFlow's client. This
one does a single thing: send a system text and a user text, demand an answer that fits a
Pydantic model, and hand back that model. Where the server lives comes from the environment:

    EVALBENCH_LLM_BASE_URL   default http://127.0.0.1:1234/v1  (LM Studio on this machine)
    EVALBENCH_LLM_API_KEY    default "not-needed"              (local servers ignore it)
    EVALBENCH_LLM_MODEL      default qwen/qwen3.5-9b
    EVALBENCH_LLM_TIMEOUT_S  default 300

Tests never use this class. They pass a scripted fake with the same `complete` method, so no
test needs a model, a key or a graphics card.
"""

from __future__ import annotations

import os
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

M = TypeVar("M", bound=BaseModel)

DEFAULT_BASE_URL = "http://127.0.0.1:1234/v1"
DEFAULT_MODEL = "qwen/qwen3.5-9b"


BANNED_SCHEMA_KEYS = ("maxLength", "pattern")


def schema_keys(node: object) -> set[str]:
    """Every key used anywhere in a JSON schema.

    WHY keys and not a text search: a class's description is part of its schema, and a
    description may well MENTION the word "pattern" without the schema using it.
    """
    if isinstance(node, dict):
        found = set(node)
        for value in node.values():
            found |= schema_keys(value)
        return found
    if isinstance(node, list):
        return set().union(*(schema_keys(value) for value in node)) if node else set()
    return set()


class LLMError(RuntimeError):
    """The model server gave no usable answer. The message says what came back."""


class ChatClient(Protocol):
    """Anything that can answer one question in the shape of a Pydantic model."""

    model: str

    def complete(self, system: str, user: str, answer_model: type[M], max_tokens: int) -> M: ...


def answer_schema(answer_model: type[BaseModel]) -> dict:
    """The JSON schema sent to the server.

    WHY this check exists: with Qwen in LM Studio, a schema that holds `maxLength` or `pattern`
    silently switches structured output off, and the model then "thinks aloud" until it runs
    out of tokens. Refusing such a schema here turns a silent failure into a loud one.
    """
    schema = answer_model.model_json_schema()
    for banned in BANNED_SCHEMA_KEYS:
        if banned in schema_keys(schema):
            raise LLMError(
                f"the answer schema of {answer_model.__name__} holds '{banned}'; local Qwen "
                "ignores the whole schema when it does"
            )
    return schema


class OpenAICompatibleClient:
    """Talks to `{base_url}/chat/completions`. One instance can be shared between threads."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout_s: float | None = None,
    ) -> None:
        env = os.environ
        self.base_url = (base_url or env.get("EVALBENCH_LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip(
            "/"
        )
        self.model = model or env.get("EVALBENCH_LLM_MODEL") or DEFAULT_MODEL
        key = api_key or env.get("EVALBENCH_LLM_API_KEY") or "not-needed"
        timeout = timeout_s or float(env.get("EVALBENCH_LLM_TIMEOUT_S") or 300)
        self._http = httpx.Client(
            timeout=timeout,
            headers={"Authorization": f"Bearer {key}", "User-Agent": "evalbench"},
        )

    def complete(self, system: str, user: str, answer_model: type[M], max_tokens: int = 300) -> M:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            # Temperature 0 and a fixed seed: the same item should get the same answer twice.
            "temperature": 0,
            "seed": 0,
            "max_tokens": max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": answer_model.__name__,
                    "strict": True,
                    "schema": answer_schema(answer_model),
                },
            },
        }
        try:
            response = self._http.post(f"{self.base_url}/chat/completions", json=body)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            raise LLMError(f"no answer from {self.base_url}: {e}") from e
        try:
            return answer_model.model_validate_json(content)
        except ValidationError as e:
            # Most often the answer was cut off at max_tokens, so the JSON never closed.
            raise LLMError(
                f"the answer does not fit {answer_model.__name__}: {content[:200]!r}"
            ) from e
