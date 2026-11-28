"""The agent workflow, branch by branch, with a scripted model.

No test here needs a model, a key or a graphics card. `ScriptedModel` plays three roles and
keeps a separate list of replies for each, so a test reads as "the planner says this, the
drafts are these, the rewrites are those":

    plans     -> what the planner returns when asked for search queries
    drafts    -> what the generator's model returns, one per search that brought passages
    rewrites  -> what the planner returns when asked for a new query after a failed round

The checker is the REAL one (`RuleVerifier`, rules version 5), and the graph is the real
LangGraph graph. The document is three made-up sentences. With `top_k=1` each search brings
exactly one of them, so a test can say which sentence each round reads.
"""

import pytest
from prooflayer_fakes import (
    BlockChunker,
    KeywordRetriever,
    MemoryKeywordIndex,
    MemoryStore,
    TextParser,
)

from prooflayer.agent import (
    MAX_PLAN_QUERIES,
    NODES,
    AgentTrace,
    PlanDraft,
    Planner,
    QueryPlanner,
    ReplayError,
    RewriteDraft,
    decide_next,
    graph_diagram,
    replay,
    run_agent,
    same_outcome,
)
from prooflayer.generate import DraftAnswer, LLMError, QuoteGenerator, grammar_safe_schema
from prooflayer.models import AbstainReason, SupportStatus
from prooflayer.pipeline import answer_question
from prooflayer.verify import RuleVerifier

FURNACE = (
    b"The pellets were dried at 120 C for 2 hours and then calcined at 800 C for 4 hours "
    b"in air.\n\nThe catalyst contained 5 wt% nickel on alumina.\n\n"
    b"No lead was added to the catalyst."
)
QUESTION = "At what temperature were the pellets calcined?"

# One good claim per sentence of the document, and one the checker must refuse.
# The quote holds the statement's subject ("The pellets"): version 8 rule A holds back a
# statement that puts words in front of its whole quote.
CALCINED = {
    "statement": "The pellets were dried at 120 C for 2 hours and then calcined at 800 C for 4 hours.",
    "passage": 1,
    "quote": "The pellets were dried at 120 C for 2 hours and then calcined at 800 C for 4 hours",
}
NICKEL = {
    "statement": "The catalyst contained 5 wt% nickel on alumina.",
    "passage": 1,
    "quote": "The catalyst contained 5 wt% nickel on alumina.",
}
NO_LEAD = {
    "statement": "No lead was added to the catalyst.",
    "passage": 1,
    "quote": "No lead was added to the catalyst.",
}
MADE_UP = {
    "statement": "The pellets were calcined at 950 C.",
    "passage": 1,
    "quote": "calcined at 950 C under nitrogen",  # these words are in no sentence
}


def drafted(*claims):
    return {"answerable": True, "reason": "", "claims": list(claims)}


SAYS_NO = {"answerable": False, "reason": "the passage is about something else", "claims": []}


class ScriptedModel:
    """A pretend model client. Which list a reply comes from depends on what is asked for."""

    model = "scripted"

    def __init__(self, *, plans=(), drafts=(), rewrites=()):
        self._replies = {
            PlanDraft: list(plans),
            DraftAnswer: list(drafts),
            RewriteDraft: list(rewrites),
        }
        self.asked: list[tuple[str, str]] = []  # (which role, the user prompt)
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def count(self, answer_model) -> int:
        return sum(1 for role, _ in self.asked if role == answer_model.__name__)

    def complete(self, system, user, answer_model, max_tokens):
        self.asked.append((answer_model.__name__, user))
        replies = self._replies[answer_model]
        if not replies:
            raise AssertionError(f"the script has no reply left for {answer_model.__name__}")
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        self.calls += 1
        self.prompt_tokens += 100
        self.completion_tokens += 20
        return answer_model.model_validate(reply)


@pytest.fixture
def furnace():
    """A keyword retriever over the three furnace sentences (three chunks)."""
    document = TextParser().parse(FURNACE, source_name="furnace.txt")
    chunks = BlockChunker().chunk(document)
    assert len(chunks) == 3
    store, index = MemoryStore(), MemoryKeywordIndex()
    store.save_document(document, chunks)
    index.add(chunks, collection="default")
    return KeywordRetriever(index, store)


def run(retriever, model, *, question=QUESTION, top_k=1, **settings):
    return run_agent(
        question,
        retriever=retriever,
        generator=QuoteGenerator(model),
        verifier=RuleVerifier(),
        planner=QueryPlanner(model),
        top_k=top_k,
        **settings,
    )


