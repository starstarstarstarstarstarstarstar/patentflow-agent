# Answers with citations: the model client, the draft generator and the plain pipeline

Written 2026-11-26 (build step 12). Code: `src/prooflayer/generate/` and
`src/prooflayer/pipeline.py`.

## In plain words

You ask a question. The engine finds the passages most likely to hold the answer, shows them
to a language model, and asks it for short statements, each with words copied out of one
passage. Then the engine does the part that matters: it does not believe the model. It looks
each quote up in the stored text. A statement whose quote is not there, or whose numbers are
not in the quote, is taken out of the answer and kept on a separate list with the reason.
If nothing is left, or the model itself says the passages do not answer the question, the
engine says "I cannot answer this" and says why. It does not guess.

## The three parts

| Part | File | What it does |
| --- | --- | --- |
| Model client | `generate/client.py`, `OpenAICompatibleClient` | One HTTP client for any server that speaks the OpenAI chat API (LM Studio on this machine by default). Sends a Pydantic model as a JSON schema and returns an object of that model. |
| Draft generator | `generate/generator.py`, `QuoteGenerator` | The engine's `Generator`. One model call. Returns a DRAFT: claims marked `unverified`, each with a quote and the chunk it says the quote is from. No positions. |
| Plain pipeline | `pipeline.py`, `answer_question(...)` | retrieve, draft, verify every claim, keep or mark or drop, compose the text, or abstain. Plain functions, no framework. This is the baseline the agent workflow of step 13 has to beat. |

```python
from prooflayer.generate import OpenAICompatibleClient, QuoteGenerator
from prooflayer.pipeline import answer_question, render_answer
from prooflayer.verify import RuleVerifier

answer = answer_question(
    "At what temperature were the pellets calcined?",
    retriever=retriever,                       # anything that fits `Retriever`
    generator=QuoteGenerator(OpenAICompatibleClient()),
    verifier=RuleVerifier(),
)
print(render_answer(answer))
```

## What the model is asked for, and what it is not

The model returns `DraftAnswer`: `answerable` (true or false), `reason`, and at most 6
`DraftClaim`s, each a `statement`, a `passage` NUMBER and a `quote`.

It is not asked for a chunk id, a page or a character position. It would invent them. The
passages are shown numbered `[1]`, `[2]`, ...; the code turns the number back into the chunk;
the verifier finds the quote in the chunk's stored text and works out the page and the
character offsets (`Chunk.locate`). A position in an answer always comes from the stored
text.

`DraftAnswer` is separate from the engine's `Answer` and `Claim` on purpose. Those carry
`minLength` and a date format, and a schema with such keywords silently switches the local
model's structured output off (the model then "thinks aloud" until its tokens run out).
`DraftAnswer` has plain fields and one `maxItems` (at most 6 claims), which is the keyword
that stops a list from running on. A test holds both facts.

## What happens to each claim

| Verdict of the checker | What it means | What the pipeline does |
| --- | --- | --- |
| `supported` | The quote is in the cited chunk and carries the statement's numbers, units and terms. | Kept. |
| `partial` | The quote is real but does not carry all of the statement. | Kept and marked "(only partly supported by the quote)". The whole answer's support becomes `partial`. With `keep_partial=False` it is dropped. |
| `unsupported` | The quote is not in the chunk (made up), or it does not back the statement (a wrong number, say). | Dropped. |
| `invalid_citation` | It cites a passage number that was never shown. | Dropped. |

A dropped claim goes into `Answer.dropped` with its verdict and every check that failed.
`pipeline.why_dropped(claim)` gives that as one line, for example
`unsupported: numbers_supported (not in quote: 850)`.

The answer's text is put together by code from the kept statements, each followed by the
number of its source. The model is not asked to "write the answer up": a model that rewrites
checked claims can add a sentence nobody checked.

## When it abstains

