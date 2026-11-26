# ProofLayer: the agent workflow

Code: `src/prooflayer/agent/` (`graph.py`, `planner.py`, `state.py`, `replay.py`).
Tests: `tests/test_prooflayer_agent.py`. Measured against the plain pipeline:
`docs/prooflayer/EVAL.md` section 5. Why LangGraph: `docs/DECISIONS.md` entry 20.

**Read this first.** The agent is the plain pipeline's task (`docs/prooflayer/GENERATE.md`)
with a plan in front and a loop around it. It reads more passages and asks the model more
often. It does not trust the model more: the same generator drafts, the same rule checker
decides, and only a claim whose quote was found in the source is reported. "The agent kept
12 claims" means 12 claims passed the checker's rules. It does not mean 12 correct claims,
and it does not mean a complete answer.

## The graph

Drawn by LangGraph from the graph itself (`prooflayer.agent.graph_diagram()`), so the picture
cannot fall behind the code. A dotted arrow is a branch.

```mermaid
graph TD;
	__start__([start]):::first
	plan(plan)
	retrieve(retrieve)
	extract(extract)
	verify(verify)
	decide(decide)
	rewrite(rewrite)
	draft(draft)
	abstain(abstain)
	__end__([end]):::last
	__start__ --> plan;
	plan --> retrieve;
	retrieve --> extract;
	extract --> verify;
	verify --> decide;
	decide -.-> draft;
	decide -.-> rewrite;
	decide -.-> abstain;
	rewrite --> retrieve;
	draft --> __end__;
	abstain --> __end__;
```

| Node | What it does | Model calls |
| --- | --- | --- |
| `plan` | The model splits the question into at most 2 search queries. The question itself is always searched as well, first. | 1 |
| `retrieve` | Every query of the round is searched (the 8 best chunks each). A chunk read in an earlier search is skipped, so no passage is read twice. | 0 |
| `extract` | The plain pipeline's generator drafts at most 6 claims with quotes, once per query, from that query's own chunks. A query that brought nothing new is not sent to the model. | 1 per query |
| `verify` | The rule checker looks every quote up in the chunks that draft was written from. Passed claims are added to what is kept; a sentence already kept is not kept twice. | 0 |
| `decide` | Applies the rule below and writes down why. | 0 |
| `rewrite` | The model writes one new query from the question, the queries tried and the statements that failed. | 1 |
| `draft` | The answer text is joined by code from the kept claims. | 0 |
| `abstain` | No answer, with the reason. | 0 |

## The rule in `decide`

One function, `decide_next`, five numbers in, a decision and its reason out:

1. The round is **enough** when the model made at least one claim in it and every claim it
   made passed checking. Go to `draft`.
2. If not, and extra rounds are left (2 by default, `max_extra_rounds`): go to `rewrite`.
3. If not, and none are left: `draft` when at least one claim passed in any round, otherwise
   `abstain`.

This rule was written down before any model run of this step and was not changed after
looking at results.

A claim that failed is never repaired. It stays in `Answer.dropped` with the checks it
failed. A retry reads NEW passages; it does not ask the model to try the same quote again.

When it abstains, the reason is one of the plain pipeline's four: `no_evidence` (no search
found anything), `insufficient_support` (claims were made, none passed), `model_error` (the
model failed and nothing was drafted), `out_of_scope` (the model read passages and drafted
nothing).

## When the planner fails

A planner failure never fails the run.

- `plan` fails: the question alone is searched. The failure is in `Answer.warnings`.
- `rewrite` fails, or returns a query already tried: the question is searched again. Because
  the chunks already read are skipped, this reads the next best ones.
- `planner=None`: no planning call at all. With a first round that is enough, the agent then
  returns what the plain pipeline returns (a test holds this).

## The record of a run

`run_agent(...)` returns `AgentResult(answer, trace)`. The `AgentTrace` holds:

- `transitions`: one line per node that ran: step number, node, round, the node it went to
  next, seconds, a one-line summary, and the small facts behind it. `trace.render()` prints
  them.
- `rounds`: for every round, each query with the chunks it brought and the model's draft
  from them, before checking.
- `plan_reply`, `rewrite_replies`: what the planner returned (None where it failed).
- `settings`: chunks per search, extra rounds, the names of the retriever, generator,
  planner and verifier.

A real run on one benchmark question with local Qwen 3.5 9B (build step 13, a look and not a
measurement; nobody judged the answer):

```
   0  round 0  plan      -> retrieve    0.80 s  the planner wrote 2 search queries
   1  round 0  retrieve  -> extract     0.61 s  3 queries brought 24 chunks not read before
   2  round 0  extract   -> verify     14.50 s  the model was asked 3 times and drafted 12 claims
   3  round 0  verify    -> decide      0.01 s  12 claims passed, 0 failed; 12 kept so far
   4  round 0  decide    -> draft       0.00 s  draft: all 12 claims of this round passed checking
   5  round 0  draft     -> end         0.00 s  answer from 12 checked claims, support partial
```

## Replay

`prooflayer.agent.replay(trace, verifier=...)` runs a stored trace again through the same
graph with no model and no search index. The planner's queries, the chunks and the drafts
come from the record; the checker and the decide rule run for real.

- With nothing changed, the replay must take the same path and keep the same claims
  (`same_outcome(a, b) == []`). The live script checks this after every question.
- With `max_extra_rounds` lowered, it shows what a shorter run would have reported.
- If a setting sends the graph where the recording did not go, it raises `ReplayError`. It
  does not make up a model reply.

```
.venv/bin/python benchmarks/prooflayer/agent_live.py --ids pcv1-q01
.venv/bin/python benchmarks/prooflayer/agent_live.py --replay var/prooflayer/live/agent/pcv1-q01.trace.json
```

## Use

```python
from prooflayer.agent import QueryPlanner, run_agent
from prooflayer.generate import OpenAICompatibleClient, QuoteGenerator
from prooflayer.verify import RuleVerifier

client = OpenAICompatibleClient()          # PROOFLAYER_LLM_* variables, LM Studio by default
result = run_agent(
    "Which drying temperatures are disclosed?",
    retriever=retriever,                   # any engine Retriever
    generator=QuoteGenerator(client),
    verifier=RuleVerifier(),
    planner=QueryPlanner(client),
)
print(result.trace.render())
print(result.answer.text)
```

## Limits

- The retry branch needs a claim to fail. With local Qwen 3.5 9B most drafted claims pass the
  checker, so how often the branch ran in the recorded runs is counted in `EVAL.md` section 5.
  Read that before saying the loop "helps".
- "Enough" means "nothing failed", not "the question is fully answered". Nothing in the graph
  measures whether an answer is complete.
- The checker's rules agree with an expert on 47 of 72 statements
  (`docs/prooflayer/VERIFY.md`). A claim the agent keeps can still be wrong, and a claim that
  triggers a retry can be a right one the checker refused.
- More claims is not a better answer. An answer of 12 sentences from 3 model calls is longer
  than one of 6; nobody has judged which a reader prefers.
- The planner's queries and the rewrite are the model's word. Nothing checks that a query is a
  good one; a bad query costs a round.
- The trace keeps the full text of every chunk read. A trace file of one question is tens of
  kilobytes, and it holds document text: treat it like the documents.
- LangGraph's own checkpoints (stop a run, resume it, wait for a person) are NOT used. The
  record here is the engine's own `AgentTrace`.
- The planner `Protocol` lives in `prooflayer.agent.planner`, not among the engine's 11
  interfaces: only the agent uses it.