# ------------------------------------------------------------------ the three branches


def test_first_pass_enough_goes_straight_to_the_draft(furnace):
    model = ScriptedModel(plans=[{"queries": []}], drafts=[drafted(CALCINED)])
    result = run(furnace, model)

    assert result.trace.path == ["plan", "retrieve", "extract", "verify", "decide", "draft"]
    assert not result.answer.abstained
    assert [c.support for c in result.answer.claims] == [SupportStatus.supported]
    assert result.answer.text.startswith(CALCINED["statement"] + " [1]")
    # One plan call and one draft call. No rewrite was asked for.
    assert (model.count(PlanDraft), model.count(DraftAnswer), model.count(RewriteDraft)) == (
        1,
        1,
        0,
    )
    assert result.answer.usage.model_calls == 2
    assert result.answer.usage.prompt_tokens == 200


def test_retry_helps_a_failed_claim_sends_the_agent_to_new_passages(furnace):
    model = ScriptedModel(
        plans=[{"queries": []}],
        drafts=[drafted(MADE_UP), drafted(NICKEL)],
        rewrites=[{"query": "nickel alumina catalyst"}],
    )
    result = run(furnace, model)

    assert result.trace.path == [
        "plan", "retrieve", "extract", "verify", "decide",
        "rewrite", "retrieve", "extract", "verify", "decide", "draft",
    ]  # fmt: skip
    # The claim of round 0 failed and is on record; the claim of round 1 is the answer.
    assert [c.statement for c in result.answer.claims] == [NICKEL["statement"]]
    assert [c.statement for c in result.answer.dropped] == [MADE_UP["statement"]]
    assert result.answer.dropped[0].support is SupportStatus.unsupported
    # The rewrite was told what went wrong and which statement failed.
    rewrite_prompt = next(user for role, user in model.asked if role == "RewriteDraft")
    assert "1 of the 1 claims of this round failed checking" in rewrite_prompt
    assert MADE_UP["statement"] in rewrite_prompt
    # Two rounds, two different passages: nothing was read twice.
    read = [h.chunk.chunk_id for r in result.trace.rounds for b in r.batches for h in b.hits]
    assert len(read) == 2 and len(set(read)) == 2
    assert len(result.answer.retrieved) == 2


def test_retry_exhausted_then_abstain(furnace):
    model = ScriptedModel(
        plans=[{"queries": []}],
        drafts=[drafted(MADE_UP)] * 3,
        rewrites=[{"query": "nickel alumina catalyst"}, {"query": "lead added"}],
    )
    result = run(furnace, model)

    assert result.trace.path.count("rewrite") == 2
    assert result.trace.path[-2:] == ["decide", "abstain"]
    assert result.answer.abstained
    assert result.answer.abstain_reason is AbstainReason.insufficient_support
    assert "3 claims in 3 rounds" in result.answer.abstain_detail
    assert result.answer.text == "" and result.answer.claims == []
    assert len(result.answer.dropped) == 3
    # 2 extra rounds means 3 drafts at most. A fourth would have failed the script.
    assert model.count(DraftAnswer) == 3


# ------------------------------------------------------------------ the other ways it can end


def test_retry_exhausted_with_something_kept_reports_what_passed(furnace):
    model = ScriptedModel(
        plans=[{"queries": []}],
        drafts=[drafted(CALCINED, MADE_UP), drafted(MADE_UP), drafted(MADE_UP)],
        rewrites=[{"query": "nickel alumina catalyst"}, {"query": "lead added"}],
    )
    result = run(furnace, model)

    assert result.trace.path[-2:] == ["decide", "draft"]
    assert [c.statement for c in result.answer.claims] == [CALCINED["statement"]]
    assert len(result.answer.dropped) == 3
    last_decision = [t for t in result.trace.transitions if t.node == "decide"][-1]
    assert "extra rounds are used up" in last_decision.summary


def test_the_model_saying_no_every_round_ends_out_of_scope(furnace):
    model = ScriptedModel(
        plans=[{"queries": []}],
        drafts=[SAYS_NO] * 3,
        rewrites=[{"query": "nickel alumina catalyst"}, {"query": "lead added"}],
    )
    result = run(furnace, model)

    assert result.answer.abstain_reason is AbstainReason.out_of_scope
    assert "read 3 passages and drafted no claim" in result.answer.abstain_detail


