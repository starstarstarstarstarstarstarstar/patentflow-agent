# PatentFlow — environment check

Run: 2026-11-17, on the local workstation. Every value below came from a command run in that session.
Nothing was installed. No API keys were used or printed. No app code is in this folder.

## Summary

| Item | Result |
|---|---|
| Python | **3.13.13** (`/usr/bin/python3`) |
| GPU | **NVIDIA GeForce RTX 4090**, 24,564 MiB total, **~18.2 GiB free** at idle (driver 580.159.03) |
| LM Studio server | **UP** at `http://localhost:1234` (`/v1/models` → 200) |
| Models loaded | **None** (`lms ps`: "No models are currently loaded"). `/v1/models` lists 28 *downloaded* models, which LM Studio loads on demand |
| `lms` CLI | **Present** at `~/.lmstudio/bin/lms` (not on `PATH`) |
| Chat test (qwen/qwen3.5-9b, Q4_K_M) | **~113 tok/s**, first token in **0.043 s**, 128 tokens in ~1.2–1.3 s wall |
| PatentsView API | **DOWN / RETIRED**: `search.patentsview.org` does not resolve (also empty from 1.1.1.1 and 8.8.8.8) |
| api.uspto.gov | Reachable: `/` → 403, `/api/v1/patent/applications/search` → 401 (needs a key, as expected) |
| ppubs.uspto.gov | Reachable: `/` → 404, `/pubwebapp/` → 200 |

## Details

### GPU (nvidia-smi)
- Idle: 5,854 MiB used / 18,224 MiB free. Other GPU users: LM Studio's node helper (386 MiB) and desktop apps.
- With the 9B model loaded at 8k context: 13,011 MiB used / 11,067 MiB free, so that model cost **~7 GiB**.
- After unloading: 5,677 MiB used / 18,402 MiB free.

### LM Studio models
- `/api/v0/models` reports each model's `state`. None were `loaded` before or after the test.
- Downloaded models include `qwen/qwen3.6-27b` and `qwen/qwen3.5-9b`, both Q4_K_M with `max_context_length` 262,144, plus `text-embedding-nomic-embed-text-v1.5` (useful for retrieval), `zai-org/glm-4.7-flash` and others.
- The context length that applies is the one **chosen when a model is loaded** (`loaded_context_length`), not the maximum. The test loaded at 8,192.
- At ~18 GiB free, a 27B Q4 model with a long context may not fit beside other GPU work. This is untested. Load it with an explicit `--context-length` and measure before relying on it.

### Chat completion test
- Loaded temporarily with `lms load qwen/qwen3.5-9b --context-length 8192 --gpu max` (7.82 s), then **unloaded** so the machine was left as found.
- `/v1/chat/completions`, 25 prompt tokens, `max_tokens` 128: 1.34 s and 1.21 s wall. The server stopped at max tokens (~100 tok/s end to end).
- `/api/v0/chat/completions` stats: `tokens_per_second` 113.1, `time_to_first_token` 0.043 s, `generation_time` 0.557 s for 64 tokens.
- **Gotcha:** this Qwen 3.5 model writes its reasoning ("Thinking Process: …") **into `content`**, even with a `/no_think` prefix. `reasoning_content` was empty. The app must either strip or parse thinking blocks, or turn thinking off in the model's settings. It also needs a `max_tokens` budget large enough to reach the real answer.

### Network (status codes only)
| URL | Result |
|---|---|
| `https://search.patentsview.org/api/v1/patent/` | `000`, curl error 6 "Could not resolve host". No DNS record locally or on public resolvers |
| `https://patentsview.org/` | `301` → `https://data.uspto.gov/support/transition-guide/patentsview` |
| `https://api.uspto.gov` | `403` |
| `https://api.uspto.gov/api/v1/patent/applications/search` | `401` (key required) |
| `https://ppubs.uspto.gov` | `404` at root |
| `https://ppubs.uspto.gov/pubwebapp/` | `200` |

**Implication:** the PatentsView Search API at that hostname is gone. Its own site points to a USPTO transition guide on data.uspto.gov. Any app code that targets `search.patentsview.org` needs to move to the USPTO Open Data Portal (`api.uspto.gov`, key-gated) or another source. The replacement endpoints, their coverage and how to get a key have **not** been verified here. Read the transition guide before building on it.
