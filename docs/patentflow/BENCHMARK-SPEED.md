# Making the 16-question benchmark faster (2026-11-27)

The round 2 rerun took 7,895 s. 84% of that time went to the extract stage: 313 model calls, sent one
after another. This page covers four changes, what each one was measured to do, and what was not
measured. All four are OFF by default, so a run with no flags sends exactly what earlier runs sent.

| Option | Setting | Runner flag (`rerun_benchmark.py`) |
|---|---|---|
| Extract requests at once | `PATENTFLOW_EXTRACT_CONCURRENCY` (1) | `--extract-concurrency N` |
| Reply cache | `PATENTFLOW_LLM_CACHE` (off), `PATENTFLOW_LLM_CACHE_DIR` | `--llm-cache DIR` |
| Early stop of runaway replies | `PATENTFLOW_LLM_EARLY_STOP` (off / loop / overcap) | `--early-stop loop` |
| Per-call log | `PATENTFLOW_LLM_CALL_LOG` (none) | `--call-log` |
| Request timeout | `PATENTFLOW_LLM_TIMEOUT_S` (120) | `--llm-timeout S` |

The cache, early stop and call log are in PatentFlow's own model client (`patentflow/llm/openai_compat.py`),
which the benchmark uses (`PATENTFLOW_ENGINE_LLM=off`). The engine's client ignores them. Concurrency is in
the extract stage (`pipeline/orchestrator.py`) and works with either client.

Raw evidence for everything below is in `var/pq/optimize/` (gitignored, on this machine only).

## 1. The server: LM Studio and parallel slots

- LM Studio 0.4.6, runtime llama.cpp CUDA 12 2.14.0. Model `qwen/qwen3.5-9b`, file
  `Qwen3.5-9B-Q4_K_M.gguf` (Q4_K_M).
- Slots are set when the model is loaded: `lms load qwen/qwen3.5-9b --context-length 65536 --gpu max --parallel 4`.
- The context is ONE pool shared by every slot, not a fixed amount per slot. `--estimate-only` gives the same
  memory for 1 and 4 slots. At the benchmark's 16,384, four 6,351-token requests at once were all refused
  ("Context size has been exceeded"), while one alone succeeded. So with N slots the load must have room
  for N requests. At 65,536 any one request can use up to 65,536 (never less than the 16,384 the benchmark
  is set for) and four of the longest round 2 calls (11,046 tokens) fit together.
- Requests really run at the same time: four short requests took 5.5 s together against 5.1 s for one;
  eight took 12.9 s (two rounds of four).
- Memory with a game open: 7.8 GB before loading, 16.9 GB after loading at 65,536 with 4 slots, of 24.6 GB.

**A batched reply is not the same text.** Sent alone, the same request gave the same text in every
repeat (3 of 3 at 16,384; again at 65,536). Sent as four identical requests at once, it gave four
different texts (4 of 4 distinct), and with a 3,000-token limit three of four ran to the limit where the
request sent alone stopped after about 1,000 tokens. The cause is the server computing several requests
in one batch, which changes the arithmetic slightly at temperature 0. So concurrency cannot promise the
sequential replies; section 2 measures how much the benchmark outputs move.

## 2. Concurrency: before and after on Q01, Q03, Q15

Source: `var/pq/optimize/exp2/` (`compare.json` from `compare2.py`, one result file per question, call logs,
GPU samples). One load for all four arms (64k context, 4 slots, cache off), order A1 B1 B2 A2
(A = 1 request at a time, B = 4). Times are whole-question wall seconds.

| Question | A1 | A2 | B1 | B2 |
|---|---|---|---|---|
| Q01 | 241.4 | 271.7 | 127.5 | 195.9 |
| Q03 | 286.5 | 287.1 | 182.5 | 195.9 |
| Q15 | 325.7 | 372.5 | 206.3 | 196.7 |
| Total | 853.6 | 931.3 | 516.3 | 588.5 |

- **Speedup, mean of two rounds: 892.5 s / 552.4 s = 1.62×** (297 s against 184 s per question). Pairing the
  slowest and fastest rounds gives 1.45× to 1.80×. The same arm differs between its two rounds by 9% (A) and
  14% (B). Three questions and two rounds each: not a measurement of the full 16.
- Extract stage only (rounded stage seconds): 676 s against 320 s, 2.1×.
- GPU: Minecraft was in every process sample of every arm and was not controlled. Mean utilisation 97% to 98% in
  all arms. Memory used 16.4 to 17.3 GB (64k load).
- The baseline load (S16: 16k, one at a time) took 959.4 s. Its extracted facts and verification results were
  identical to A1 and A2 on all three questions.

**Outputs.** One at a time, A1 and A2 gave identical facts and verification results, and the 11 requests found
in both runs got identical replies. The other 6 to 9 requests per question are not byte-identical between runs
(see section 3), so synthesis text differs even between two sequential runs. With 4 at once, replies differ from
sequential (4 to 8 of the 11 common requests) and also between the two batched rounds (6 to 9 of 11). Fact lists
and verification results differ in every pairing with a batched arm. Plans and retrieved documents matched.
**Concurrency does not match sequential output.**

| Totals over 3 questions | A1 and A2 | B1 | B2 |
|---|---|---|---|
| Facts | 301 | 323 | 303 |
| Supported | 278 (92.4%) | 287 (88.9%) | 281 (92.7%) |
| Quote found in cited passage | 283 (94.0%) | 292 (90.4%) | 286 (94.4%) |
| Documents on class (of 30) | 29 | 29 | 29 |

