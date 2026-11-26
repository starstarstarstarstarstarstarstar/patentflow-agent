"""ProofLayer's AGENT workflow behind the EvalBench adapter interface (build step 13).

The same engine, corpus, chunks, retriever, generator and checker as
`evalbench.adapters.prooflayer:ProofLayerAdapter`. The one thing that differs is HOW a question
is answered: `prooflayer.agent.run_agent` (a LangGraph graph that plans search queries, checks
the drafted claims and may search again, at most 2 extra rounds) where the baseline calls
`prooflayer.pipeline.answer_question` (one search, one model call).

So a difference between a run of this adapter and a run of the baseline adapter, on the same
day with the same model, is a difference made by the workflow.

Run it (one line):

    PROOFLAYER_LLM_TIMEOUT_S=300 .venv/bin/python -m evalbench.cli run --dataset
    datasets/patent-chem-v1 --tier recorded --repeats 3 --quantisation Q4_K_M
    --adapter evalbench.adapters.prooflayer_agent:ProofLayerAgentAdapter --out FILE.json

Every question's trace (each step, each decision, what was retrieved and drafted) is written to
`var/evalbench/prooflayer/agent-traces/` as JSON, one file per question and repeat. A trace can
be run again without a model: `prooflayer.agent.replay`.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from evalbench.adapters.prooflayer import ANSWER_RETRIEVER, CACHE, COLLECTION, ProofLayerAdapter
from evalbench.schema import QuestionItem
from prooflayer.agent import (
    MAX_EXTRA_ROUNDS,
    MAX_PLAN_QUERIES,
    PLAN_SYSTEM,
    REWRITE_SYSTEM,
    QueryPlanner,
    run_agent,
)
from prooflayer.generate import SYSTEM_PROMPT
from prooflayer.models import Answer, SearchFilter
from prooflayer.verify import RuleVerifier

TRACES = CACHE / "agent-traces"


class ProofLayerAgentAdapter(ProofLayerAdapter):
    name = "prooflayer-agent"

    def __init__(
        self,
        *,
        max_extra_rounds: int = MAX_EXTRA_ROUNDS,
        trace_dir: Path | str | None = TRACES,
        **settings: Any,
    ) -> None:
        super().__init__(**settings)
        self._max_extra_rounds = max_extra_rounds
        # None = keep no trace files (tests). Otherwise one JSON file per question and repeat.
        self._trace_dir = Path(trace_dir) if trace_dir is not None else None
        self._times_asked: dict[str, int] = {}

    def model_facts(self) -> dict[str, str | int | float | bool | None]:
        facts = super().model_facts()
        # Three prompts shape this system's output, so the hash covers all three. A run with
        # a changed planner prompt must not look like the same experiment.
        prompts = "\n\x00\n".join([SYSTEM_PROMPT, PLAN_SYSTEM, REWRITE_SYSTEM])
        facts["prompt_hash"] = hashlib.sha256(prompts.encode("utf-8")).hexdigest()
        return facts

    def run_settings(self) -> dict[str, str | int | float | bool | None]:
        settings = super().run_settings()
        planner = QueryPlanner(self._model_client())
        settings.update(
            {
                "pipeline": "prooflayer.agent.run_agent (LangGraph: plan, retrieve, extract, "
                "verify, decide, rewrite, draft or abstain)",
                "retriever": ANSWER_RETRIEVER,
                "planner": planner.name,
                "max_plan_queries": MAX_PLAN_QUERIES,
                "max_extra_rounds": self._max_extra_rounds,
                "planner_max_tokens": planner.max_tokens,
            }
        )
        return settings

    def _answer(
        self, question: QuestionItem, client: Any, retriever: Any
    ) -> tuple[Answer, dict[str, Any], dict[str, float] | None]:
        result = run_agent(
            question.question,
            retriever=retriever,
            generator=self._generator(client),
            verifier=RuleVerifier(),
            planner=QueryPlanner(client),
            top_k=self._answer_top_k,
            where=SearchFilter(collection=COLLECTION),
            max_extra_rounds=self._max_extra_rounds,
        )
        trace = result.trace
        if self._trace_dir is not None:
            asked = self._times_asked.get(question.item_id, 0) + 1
            self._times_asked[question.item_id] = asked
            self._trace_dir.mkdir(parents=True, exist_ok=True)
            path = self._trace_dir / f"{question.item_id}.repeat{asked}.trace.json"
            path.write_text(trace.model_dump_json(indent=1), encoding="utf-8")
        # Seconds per node of the graph, added up over the rounds.
        stages: dict[str, float] = {}
        for step in trace.transitions:
            stages[step.node] = round(stages.get(step.node, 0.0) + step.elapsed_s, 3)
        details = {
            "rounds": len(trace.rounds),
            "rewrites": trace.path.count("rewrite"),
            "plan_queries": len(trace.plan_reply) if trace.plan_reply is not None else None,
            "searches": sum(len(r.batches) for r in trace.rounds),
            "ended_in": trace.path[-1],
        }
        return result.answer, details, stages