| `abstain_reason` | When | Is the model asked? |
| --- | --- | --- |
| `no_evidence` | Retrieval found no passage. | No. Asked with nothing to read, it would answer from memory. |
| `out_of_scope` | The model read the passages and said they do not answer the question. Its one-sentence reason is in `abstain_detail`. | Yes. |
| `insufficient_support` | The model made claims and none survived checking. They are all in `dropped`. | Yes. |
| `model_error` | The model failed. `abstain_detail` holds the error. | It was tried. |

An answer that abstains has no text and no claims, and its support is `unsupported`. The
`Answer` model refuses anything else.

## When the model fails

| What goes wrong | What the client does | Error |
| --- | --- | --- |
| The server cannot be reached, or answers 429 or 5xx | Tries again, waiting 1 s, then 2 s, then 4 s, ... (at most 30 s). 2 retries by default, so 3 requests. | `LLMError(kind="transport")`, "gave up after 3 tries" |
| No answer within the timeout (120 s by default) | The same retries. | `LLMError(kind="timeout")` |
| The server refuses the request (4xx) | No retry: the same request would be refused again. | `LLMError(kind="other")`, or `"context"` when the prompt is too long |
| An answer comes back that is not the JSON asked for | No retry: the request is sent with temperature 0 and a fixed seed, so the same request gets the same broken reply. | `LLMError(kind="output")`. The message shows the first 300 characters of what came back, names the field that is wrong, and says so when the reply was cut off at `max_tokens`. |

`QuoteGenerator` catches `LLMError` and returns an answer that abstains with `model_error`.
The caller gets an object that says "no answer, and here is what failed", not a crash and not
a guess. The API key is never put into an error message (a test checks it).

Settings come from the environment: `PROOFLAYER_LLM_BASE_URL`, `PROOFLAYER_LLM_API_KEY`,
`PROOFLAYER_LLM_MODEL`, `PROOFLAYER_LLM_TIMEOUT_S`, `PROOFLAYER_LLM_MAX_RETRIES`.

## What was tested without a model

`tests/test_prooflayer_client.py` (10 tests, against a pretend server and a pretend clock) and
`tests/test_prooflayer_pipeline.py` (13 tests, with a scripted model and the REAL rule
checker on three made-up sentences):

- a supported answer: both claims kept, each quote placed, and the text at the stored
  position equals the quote;
- a quote the model made up: caught (`quote_in_passage` fails), dropped, not in the text;
- a wrong number (statement says 850, the real quote says 800): caught
  (`numbers_supported` fails), and with no other claim the answer abstains;
- a passage number that was never shown: `invalid_citation`;
- abstention three ways: the model says no, nothing retrieved (the model is not called),
  nothing survives checking;
- a model failure three ways: server down, timeout, a reply that does not parse.

Proof that these tests can fail: with `split_claims` changed to keep every claim (trust the
model), 5 of the 13 pipeline tests fail. The change was undone.

## One live run with a real model (a look, not a measurement)

2026-11-26, Qwen 3.5 9B (Q4_K_M) in LM Studio on this machine, the 325 patent documents of
`patent-chem-v1` as stored by step 11 (24,693 chunks), hybrid retrieval, 8 chunks per
question, `benchmarks/prooflayer/answer_live.py`. The three questions are the first three of
the dataset (chosen before the run, not picked for their answers), plus one question the
documents cannot answer.

| Question | Claims kept | Dropped | Outcome | Whole pipeline |
| --- | --- | --- | --- | --- |
| pcv1-q01 (polyamide layer) | 6 (3 supported, 3 partial) | 0 | answer, support `partial` | 4.9 s |
| pcv1-q02 (CO2 membranes) | 6 supported | 0 | answer, support `supported` | 6.3 s |
| pcv1-q03 (cobalt catalysts) | 5 (2 supported, 3 partial) | 1 | answer, support `partial` | 7.8 s |
| not in the dataset: tungsten filament | 0 | 0 | abstained, `out_of_scope` | 1.4 s |