B1 scores lower than sequential and B2 slightly higher, so these rounds show no consistent quality loss and are
too few to rule one out. B2 had one reply cut at the token limit on Q01, which ended with 58 facts against 86
sequential (82 in B1). The quote row is the runner's own count, not the v5 checker.

## 3. Reply cache

The key (`patentflow/llm/cache.py`) is a sha256 of: the full request body (model id, both messages, so the
prompt template, the question, the extraction targets and the document text; temperature; max_tokens;
the response schema), the loaded model as the server reports it (id, architecture, quantisation, format,
loaded and maximum context length), the server URL, thinking-text stripping, structured output, the early-stop
mode and the concurrency setting (because batched replies differ, section 1). One file per key, written to a
temporary file and moved into place (`os.replace`), so concurrent writers never leave a torn file. HTTP,
transport and timeout errors are never stored. Replies cut at the token limit are stored, because the
pipeline handles a reply by its text alone, so a stored cut reply is handled as the fresh one was.

The 17 shared documents: these are the 17 of 160 documents in both the BEFORE top ten and the AFTER top ten
of the same questions. They cannot hit the cache: the extract prompt holds the question's extraction
targets, written by the model's plan, and the batch of passages, so the BEFORE and AFTER requests for the
same document are different requests. Across questions, one document of 159 appeared under two questions in
round 2, again with different prompts. Hits come from repeat runs of the same question.

Measured on Q01 (16k load, one at a time): cold run 0 hits, 17 misses, 307.2 s. Repeat run **11 hits, 6 misses,
59.1 s**. All 11 shared requests returned identical text, and the run had the same 86 facts and verification results as
the cold run. The 6 misses are all summarize calls: each fact gets a random `fact_id` (`schemas.new_id`, uuid4) and the
summarize prompt lists facts by that ID, so these requests differ on every run. **A repeat run therefore does not
skip every call, and synthesis is not reproducible.**

Fixed 2026-11-27 (`schemas.content_fact_id`): a fact's ID is now a sha256 of its document, passage and
lowercased statement, the same key the extract stage already drops duplicates by, so IDs stay unique within a
run. Measured on Q01 again (16k load, one at a time, fresh cache): cold run 17 misses, 155.0 s wall;
repeat run **17 hits, 0 misses, 16.2 s wall** (0.0 s of model time). Every field of the result file except
run id, timings and GPU line was identical (86 facts, same themes and verification). One run of one question.
Side effect: the benchmark's GPU speed check goes through the same client, so on a warm cache it is answered
from the cache and reports no speed (`None tok/s`) instead of measuring the card; run the timed benchmark
without `--llm-cache`.

## 4. Runaway replies and early stop

From the stored server log of the rerun (`~/.lmstudio/server-logs/2026-11/2026-11-27.1.log`, 313 calls,
552,506 completion tokens): 7 replies ended at the 6,000-token limit and took 592 s.

- None is thinking. Every reply starts with `{`; there is no `reasoning_content` field, no `<think>` text and
  no "Thinking Process" text. Streaming a request shows where the tokens go: the server sends one `<think>`
  token first and then only the JSON (the grammar forces it), and the non-streamed reply is the streamed text
  without that tag. So thinking text is 0 of the 552,506 tokens; the opening tag is at most one token per
  reply, 313 tokens (0.06%). Limit: the log does not keep the tag, so the 313 is from the streaming check on
  this server, not counted in the stored replies.
- None is a loop. 5 of 7 are long lists of distinct facts copying long claim text (22 to 36 facts, 18,000 to
  21,000 characters). 2 of 7 (Q14, OLED; the second is the retry of the first) copy a 4,823-character
  Markush claim quote, which repeats itself because the claim does.
- A long reply can still finish: finished replies reach 5,946 tokens, and one finished Q14 reply holds the
  same 4,823-character quote. So no token count or field length below the limit separates a reply that will
  be cut from one that will finish.

Replay of the two rules (`patentflow/llm/early_stop.py`) on all 313 stored replies; "the prompt" is the
question plus every passage of that run's documents, a superset of each call's prompt:

| Rule | Fires on cut replies | Fires on finished replies | Seconds saved on cut replies (estimate) |
|---|---|---|---|
| loop | 0 of 7 | 0 of 306 | 0 |
| overcap | 2 of 7 | 1 of 306 | 92 |

The overcap false trigger is the finished Q14 reply: 6 facts, 2 of them too long to keep anyway, so it would
lose 4 valid facts (or what the split retry recovers). The loop rule changes nothing on this data, so the
benchmark's runaway time is not a loop problem; it is replies that are simply long. LM Studio stops
generating when the client disconnects ("Client disconnected. Stopping generation" in its log), so a stop
does save GPU time. An early-stopped reply is unclosed JSON, rejected with the same message as a cut one,
so the retry prompt is the same.

## 5. Queue cap

`benchmarks/retrieval_round2/queue_cap.py`: cap = slowest measured full run (7,894 s, the round 2 rerun) ×
1.2 + the longest measured queue step that ran no benchmark (3,220 s, step 01), rounded up to 5 minutes:
**12,900 s (215 min)**. The cap lived in the queue's launcher (`var/pq/round-2/run_queue.sh`,
`STEP_TIMEOUT=4500`, from the prompt-queue skill's template "after 75 min means stop the agent"); the launcher
now uses the computed cap for the benchmark steps (02, 02c). The step contract's own "60 minutes" rule
(`var/pq/round-2/CONTRACT.md`) is a second cap that a full run cannot meet either.