def test_no_passage_at_all_abstains_without_asking_the_generator(furnace):
    model = ScriptedModel(plans=[{"queries": []}], rewrites=[{"query": "zzz"}, {"query": "qqq"}])
    result = run(furnace, model, question="xylophone zebra")

    assert result.answer.abstain_reason is AbstainReason.no_evidence
    assert model.count(DraftAnswer) == 0


def test_a_model_that_is_down_ends_as_model_error_not_as_an_exception(furnace):
    down = LLMError("connection refused", kind="transport")
    model = ScriptedModel(plans=[down], drafts=[down] * 3, rewrites=[down] * 2)
    result = run(furnace, model)

    assert result.answer.abstain_reason is AbstainReason.model_error
    assert "transport" in result.answer.abstain_detail
    # The failed plan and the failed rewrites are said in the answer's warnings.
    assert any(w.startswith("plan: transport") for w in result.answer.warnings)
    assert any(w.startswith("rewrite: transport") for w in result.answer.warnings)


# ------------------------------------------------------------------ planning and rewriting


def test_each_plan_query_gets_its_own_passages_and_its_own_draft(furnace):
    model = ScriptedModel(
        plans=[{"queries": [QUESTION, "nickel alumina  catalyst"]}],
        drafts=[drafted(CALCINED), drafted(NICKEL)],
    )
    result = run(furnace, model)

    # The question is always searched first; the planner's repeat of it is gone, and the
    # double space in its other query is squeezed.
    first = result.trace.rounds[0]
    assert [b.query for b in first.batches] == [QUESTION, "nickel alumina catalyst"]
    assert [c.statement for c in result.answer.claims] == [
        CALCINED["statement"],
        NICKEL["statement"],
    ]
    drafts = [user for role, user in model.asked if role == "DraftAnswer"]
    assert "Answer this part of it" not in drafts[0]
    assert "Answer this part of it: nickel alumina catalyst" in drafts[1]


def test_a_failed_plan_falls_back_to_the_question(furnace):
    model = ScriptedModel(
        plans=[LLMError("not JSON", kind="output", retryable=False)], drafts=[drafted(CALCINED)]
    )
    result = run(furnace, model)

    assert not result.answer.abstained
    assert result.trace.plan_reply is None
    assert "the planner failed (output)" in result.trace.transitions[0].summary


def test_a_rewrite_that_repeats_an_old_query_reads_further_down_the_list(furnace):
    model = ScriptedModel(
        plans=[{"queries": []}],
        drafts=[drafted(MADE_UP), SAYS_NO],
        rewrites=[{"query": QUESTION.upper()}],  # the same query again, in capitals
    )
    result = run(furnace, model, max_extra_rounds=1)

    # None on the record: the planner's reply was not usable.
    assert result.trace.rewrite_replies == [None]
    rewrite = next(t for t in result.trace.transitions if t.node == "rewrite")
    assert "repeated a query already tried" in rewrite.summary
    assert rewrite.data["query"] == QUESTION
    # The question was searched a second time and brought a passage NOT read the first time.
    first = result.trace.rounds[0].batches[0]
    second = result.trace.rounds[1].batches[0]
    assert second.query == QUESTION
    assert second.hits and second.hits[0].chunk.chunk_id != first.hits[0].chunk.chunk_id


def test_without_a_planner_the_first_pass_is_the_plain_pipeline(furnace):
    # Same question, same passages, same model reply: the agent with no planner and a first
    # pass that is enough must report what the baseline reports.
    plain = answer_question(
        QUESTION,
        retriever=furnace,
        generator=QuoteGenerator(ScriptedModel(drafts=[drafted(CALCINED)])),
        verifier=RuleVerifier(),
        top_k=3,
    )
    agent = run_agent(
        QUESTION,
        retriever=furnace,
        generator=QuoteGenerator(ScriptedModel(drafts=[drafted(CALCINED)])),
        verifier=RuleVerifier(),
        top_k=3,
    )
    assert agent.answer.text == plain.text
    assert [c.support for c in agent.answer.claims] == [c.support for c in plain.claims]
    assert [h.chunk.chunk_id for h in agent.answer.retrieved] == [
        h.chunk.chunk_id for h in plain.retrieved
    ]


def test_max_extra_rounds_zero_never_rewrites(furnace):
    model = ScriptedModel(plans=[{"queries": []}], drafts=[drafted(MADE_UP)])
    result = run(furnace, model, max_extra_rounds=0)
    assert "rewrite" not in result.trace.path
    assert result.answer.abstain_reason is AbstainReason.insufficient_support


