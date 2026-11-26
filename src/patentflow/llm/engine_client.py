"""PatentFlow's model calls, sent through the ProofLayer engine's model client.

WHY this file exists (build step 15): PatentFlow had its own HTTP client for the model
(`patentflow.llm.openai_compat`), and the engine has one too (`prooflayer.generate.client`).
Two clients means two places where a timeout, a retry or the "stop thinking aloud" fix can go
wrong. This class keeps PatentFlow's side of the bargain (the `LLMClient` interface the
pipeline is built on: `complete_json`, the call and token counters) and hands the actual
request to the engine's client.

It is chosen by the setting `PATENTFLOW_ENGINE_LLM=on`. The old client stays and is the one
used when the setting is `off`.

What is different from the old client, so nobody is surprised by a changed answer:
- the engine's client sends `"seed": 0` and `"strict": true` with every request, and names the
  schema after the Pydantic model instead of "output";
- a server error is retried with a wait that doubles (the engine's rule), not PatentFlow's.
What is the same: the schema is made safe for the local model's grammar by the same function,
and a reply that is not valid JSON for the schema is asked for again with the error message
added to the prompt (a second identical request at temperature 0 would fail identically).
"""

from __future__ import annotations

import logging
from typing import TypeVar

import httpx
from pydantic import BaseModel

from patentflow.llm.base import LLMClient, LLMError, LLMResponse
from prooflayer.generate.client import OpenAICompatibleClient as EngineClient

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class EngineLLMClient(LLMClient):
    # A different name from the old client's "openai_compatible": the name is written into
    # every run and every extracted fact, so a run says which client produced it.
    name = "prooflayer_openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "lm-studio",
        temperature: float = 0.0,
        max_tokens: int = 4096,
        timeout_s: float = 120.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
    ):
        super().__init__()
        self.model = model
        self.max_tokens = max_tokens
        self.engine = EngineClient(
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout_s=timeout_s,
            max_retries=max_retries,
            temperature=temperature,
            transport=transport,
        )

    def _sync_counters(self) -> None:
        # The engine's client counts its own calls and tokens. PatentFlow's budget reads the
        # counters on THIS object, so they are copied over after every request.
        self.calls = self.engine.calls
        self.prompt_tokens = self.engine.prompt_tokens
        self.completion_tokens = self.engine.completion_tokens

    def _complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int | None,
        temperature: float | None,
        json_schema: dict | None = None,
    ) -> LLMResponse:
        # The engine's client only answers in the shape of a Pydantic model. PatentFlow's
        # pipeline never asks for free text (every stage calls `complete_json`), so this is
        # said plainly instead of being half built.
        raise LLMError(
            "the engine's model client answers only in a JSON shape; call complete_json, "
            "or set PATENTFLOW_ENGINE_LLM=off for free text",
            retryable=False,
        )

    def complete_json(
        self,
        system: str,
        user: str,
        schema: type[T],
        *,
        retries: int = 2,
        max_tokens: int | None = None,
    ) -> T:
        """Ask the model through the engine and return a validated `schema` object."""
        prompt = user
        last: LLMError | None = None
        for attempt in range(retries + 1):
            try:
                return self.engine.complete(system, prompt, schema, max_tokens or self.max_tokens)
            except LLMError as e:
                # Only a bad reply is asked for again here. A server that is down, or a
                # prompt that does not fit, goes up to the caller exactly as before: the
                # extract stage splits its batch on "context", the stage loop retries the rest.
                if e.kind != "output":
                    raise
                last = e
                log.warning(
                    "invalid JSON from %s (attempt %d): %s", self.name, attempt + 1, str(e)[:300]
                )
                prompt = (
                    user + "\n\nYour previous reply was rejected: "
                    f"{str(e)[:500]}\nReply with ONLY one valid JSON object."
                )
            finally:
                self._sync_counters()
        raise LLMError(f"model never produced valid {schema.__name__}: {last}", kind="output")
