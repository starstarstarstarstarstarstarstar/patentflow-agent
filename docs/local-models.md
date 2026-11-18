# Local models

PatentFlow talks to any OpenAI-compatible `/v1/chat/completions` server. LM Studio is the default.

```
PATENTFLOW_LLM_BACKEND=openai_compatible
PATENTFLOW_LLM_BASE_URL=http://localhost:1234/v1
PATENTFLOW_LLM_MODEL=qwen/qwen3.5-9b
PATENTFLOW_LLM_STRIP_THINKING=true
PATENTFLOW_LLM_MAX_TOKENS=4096
PATENTFLOW_LLM_CONTEXT_LENGTH=16384
```

## Choosing a model

The model does three jobs: planning search terms, extracting facts with exact quotes, and writing
short cited summaries. Exact quoting matters most, because anything not quoted verbatim is
rejected by the verifier.

| Model id (LM Studio) | Use |
|---|---|
| `qwen/qwen3.5-9b` | default; smallest and fastest of the three |
| `qwen/qwen3.6-27b` | larger, slower; likely to quote more reliably |
| `glm-4.7-flash` | alternative fast model |

None of these has been benchmarked with PatentFlow yet. Compare them by running the same
question with each and looking at how many facts come back `supported`.

Set the context length in LM Studio to at least `PATENTFLOW_LLM_CONTEXT_LENGTH`. Extraction
batches passages to about twice that many characters.

## Reasoning models

Qwen 3.x in LM Studio writes its reasoning ("Thinking Process ...", or `<think>` blocks) into the
message content. PatentFlow removes `<think>` blocks and then parses the last JSON object in the
reply, so the reasoning does not break parsing. Give the model enough `max_tokens` for the
reasoning plus the JSON (4096 is the default).

## Optional model judge

`PATENTFLOW_USE_MODEL_JUDGE=true` asks the model to second-check facts that already passed the
deterministic checks. It can only downgrade a fact to `partial` for human review. It costs one
model call per fact.

## Mock backend

`PATENTFLOW_LLM_BACKEND=mock` (the default) uses deterministic rules. It needs no model and is
what the tests and the bundled example use. Its extraction is narrow and literal: for example it
reports a value from a background sentence, which is why the example shows a reviewer excluding it.

## Troubleshooting

- `patentflow models` fails: the LM Studio server is not running or not on port 1234.
- Many `unsupported` facts with "quote text does not occur": the model is paraphrasing instead of
  quoting. Try the larger model or lower the temperature (default 0).
- "model never produced valid ExtractOutput": raise `PATENTFLOW_LLM_MAX_TOKENS`; the reply was cut
  off mid-JSON.