# ------------------------------------------------------------------ the rule, the record, the replay


@pytest.mark.parametrize(
    ("made", "failed", "kept", "round_number", "goes_to"),
    [
        (3, 0, 3, 0, "draft"),  # everything passed
        (3, 1, 2, 0, "rewrite"),  # one failed, rounds left
        (0, 0, 0, 1, "rewrite"),  # the model made no claim, one round left
        (3, 1, 2, 2, "draft"),  # one failed, no round left, something kept
        (2, 2, 0, 2, "abstain"),  # no round left, nothing kept
        (0, 0, 4, 2, "draft"),  # nothing this round, but earlier rounds kept claims
    ],
)
def test_the_decide_rule(made, failed, kept, round_number, goes_to):
    where, why = decide_next(
        made=made, failed=failed, kept_so_far=kept, round_number=round_number, max_extra_rounds=2
    )
    assert where == goes_to and why


def test_every_step_is_recorded_and_the_record_survives_json(furnace):
    model = ScriptedModel(
        plans=[{"queries": []}],
        drafts=[drafted(MADE_UP), drafted(NICKEL)],
        rewrites=[{"query": "nickel alumina catalyst"}],
    )
    trace = run(furnace, model).trace

    assert [t.step for t in trace.transitions] == list(range(len(trace.transitions)))
    # Each step names the node that really ran next; the last one ends the run.
    assert [t.next for t in trace.transitions[:-1]] == trace.path[1:]
    assert trace.transitions[-1].next == "end"
    assert [t.round for t in trace.transitions if t.node == "retrieve"] == [0, 1]
    assert set(trace.path) <= set(NODES)
    assert "rewrite: 1 of the 1 claims of this round failed checking" in trace.render()

    again = AgentTrace.model_validate_json(trace.model_dump_json())
    assert again == trace


def test_a_replay_takes_the_same_path_and_gives_the_same_claims_without_a_model(furnace):
    model = ScriptedModel(
        plans=[{"queries": ["nickel alumina catalyst"]}],
        drafts=[drafted(MADE_UP), drafted(NICKEL), drafted(NO_LEAD)],
        rewrites=[{"query": "lead added"}],
    )
    first = run(furnace, model)
    stored = AgentTrace.model_validate_json(first.trace.model_dump_json())

    second = replay(stored, verifier=RuleVerifier())
    assert same_outcome(first, second) == []
    assert second.answer.answer_id == first.answer.answer_id


def test_a_replay_can_ask_what_fewer_rounds_would_have_given_but_cannot_invent_more(furnace):
    model = ScriptedModel(
        plans=[{"queries": []}],
        drafts=[drafted(MADE_UP)] * 2,
        rewrites=[{"query": "nickel alumina catalyst"}],
    )
    first = run(furnace, model, max_extra_rounds=1)
    assert first.answer.abstained and first.trace.path.count("rewrite") == 1

    fewer = replay(first.trace, verifier=RuleVerifier(), max_extra_rounds=0)
    assert "rewrite" not in fewer.trace.path
    assert same_outcome(first, fewer) != []

    # Two extra rounds were never recorded. The replay says so; it does not make one up.
    with pytest.raises(ReplayError, match="leaves the recorded path"):
        replay(first.trace, verifier=RuleVerifier(), max_extra_rounds=2)


# ------------------------------------------------------------------ shape


def test_the_planner_fits_its_interface_and_its_schemas_are_safe_for_the_local_model():
    assert isinstance(QueryPlanner(ScriptedModel()), Planner)
    for model in (PlanDraft, RewriteDraft):
        text = str(grammar_safe_schema(model.model_json_schema()))
        # These two keywords silently switch structured output off in LM Studio.
        assert "maxLength" not in text and "'pattern'" not in text
    plan = grammar_safe_schema(PlanDraft.model_json_schema())
    assert plan["properties"]["queries"]["maxItems"] == MAX_PLAN_QUERIES


def test_the_graph_langgraph_draws_has_exactly_the_documented_nodes():
    diagram = graph_diagram()
    for node in NODES:
        assert f"\t{node}({node})" in diagram
    # The only branch is after `decide`: three dotted edges, and nothing else is dotted.
    assert diagram.count("-.") == 3
    assert "decide -." in diagram


def test_an_empty_question_is_refused(furnace):
    with pytest.raises(ValueError, match="empty"):
        run(furnace, ScriptedModel(), question="   ")