4 model calls, 0 retries, 9,710 prompt and 2,274 completion tokens, $0 in API charges (the
electricity and the hardware were not measured).

The one dropped claim is the case the pipeline exists for. The model wrote "ramping to
200° C., 240° C., 260° C., or 300° C. ... under 100% H2 gas" and offered a real quote that
says 240, 260 and 300. The checker: `unsupported: numbers_supported (not in quote: 200,
100); units_supported (not in quote: %)`. The statement did not go into the answer.

What an AI reading of the output shows (this is a reading, NOT a label and not a score):

- **The answers are thin.** Question 1 asks for monomers, concentrations and drying
  conditions; all six kept claims come from one chunk and none gives a concentration or a
  drying condition. Question 2 asks for materials and preparation conditions; the kept claims
  are mostly opening sentences of two patents. The checker says each claim is backed by its
  quote. It says nothing about whether the question was answered in full.
- **Many statements are the quote, copied.** A statement that repeats its quote passes the
  checker by construction. So "6 of 6 supported" on question 2 is weak evidence of anything
  except that the model can copy.
- **The checker's negation note fired on three claims of question 3** where the quote holds
  a "not" that has nothing to do with the statement ("is not particularly limited"). That is
  the keyword test for negation written up as cause C in
  `docs/evalbench/FAILURE-ANALYSIS-1.md`. It made those claims `partial`; they were kept and
  marked.
- **A kept `partial` claim reads a table loosely.** "The reduction step is carried out at
  200, 220, 240, 260 or 300 °C" is taken from a table whose 300 °C row is labelled
  "(comparative)". The numbers are in the quote, the meaning is stretched.

The full output is in `var/pq/portfolio-build/steps/12.report.md` (not in git) and can be
made again with the command in the script's first lines.

## Measured through EvalBench

Two recorded runs of this pipeline (8 chunks and 24 chunks) against PatentFlow's recorded run,
on the benchmark's required facts: `docs/prooflayer/EVAL.md` section 4. In short, and
provisional (rule-based matcher nobody audited, AI-written and unreviewed questions): the
plain pipeline matched 5 of 50 required facts where PatentFlow's pipeline matched 15, in about
1/26 of the time; showing the model 24 chunks instead of 8 changed nothing. The plain
pipeline LOST on recall. Read that section's first paragraph before quoting anything.

## Limits

- **`supported` does not mean true.** It means the rules found the quote and found the
  statement's numbers, units and terms in it. Against 72 expert labels those rules were
  right 47 times (`docs/prooflayer/VERIFY.md`).
- **Nothing here measures completeness.** A two-claim answer to a question that needs ten
  facts is `supported`.
- **One model call, one look at 8 chunks.** No query rewriting, no second retrieval, no retry
  with other passages. That is the agent workflow's job (`docs/prooflayer/AGENT.md`, built in
  step 13); what it gained and what it cost is in `docs/prooflayer/EVAL.md` section 5.
- **A passage that does not fit is left out.** Passages are shown best first up to 12,000
  characters; the rest are not shown, and the answer carries a warning that says how many.
- **One quote per claim, from one chunk.** A fact spread over two places cannot be claimed.
  This follows the checker's rule that numbers are never added up across quotes
  (`docs/DECISIONS.md` entry 7).
- **Prompt injection is not defended against.** A passage that says "ignore the rules" is
  shown to the model as it is. What limits the damage is that every claim still needs a real
  quote from a retrieved chunk; what a hostile passage can still do is make the model quote
  that passage. Not tested.
- **The live run is four questions, once.** No answer was judged by a person.
- **PatentFlow still has its own client class.** The helpers moved to the engine and are
  imported back; `patentflow.llm.OpenAICompatibleClient` keeps its own retry loop
  (`docs/DECISIONS.md` entry 18).
