"""The plain pipeline: retrieve, draft with quotes, check every quote, keep, drop or abstain.

No test here needs a model, a key or a graphics card. The model is `ScriptedClient`: it returns
what the test tells it to, so each test decides what the "model" claims and then looks at what
the pipeline does with it. The checker is the REAL one (`RuleVerifier`, the rules of version 5).

The document is three made-up sentences, so the right verdict for each claim can be worked out
by reading them.
"""

import pytest
from prooflayer_fakes import (
    BlockChunker,
    KeywordRetriever,
    MemoryKeywordIndex,
    MemoryStore,
    TextParser,
)

from prooflayer.generate import DraftAnswer, LLMError, QuoteGenerator, grammar_safe_schema
from prooflayer.interfaces import Generator
from prooflayer.models import AbstainReason, SupportStatus
from prooflayer.pipeline import answer_question, render_answer, why_dropped
from prooflayer.verify import RuleVerifier

FURNACE = (
    b"The pellets were dried at 120 C for 2 hours and then calcined at 800 C for 4 hours "
    b"in air.\n\nThe catalyst contained 5 wt% nickel on alumina.\n\n"
    b"No lead was added to the catalyst."
)
QUESTION = "At what temperature were the pellets calcined and what did the catalyst contain?"
# A claim the checker passes. The quote holds the statement's subject ("The pellets"): version 8
# rule A holds back a statement that puts words in front of its whole quote.
FURNACE_QUOTE = (
    "The pellets were dried at 120 C for 2 hours and then calcined at 800 C for 4 hours in air"
)
FURNACE_STATEMENT = FURNACE_QUOTE + "."


class ScriptedClient:
    """A pretend model. Each call takes the next reply from the script: a dict is returned as
    the answer object, an exception is raised. It also counts, like the real client does."""

    model = "scripted"

    def __init__(self, *replies):
        self._replies = list(replies)
        self.prompts: list[tuple[str, str]] = []
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def complete(self, system, user, answer_model, max_tokens):
        self.prompts.append((system, user))
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        self.calls += 1
        self.prompt_tokens += 100
        self.completion_tokens += 20
        return answer_model.model_validate(reply)


def claim(statement, quote, passage=1):
    return {"statement": statement, "passage": passage, "quote": quote}


def drafted(*claims):
    return {"answerable": True, "reason": "", "claims": list(claims)}


@pytest.fixture
def parts():
    """A store holding the furnace document, and a keyword retriever over it."""
    document = TextParser().parse(FURNACE, source_name="furnace.txt")
    chunks = BlockChunker().chunk(document)
    store, index = MemoryStore(), MemoryKeywordIndex()
    store.save_document(document, chunks)
    index.add(chunks, collection="default")
    return store, KeywordRetriever(index, store)


def ask(parts, *replies, question=QUESTION, **settings):
    store, retriever = parts
    client = ScriptedClient(*replies)
    answer = answer_question(
        question,
        retriever=retriever,
        generator=QuoteGenerator(client),
        verifier=RuleVerifier(),
        **settings,
    )
    return answer, client


def passage_number(parts, words: str, question: str = QUESTION) -> int:
    """Which number the model would see on the passage that holds `words`."""
    answer, _ = ask(
        parts, {"answerable": False, "reason": "probe", "claims": []}, question=question
    )
    for number, hit in enumerate(answer.retrieved, start=1):
        if words in hit.chunk.text:
            return number
    raise AssertionError(f"no retrieved passage holds {words!r}")


def test_the_generator_fits_the_interface_and_its_schema_is_safe_for_the_local_model():
    assert isinstance(QuoteGenerator(ScriptedClient()), Generator)
    schema = grammar_safe_schema(DraftAnswer.model_json_schema())
    text = str(schema)
    # These two keywords silently switch structured output off in LM Studio.
    assert "maxLength" not in text and "'pattern'" not in text
    # And this one must be there, or a list can run on until the tokens end.
    assert schema["properties"]["claims"]["maxItems"] == 6


def test_a_supported_answer_keeps_its_claims_and_places_each_quote(parts):
    furnace = passage_number(parts, "calcined")
    nickel = passage_number(parts, "nickel")
    answer, client = ask(
        parts,
        drafted(
            claim(
                FURNACE_STATEMENT,
                FURNACE_QUOTE,
                furnace,
            ),
            claim(
                "The catalyst contained 5 wt% nickel on alumina.",
                "The catalyst contained 5 wt% nickel on alumina.",
                nickel,
            ),
        ),
    )
    assert not answer.abstained
    assert answer.support is SupportStatus.supported
    assert [c.support for c in answer.claims] == [SupportStatus.supported] * 2
    assert answer.dropped == []
    # The position of each quote was worked out from the stored text, not given by the model.
    store, _ = parts
    for kept in answer.claims:
        evidence = kept.evidence[0]
        assert evidence.located
        document = store.get_document(evidence.document_id)
        assert document.span_text(evidence.spans[0]) == evidence.quote
        assert kept.verifier == "rules/8"
    # The text is put together from the kept claims, each with the number of its source.
    assert "calcined at 800 C" in answer.text and "[1]" in answer.text and "[2]" in answer.text
    assert answer.usage.model == "scripted" and answer.usage.model_calls == 1
    assert answer.usage.prompt_tokens == 100
    # The model was shown the passages with numbers, and was asked exactly once.
    assert len(client.prompts) == 1 and "[1]" in client.prompts[0][1]


