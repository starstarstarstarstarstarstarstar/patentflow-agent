"""Generation: asking a language model, and drafting answers whose every claim has a quote.

- `client.py`: `OpenAICompatibleClient`, the one model client of the engine (retries with
  backoff, a timeout, a clear error for a reply that does not parse), and the helpers PatentFlow
  imports back (`LLMError`, `strip_thinking`, `extract_json_object`, `grammar_safe_schema`).
- `generator.py`: `QuoteGenerator`, the engine's `Generator`. It returns a DRAFT: unverified
  claims with quotes. `prooflayer.pipeline.answer_question` checks them.

Read `docs/prooflayer/GENERATE.md` for what was run and what was not.
"""

from prooflayer.generate.client import (
    LLMError,
    LLMResponse,
    ModelClient,
    OpenAICompatibleClient,
    extract_json_object,
    grammar_safe_schema,
    strip_thinking,
)
from prooflayer.generate.generator import (
    DEFAULT_CONTEXT_CHARS,
    MAX_CLAIMS,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    DraftAnswer,
    DraftClaim,
    QuoteGenerator,
    passages_that_fit,
    user_prompt,
)

__all__ = [
    "DEFAULT_CONTEXT_CHARS",
    "MAX_CLAIMS",
    "PROMPT_VERSION",
    "SYSTEM_PROMPT",
    "DraftAnswer",
    "DraftClaim",
    "LLMError",
    "LLMResponse",
    "ModelClient",
    "OpenAICompatibleClient",
    "QuoteGenerator",
    "extract_json_object",
    "grammar_safe_schema",
    "passages_that_fit",
    "strip_thinking",
    "user_prompt",
]
