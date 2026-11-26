"""The agent workflow: the plain pipeline's task as a LangGraph graph that may try again.

Start with `run_agent` (in `graph.py`); the module text there has the picture and the rules.
Read `docs/prooflayer/AGENT.md` before saying what the agent can do, and
`docs/prooflayer/EVAL.md` section 5 for what it was measured to do against the plain pipeline.

Importing this package imports LangGraph. Nothing else in the engine does, so the plain
pipeline works without it.
"""

from prooflayer.agent.graph import (
    MAX_EXTRA_ROUNDS,
    NODES,
    build_graph,
    decide_next,
    graph_diagram,
    run_agent,
)
from prooflayer.agent.planner import (
    MAX_PLAN_QUERIES,
    PLAN_PROMPT_VERSION,
    PLAN_SYSTEM,
    REWRITE_SYSTEM,
    PlanDraft,
    Planner,
    QueryPlanner,
    RewriteDraft,
    clean_queries,
)
from prooflayer.agent.replay import ReplayError, replay, same_outcome
from prooflayer.agent.state import (
    AgentResult,
    AgentSettings,
    AgentState,
    AgentTrace,
    Batch,
    RoundRecord,
    Transition,
)

__all__ = [
    "MAX_EXTRA_ROUNDS",
    "MAX_PLAN_QUERIES",
    "NODES",
    "PLAN_PROMPT_VERSION",
    "PLAN_SYSTEM",
    "REWRITE_SYSTEM",
    "AgentResult",
    "AgentSettings",
    "AgentState",
    "AgentTrace",
    "Batch",
    "PlanDraft",
    "Planner",
    "QueryPlanner",
    "ReplayError",
    "RewriteDraft",
    "RoundRecord",
    "Transition",
    "build_graph",
    "clean_queries",
    "decide_next",
    "graph_diagram",
    "run_agent",
    "replay",
    "same_outcome",
]