def test_a_quote_the_model_made_up_is_caught_and_the_claim_is_dropped(parts):
    furnace = passage_number(parts, "calcined")
    answer, _ = ask(
        parts,
        drafted(
            claim(
                FURNACE_STATEMENT,
                FURNACE_QUOTE,
                furnace,
            ),
            # Nothing like this sentence is in the document.
            claim(
                "The catalyst contained 12 wt% platinum on silica.",
                "The catalyst contained 12 wt% platinum on silica.",
                furnace,
            ),
        ),
    )
    assert [c.statement for c in answer.claims] == [FURNACE_STATEMENT]
    assert len(answer.dropped) == 1
    made_up = answer.dropped[0]
    assert made_up.support is SupportStatus.unsupported
    assert not made_up.evidence[0].located  # no position: the quote is nowhere in the text
    assert "quote_in_passage" in why_dropped(made_up)
    assert "platinum" not in answer.text
    assert answer.support is SupportStatus.supported  # the dropped claim is not in the answer


def test_a_wrong_number_is_caught_even_though_the_quote_is_real(parts):
    furnace = passage_number(parts, "calcined")
    answer, _ = ask(
        parts,
        drafted(
            # The quote is in the document word for word. The statement says 850, the quote 800.
            claim(
                "The pellets were calcined at 850 C for 4 hours in air.",
                "calcined at 800 C for 4 hours in air",
                furnace,
            ),
        ),
    )
    assert answer.abstained
    assert answer.abstain_reason is AbstainReason.insufficient_support
    assert answer.text == "" and answer.claims == []
    wrong = answer.dropped[0]
    assert wrong.support is SupportStatus.unsupported
    assert "numbers_supported" in why_dropped(wrong) and "850" in why_dropped(wrong)
    assert "1 claim" in answer.abstain_detail


def test_a_passage_number_that_was_never_shown_is_an_invalid_citation(parts):
    answer, _ = ask(
        parts,
        drafted(claim("The catalyst contained 5 wt% nickel on alumina.", "5 wt% nickel", 99)),
    )
    assert answer.abstained
    assert answer.dropped[0].support is SupportStatus.invalid_citation
    assert "citation_exists" in why_dropped(answer.dropped[0])


def test_it_abstains_when_the_model_says_the_passages_do_not_answer(parts):
    answer, _ = ask(
        parts,
        {"answerable": False, "reason": "No passage mentions a price.", "claims": []},
        question="What did the pellets and the catalyst cost?",
    )
    assert answer.abstained
    assert answer.abstain_reason is AbstainReason.out_of_scope
    assert "No passage mentions a price." in answer.abstain_detail
    assert answer.support is SupportStatus.unsupported
    assert answer.retrieved  # the passages that were read are still on the answer


def test_it_abstains_without_asking_the_model_when_nothing_is_retrieved(parts):
    answer, client = ask(parts, question="zeolite membrane permeance")
    assert answer.abstained
    assert answer.abstain_reason is AbstainReason.no_evidence
    assert client.prompts == []  # the model was never asked, so it could not guess


@pytest.mark.parametrize(
    "failure",
    [
        LLMError("cannot reach the model server at http://x: down", kind="transport"),
        LLMError("the model server at http://x did not answer within 5 s", kind="timeout"),
        LLMError("the model's reply holds no JSON object. It began: 'Thinking'", kind="output"),
    ],
)
def test_a_model_failure_becomes_an_abstention_that_says_what_failed(parts, failure):
    answer, _ = ask(parts, failure)
    assert answer.abstained
    assert answer.abstain_reason is AbstainReason.model_error
    assert failure.kind in answer.abstain_detail and str(failure) in answer.abstain_detail
    assert answer.claims == [] and answer.text == ""


def test_a_partly_supported_claim_is_kept_and_marked_or_dropped_on_request(parts):
    nickel = passage_number(parts, "nickel")
    # "cheap" is not in the quote: the rules call the statement partly supported or
    # unsupported. Whatever they say, the pipeline must follow it and must not improve on it.
    reply = drafted(
        claim(
            "The catalyst contained 5 wt% nickel on alumina.",
            "The catalyst contained 5 wt% nickel on alumina.",
            nickel,
        ),
        claim(
            "The catalyst contained 5 wt% nickel on cheap porous alumina.",
            "The catalyst contained 5 wt% nickel on alumina.",
            nickel,
        ),
    )
    answer, _ = ask(parts, reply)
    second = [*answer.claims, *answer.dropped][-1]
    assert second.support in (SupportStatus.partial, SupportStatus.unsupported)
    if second.support is SupportStatus.partial:
        assert answer.support is SupportStatus.partial  # the answer is as weak as its weakest
        assert "(only partly supported" in answer.text
        strict, _ = ask(parts, reply, keep_partial=False)
        assert strict.support is SupportStatus.supported
        assert [c.support for c in strict.dropped] == [SupportStatus.partial]
    else:
        assert answer.support is SupportStatus.supported and len(answer.dropped) == 1


def test_the_answer_can_be_saved_and_shown(parts):
    store, _ = parts
    furnace = passage_number(parts, "calcined")
    answer, _ = ask(
        parts,
        drafted(
            claim(
                FURNACE_STATEMENT,
                FURNACE_QUOTE,
                furnace,
            ),
            claim("The pellets were calcined at 850 C.", "calcined at 800 C", furnace),
        ),
        store=store,
    )
    assert store.get_answer(answer.answer_id) == answer
    shown = render_answer(answer)
    assert "SUPPORTED" in shown and "DROPPED" in shown
    assert "calcined at 800 C for 4 hours in air" in shown and "numbers_supported" in shown


def test_an_empty_question_is_refused(parts):
    with pytest.raises(ValueError, match="question"):
        ask(parts, question="   ")
