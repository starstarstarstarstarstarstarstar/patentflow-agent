"""The agent workflow: the plain pipeline's task as a LangGraph graph that may try again.

    plan -> retrieve -> extract -> verify -> decide --(every claim passed)----------> draft
                ^                              |                                        ^
                |                              +--(a claim failed, rounds left)--> rewrite
                +------------------------------------------------------------------+   |
                                               |                                       |
                                               +--(no rounds left, something kept)-----+
                                               +--(no rounds left, nothing kept)--> abstain

What each node does:

- `plan`     the model splits the question into at most 2 search queries (one model call).
- `retrieve` every query of the round is searched; a chunk read before is never read again.
- `extract`  the generator of the plain pipeline drafts claims with quotes, once per query,
             each time from that query's own chunks.
- `verify`   the rule checker looks every quote up. Passed claims are added to what is kept.
- `decide`   THE RULE, in one place (`decide_next`): a round is enough when the model made at
             least one claim in it and every claim it made passed. If not, and extra rounds are
             left (2 by default), go to `rewrite`. If not and none are left: `draft` when at
             least one claim was kept in any round, else `abstain`.
- `rewrite`  the model writes one new query from what went wrong (one model call). If that
             fails or repeats an old query, the question itself is searched again, which now
             brings the NEXT best chunks, because the ones already read are skipped.
- `draft`    the answer text is joined by code from the kept claims (`pipeline.compose_text`).
- `abstain`  no answer, with the reason.

What does NOT change against the plain pipeline (`prooflayer.pipeline.answer_question`, kept
as the baseline): the generator, its prompt, the checker, and the rule that only a claim
whose quote was found may be reported. The agent reads more and asks more. It does not trust
more. Whether that buys anything is measured in `docs/prooflayer/EVAL.md` section 5.

Every node goes through `_recorded`, which writes one `Transition` per step. Nothing in a
node has to remember to log.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from langgraph.graph import END, START, StateGraph

from prooflayer.agent.planner import Planner, clean_queries
from prooflayer.agent.state import (
    AgentResult,
    AgentSettings,
    AgentState,
    AgentTrace,
    Batch,
    RoundRecord,
    Transition,
)
from prooflayer.generate.client import LLMError
from prooflayer.ids import stable_id
from prooflayer.interfaces import Generator, Retriever, Store, Verifier
from prooflayer.models import (
    AbstainReason,
    Answer,
    Claim,
    RetrievalQuery,
    SearchFilter,
    Usage,
)
from prooflayer.pipeline import DEFAULT_TOP_K, compose_text, split_claims, verify_claims

MAX_EXTRA_ROUNDS = 2
# The most chunks one search may be asked for (`RetrievalQuery.top_k` allows 200).
SEARCH_LIMIT = 200
NODES = ("plan", "retrieve", "extract", "verify", "decide", "rewrite", "draft", "abstain")

# What a node function returns: the keys of the state it changes, one line for a person, and
# the small facts behind that line.
NodeOutput = tuple[dict[str, Any], str, dict[str, Any]]


def decide_next(
    *, made: int, failed: int, kept_so_far: int, round_number: int, max_extra_rounds: int
) -> tuple[str, str]:
    """The decision rule, as a function of five numbers, so it can be tested without a graph.

    Returns (where to go, why). `made` and `failed` count the claims of the round that just
    ran; `kept_so_far` counts the claims that passed in any round.
    """
    if made and not failed:
        return "draft", f"all {made} claims of this round passed checking"
    if not made:
        problem = "the model drafted no claim from the passages of this round"
    else:
        problem = f"{failed} of the {made} claims of this round failed checking"
    if round_number < max_extra_rounds:
        return "rewrite", problem
    used = f"{problem}, and the {max_extra_rounds} extra rounds are used up"
    if kept_so_far:
        return "draft", f"{used}; {kept_so_far} claims passed earlier and are reported"
    return "abstain", used


def _statement_key(claim: Claim) -> str:
    return " ".join(claim.statement.lower().split())


def build_graph(
    *,
    retriever: Retriever,
    generator: Generator,
    verifier: Verifier,
    planner: Planner | None = None,
    top_k: int = DEFAULT_TOP_K,
    where: SearchFilter | None = None,
    keep_partial: bool = True,
    max_extra_rounds: int = MAX_EXTRA_ROUNDS,
) -> Any:
    """The compiled graph. The parts (retriever, model, checker) are closed over by the nodes."""
    search_filter = where or SearchFilter()

    def _recorded(
        name: str, node: Callable[[AgentState], NodeOutput], next_node: str | None
    ) -> Callable[[AgentState], dict[str, Any]]:
        """Wrap a node so that running it also writes its `Transition`.

        `next_node` is fixed for every node but `decide`, whose next node is its decision.
        """

        def run(state: AgentState) -> dict[str, Any]:
            started = time.monotonic()
            update, summary, data = node(state)
            update["transitions"] = [
                Transition(
                    step=len(state.get("transitions", [])),
                    node=name,
                    round=update.get("round", state.get("round", 0)),
                    next=next_node or update["decision"],
                    summary=summary,
                    elapsed_s=max(0.0, time.monotonic() - started),
                    data=data,
                )
            ]
            return update

        return run

    def _add_usage(state: AgentState, usage: Usage | None) -> dict[str, Any]:
        if usage is None:
            return {}
        return {
            "model_calls": state.get("model_calls", 0) + usage.model_calls,
            "prompt_tokens": state.get("prompt_tokens", 0) + usage.prompt_tokens,
            "completion_tokens": state.get("completion_tokens", 0) + usage.completion_tokens,
            "model_s": state.get("model_s", 0.0) + usage.latency_s,
        }

    # ------------------------------------------------------------------ plan
    def plan(state: AgentState) -> NodeOutput:
        question = state["question"]
        update: dict[str, Any] = {}
        reply: list[str] | None = None
        note = "no planner was given: searching with the question alone"
        if planner is not None:
            try:
                reply = planner.plan(question)
                note = f"the planner wrote {len(reply)} search queries"
            except LLMError as e:
                # A failed plan is not a failed run. The question itself is still a query.
                note = f"the planner failed ({e.kind}): searching with the question alone"
                update["warnings"] = [*state.get("warnings", []), f"plan: {e.kind}: {e}"]
            update.update(_add_usage(state, planner.last_usage))
        # The question itself is always searched first. The plan adds to it; it never
        # replaces it, so the first pass reads at least what the plain pipeline reads.
        queries = [question, *clean_queries(reply or [], not_these=[question])]
        update.update(plan_reply=reply, queries=queries, tried=list(queries))
        return update, note, {"queries": queries, "planner_reply": reply}

    # ------------------------------------------------------------------ retrieve
    def retrieve(state: AgentState) -> NodeOutput:
        seen = dict(state.get("seen", {}))
        batches: list[Batch] = []
        for query in state["queries"]:
            # Ask for enough that `top_k` are left after the chunks already read are taken
            # out. That is what makes a second search for the same words useful: it reads
            # further down the list instead of reading the same passages again.
            wanted = min(SEARCH_LIMIT, top_k + len(seen))
            found = retriever.retrieve(
                RetrievalQuery(text=query, top_k=wanted, where=search_filter)
            )
            fresh = [hit for hit in found if hit.chunk.chunk_id not in seen][:top_k]
            for hit in fresh:
                seen[hit.chunk.chunk_id] = hit
            batches.append(Batch(query=query, hits=fresh))
        new = sum(len(b.hits) for b in batches)
        data = {
            "queries": [b.query for b in batches],
            "chunk_ids": [[h.chunk.chunk_id for h in b.hits] for b in batches],
        }
        summary = f"{len(batches)} queries brought {new} chunks not read before"
        return {"batches": batches, "seen": seen}, summary, data

    # ------------------------------------------------------------------ extract
    def extract(state: AgentState) -> NodeOutput:
        question = state["question"]
        update: dict[str, Any] = {}
        said_no = list(state.get("said_no", []))
        errors = list(state.get("model_errors", []))
        warnings = list(state.get("warnings", []))
        done: list[Batch] = []
        claims = 0
        running: AgentState = dict(state)  # type: ignore[assignment]
        for batch in state["batches"]:
            if not batch.hits:
                # Nothing new to read for this query: the model is not asked. Asked with no
                # passages it would answer from memory.
                done.append(batch)
                continue
            # The generator is the plain pipeline's, unchanged. For a query that is not the
            # question, the question is still shown, with the part to look at named.
            ask = question
            if batch.query != question:
                ask = f"{question}\nAnswer this part of it: {batch.query}"
            draft = generator.generate(ask, batch.hits)
            usage = _add_usage(running, draft.usage)
            running.update(usage)  # type: ignore[typeddict-item]
            update.update(usage)
            warnings.extend(draft.warnings)
            if draft.abstain_reason is AbstainReason.model_error:
                errors.append(draft.abstain_detail)
            elif draft.abstained:
                said_no.append(draft.abstain_detail)
            claims += len(draft.claims)
            done.append(batch.model_copy(update={"draft": draft}))
        update.update(batches=done, said_no=said_no, model_errors=errors, warnings=warnings)
        asked = sum(1 for b in done if b.draft is not None)
        summary = f"the model was asked {asked} times and drafted {claims} claims"
        data = {"claims_drafted": [len(b.draft.claims) if b.draft else None for b in done]}
        return update, summary, data

    # ------------------------------------------------------------------ verify
    def verify(state: AgentState) -> NodeOutput:
        kept = list(state.get("kept", []))
        dropped = list(state.get("dropped", []))
        known = {_statement_key(c) for c in kept}
        round_kept: list[Claim] = []
        round_dropped: list[Claim] = []
        repeats = 0
        verdicts: list[dict[str, str]] = []
        for batch in state["batches"]:
            if batch.draft is None or batch.draft.abstained:
                continue
            # The verifier may only look at the passages THIS draft was written from: a
            # quote "from" any other chunk is an invalid citation, as in the plain pipeline.
            chunks = {hit.chunk.chunk_id: hit.chunk for hit in batch.hits}
            checked = verify_claims(verifier, batch.draft.claims, chunks)
            passed, failed = split_claims(checked, keep_partial=keep_partial)
            round_kept += passed
            round_dropped += failed
            verdicts += [{"claim_id": c.claim_id, "verdict": c.support.value} for c in checked]
            for claim in passed:
                # The same sentence from two rounds is reported once.
                if _statement_key(claim) in known:
                    repeats += 1
                    continue
                known.add(_statement_key(claim))
                kept.append(claim)
        dropped += round_dropped
        update = {
            "round_kept": round_kept,
            "round_dropped": round_dropped,
            "kept": kept,
            "dropped": dropped,
            # The round is finished: its queries, chunks and drafts go into the record.
            "rounds": [RoundRecord(round=state.get("round", 0), batches=state["batches"])],
        }
        summary = (
            f"{len(round_kept)} claims passed, {len(round_dropped)} failed"
            + (f", {repeats} said again what was already kept" if repeats else "")
            + f"; {len(kept)} kept so far"
        )
        return update, summary, {"verdicts": verdicts, "repeats": repeats}

    # ------------------------------------------------------------------ decide
    def decide(state: AgentState) -> NodeOutput:
        made = len(state.get("round_kept", [])) + len(state.get("round_dropped", []))
        failed = len(state.get("round_dropped", []))
        decision, reason = decide_next(
            made=made,
            failed=failed,
            kept_so_far=len(state.get("kept", [])),
            round_number=state.get("round", 0),
            max_extra_rounds=max_extra_rounds,
        )
        data = {"made": made, "failed": failed, "kept_so_far": len(state.get("kept", []))}
        return {"decision": decision, "decision_reason": reason}, f"{decision}: {reason}", data

    # ------------------------------------------------------------------ rewrite
    def rewrite(state: AgentState) -> NodeOutput:
        question = state["question"]
        tried = list(state.get("tried", []))
        update: dict[str, Any] = {}
        reply: str | None = None
        note = "no planner was given"
        if planner is not None:
            try:
                answer = planner.rewrite(
                    question, tried, state.get("round_dropped", []), state["decision_reason"]
                )
                fresh = clean_queries([answer], not_these=tried)
                if fresh:
                    reply = fresh[0]
                    note = "the planner wrote a new query"
                else:
                    note = "the planner repeated a query already tried"
            except LLMError as e:
                note = f"the planner failed ({e.kind})"
                update["warnings"] = [*state.get("warnings", []), f"rewrite: {e.kind}: {e}"]
            update.update(_add_usage(state, planner.last_usage))
        if reply is None:
            # Fall back to the question. It was searched before, but the chunks read then
            # are skipped now, so this reads the next best ones.
            query = question
            note += ": searching the question again, further down the list"
        else:
            query = reply
            tried.append(query)
        update.update(
            round=state.get("round", 0) + 1,
            queries=[query],
            tried=tried,
            rewrite_replies=[*state.get("rewrite_replies", []), reply],
        )
        return update, note, {"query": query, "planner_reply": reply}

    # ------------------------------------------------------------------ the two ends
    def _shared(state: AgentState) -> dict[str, Any]:
        seen = state.get("seen", {})
        return {
            "answer_id": stable_id("ans", "agent", state["question"], *seen),
            "question": state["question"],
            "dropped": list(state.get("dropped", [])),
            "retrieved": list(seen.values()),
            "warnings": list(state.get("warnings", [])),
            "usage": Usage(
                model=getattr(getattr(generator, "client", None), "model", None),
                model_calls=state.get("model_calls", 0),
                prompt_tokens=state.get("prompt_tokens", 0),
                completion_tokens=state.get("completion_tokens", 0),
                latency_s=state.get("model_s", 0.0),
            ),
        }

    def draft(state: AgentState) -> NodeOutput:
        kept = state["kept"]
        # Written by code from the claims that passed, exactly as in the plain pipeline.
        answer = Answer.from_claims(text=compose_text(kept), claims=kept, **_shared(state))
        summary = f"answer from {len(kept)} checked claims, support {answer.support.value}"
        return {"answer": answer}, summary, {"claims": len(kept)}

    def abstain(state: AgentState) -> NodeOutput:
        dropped = state.get("dropped", [])
        errors = state.get("model_errors", [])
        said_no = state.get("said_no", [])
        rounds = state.get("round", 0) + 1
        if not state.get("seen"):
            reason = AbstainReason.no_evidence
            detail = f"retrieval found no passage in {rounds} rounds, so the model was not asked"
        elif dropped:
            reason = AbstainReason.insufficient_support
            verdicts = ", ".join(sorted({c.support.value for c in dropped}))
            detail = (
                f"the model made {len(dropped)} claims in {rounds} rounds and none survived "
                f"checking ({verdicts}); see `dropped` for each one"
            )
        elif errors and not said_no:
            reason = AbstainReason.model_error
            detail = errors[-1]
        else:
            reason = AbstainReason.out_of_scope
            last = said_no[-1] if said_no else "it gave no reason"
            detail = (
                f"in {rounds} rounds the model read {len(state['seen'])} passages and drafted "
                f"no claim. Last time: {last}"
            )
        answer = Answer.abstain(reason=reason, detail=detail, **_shared(state))
        return {"answer": answer}, f"abstained: {reason.value}", {"reason": reason.value}

    graph = StateGraph(AgentState)
    graph.add_node("plan", _recorded("plan", plan, "retrieve"))
    graph.add_node("retrieve", _recorded("retrieve", retrieve, "extract"))
    graph.add_node("extract", _recorded("extract", extract, "verify"))
    graph.add_node("verify", _recorded("verify", verify, "decide"))
    graph.add_node("decide", _recorded("decide", decide, None))
    graph.add_node("rewrite", _recorded("rewrite", rewrite, "retrieve"))
    graph.add_node("draft", _recorded("draft", draft, "end"))
    graph.add_node("abstain", _recorded("abstain", abstain, "end"))
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "retrieve")
    graph.add_edge("retrieve", "extract")
    graph.add_edge("extract", "verify")
    graph.add_edge("verify", "decide")
    # The one branch of the graph: `decide` wrote its decision into the state, and the edge
    # taken is the one with that name.
    graph.add_conditional_edges(
        "decide",
        lambda state: state["decision"],
        {"rewrite": "rewrite", "draft": "draft", "abstain": "abstain"},
    )
    graph.add_edge("rewrite", "retrieve")
    graph.add_edge("draft", END)
    graph.add_edge("abstain", END)
    return graph.compile()


def run_agent(
    question: str,
    *,
    retriever: Retriever,
    generator: Generator,
    verifier: Verifier,
    planner: Planner | None = None,
    top_k: int = DEFAULT_TOP_K,
    where: SearchFilter | None = None,
    keep_partial: bool = True,
    max_extra_rounds: int = MAX_EXTRA_ROUNDS,
    store: Store | None = None,
) -> AgentResult:
    """Answer one question with the agent workflow. Returns the answer AND the record of the run.

    The arguments are the plain pipeline's plus `planner` (None = no planning model call, the
    question alone is searched) and `max_extra_rounds`. With `store`, the answer is saved.
    """
    if not question or not question.strip():
        raise ValueError("the question is empty")
    if max_extra_rounds < 0:
        raise ValueError("max_extra_rounds cannot be negative")
    question = question.strip()
    app = build_graph(
        retriever=retriever,
        generator=generator,
        verifier=verifier,
        planner=planner,
        top_k=top_k,
        where=where,
        keep_partial=keep_partial,
        max_extra_rounds=max_extra_rounds,
    )
    start: AgentState = {"question": question, "round": 0, "rounds": [], "transitions": []}
    # One round is 5 nodes (6 with the rewrite before it). The limit is a safety net far
    # above that: if the decide rule were ever broken into a loop, LangGraph stops the run
    # with an error instead of asking the model for ever.
    limit = 10 + 6 * (max_extra_rounds + 1)
    final = app.invoke(start, config={"recursion_limit": limit})
    answer: Answer = final["answer"]
    trace = AgentTrace(
        question=question,
        settings=AgentSettings(
            top_k=top_k,
            max_extra_rounds=max_extra_rounds,
            keep_partial=keep_partial,
            collection=(where or SearchFilter()).collection,
            retriever=retriever.name,
            generator=generator.name,
            verifier=verifier.name,
            planner=planner.name if planner is not None else "",
        ),
        plan_reply=final.get("plan_reply"),
        rewrite_replies=final.get("rewrite_replies", []),
        rounds=final["rounds"],
        transitions=final["transitions"],
        answer_id=answer.answer_id,
    )
    if store is not None:
        store.save_answer(answer)
    return AgentResult(answer=answer, trace=trace)


def graph_diagram() -> str:
    """The graph as Mermaid text, drawn by LangGraph from the graph itself (for the docs)."""

    class _Nothing:
        name = "none"

    nothing: Any = _Nothing()
    app = build_graph(retriever=nothing, generator=nothing, verifier=nothing)
    return str(app.get_graph().draw_mermaid())
