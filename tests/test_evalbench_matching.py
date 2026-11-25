"""The rule-based fact matcher, checked against examples worked out by hand.

Each test states in words what should happen and why, so a wrong expectation is easy to spot.
The near-miss tests matter most: a matcher that says "yes" too easily would report facts the
system never stated.
"""

import pytest

from evalbench.adapters.base import CitedClaim
from evalbench.matching import (
    KEYS_MISSING,
    KEYS_ONLY_IN_QUOTE,
    OTHER_PASSAGE,
    contains,
    fact_recall,
    has_term,
    has_value,
    match_fact,
    match_question,
    normalise,
    reported_claims,
)
from evalbench.schema import Evidence, QuestionItem, RequiredFact

# ------------------------------------------------------------------ normalising


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("90° C.", "90°C"),  # the corpus spelling: degree sign, space, C, full stop
        ("90 °C", "90°C"),
        ("90°C", "90°C"),
        ("90 degrees Celsius", "90°C"),
        ("90 deg. C", "90°C"),
        ("−" + "45° C.", "-45°C"),  # a real minus sign becomes a hyphen
        ("1,000 hours", "1000h"),
        ("2 hrs", "2h"),
        ("5 minutes", "5min"),
        ("30 seconds", "30s"),
        ("0.50 % by weight", "0.5wt%"),
        ("20 wt %", "20wt%"),
        ("5.0 percent", "5%"),
        (".5 g", "0.5g"),
        ("10  nm", "10nm"),  # two spaces
        ("10 µm", "10μm"),  # no-break space, micro sign -> space gone, Greek mu
    ],
)
def test_normalise_writes_one_value_one_way(raw, expected):
    assert normalise(raw, fold_case=False) == expected


def test_normalise_keeps_case_for_values_and_folds_it_for_terms():
    assert normalise("5 M NaOH", fold_case=False) == "5M NaOH"
    assert normalise("5 M NaOH", fold_case=True) == "5m naoh"


def test_a_unit_word_is_only_rewritten_after_a_number():
    # "second" here is an ordinal, not a unit of time: it must stay a word.
    assert normalise("the second layer", fold_case=True) == "the second layer"
    # A list of numbers is not a thousands separator: only a comma followed by exactly three
    # digits is removed, so 1,2 stays 1,2 and 1,2345 stays 1,2345.
    assert normalise("claims 1,2", fold_case=True) == "claims 1,2"
    assert normalise("1,2345", fold_case=True) == "1,2345"
    assert normalise("12,345", fold_case=True) == "12345"


# ------------------------------------------------------------------ whole values, whole words


def test_value_matches_across_spellings():
    assert has_value("The film was dried at 90 °C for 5 min.", "90° C.")
    assert has_value("The film was dried at 90 °C for 5 min.", "5 minutes")
    assert has_value("held for 1000 h", "1,000 hours")
    assert has_value("contains 0.5 wt% TMC", "0.5% by weight")


@pytest.mark.parametrize(
    ("text", "value", "why"),
    [
        ("dried at 190 °C", "90° C.", "90 is the tail of 190"),
        ("dried at 90.5 °C", "90° C.", "90.5 is not 90"),
        ("dried for 15 minutes", "5 minutes", "5 is the tail of 15"),
        ("dried for 2.5 minutes", "5 minutes", "5 is the fraction of 2.5"),
        ("contains 10.5 wt%", "0.5% by weight", "0.5 is the tail of 10.5"),
        ("cooled to -45 °C", "45° C.", "minus 45 is not 45"),
        ("dried at 90 °F", "90° C.", "Fahrenheit is not Celsius"),
        ("a 5 m column", "5 M", "metres are not molar: case is kept for values"),
        ("dried at 9 °C", "90° C.", "9 is not 90"),
        ("dried at 900 °C", "90° C.", "900 is not 90"),
    ],
)
def test_value_near_misses_do_not_match(text, value, why):
    assert not has_value(text, value), why


def test_a_range_end_is_a_value_but_a_signed_number_is_not():
    # "40-45 °C": the hyphen joins two numbers, so 45 really is 45 here.
    assert has_value("held at 40-45 °C", "45° C.")
    assert not has_value("held at -45 °C", "45° C.")
    assert not has_value("(-45 °C)", "45° C.")


def test_a_bare_number_matches_with_its_unit_glued_on():
    # After normalising, "5 minutes" reads "5min". The key value "5" is still in there.
    assert has_value("stirred for 5 minutes", "5")
    assert not has_value("stirred for 50 minutes", "5")


def test_terms_ignore_case_and_accept_a_plain_plural():
    assert has_term("Trimesoyl Chloride in Isopar G", "trimesoyl chloride")
    assert has_term("two polyamide membranes were made", "membrane")
    assert has_term("the zeolites", "zeolite")
    assert has_term("several glasses", "glass")  # plural in -es


@pytest.mark.parametrize(
    ("text", "term", "why"),
    [
        ("m-phenylenediamine was used", "amine", "amine is the tail of diamine"),
        ("a membranous layer", "membrane", "a different word"),
        ("polyamides", "amide", "amide is the tail of polyamide"),
        ("the catalysts", "catalysis", "a different word"),
        ("zeolitic material", "zeolite", "a different word"),
    ],
)
def test_term_near_misses_do_not_match(text, term, why):
    assert not has_term(text, term), why


def test_a_word_straight_after_a_number_still_starts_a_word():
    # Normalising glues "1 the" into "1the"; "the membrane" must still be found.
    assert has_term("In example 1 the membrane was dried", "the membrane")


def test_contains_refuses_an_empty_needle():
    assert not contains("anything", "")


# ------------------------------------------------------------------ claims against facts

FACT = RequiredFact(
    fact_id="f3",
    statement="After interfacial polymerisation the membrane is dried for 5 minutes at 90 °C.",
    evidence=(
        Evidence(doc_id="D1", passage_id="D1:[0105]", quote="dried for 5 minutes at 90° C."),
    ),
    key_terms=("dried",),
    key_values=("5 minutes", "90° C."),
)
QUOTE = "the result was dried for 5 minutes at 90° C."


def claim(statement, passage_id="D1:[0105]", doc_id="D1", quote=QUOTE, reported=True):
    return CitedClaim(
        statement=statement, quote=quote, doc_id=doc_id, passage_id=passage_id, reported=reported
    )


def test_right_passage_and_every_key_in_the_statement_is_a_match():
    m = match_fact("q1", FACT, [claim("The membrane was dried at 90 °C for 5 min.")])
    assert (m.matchable, m.matched, m.matched_by, m.near_misses) == (True, True, (0,), ())


def test_wrong_number_in_the_statement_is_not_a_match_even_with_the_right_quote():
    # The quote says 90, the statement says 80. The system reported the wrong fact.
    m = match_fact("q1", FACT, [claim("The membrane was dried at 80 °C for 5 min.")])
    assert m.matched is False
    assert [(n.claim_index, n.kind, n.missing_keys) for n in m.near_misses] == [
        (0, KEYS_ONLY_IN_QUOTE, ("90° C.",))
    ]


def test_right_passage_but_a_key_nowhere_in_the_claim():
    m = match_fact(
        "q1", FACT, [claim("The membrane was heated.", quote="heated for 5 minutes at 90° C.")]
    )
    assert m.matched is False
    # "dried" is in neither the statement nor this quote; the two values are only in the quote.
    assert [(n.kind, n.missing_keys) for n in m.near_misses] == [
        (KEYS_MISSING, ("dried", "5 minutes", "90° C."))
    ]


def test_every_key_present_but_another_passage_cited_is_a_near_miss_not_a_match():
    statement = "The membrane was dried at 90 °C for 5 min."
    other_passage = claim(statement, passage_id="D1:[0106]")
    other_document = claim(statement, passage_id="D2:[0105]", doc_id="D2")
    # Same passage id text but another document must not count either.
    same_id_other_doc = claim(statement, passage_id="D1:[0105]", doc_id="D9")
    m = match_fact("q1", FACT, [other_passage, other_document, same_id_other_doc])
    assert m.matched is False
    assert [(n.claim_index, n.kind) for n in m.near_misses] == [
        (0, OTHER_PASSAGE),
        (1, OTHER_PASSAGE),
        (2, OTHER_PASSAGE),
    ]


def test_an_unrelated_claim_is_neither_a_match_nor_a_near_miss():
    m = match_fact("q1", FACT, [claim("Copper was plated.", passage_id="D4:[0001]", doc_id="D4")])
    assert (m.matched, m.near_misses) == (False, ())


def test_any_one_of_several_evidence_passages_will_do():
    fact = RequiredFact(
        fact_id="f1",
        statement="Dried at 90 °C.",
        evidence=(
            Evidence(doc_id="D1", passage_id="D1:[0105]", quote="dried at 90° C."),
            Evidence(doc_id="D1", passage_id="D1:claim3", quote="dried at 90° C."),
        ),
        key_values=("90° C.",),
    )
    m = match_fact("q1", fact, [claim("Dried at 90 °C.", passage_id="D1:claim3")])
    assert m.matched is True


def test_a_fact_without_keys_is_left_unscored_not_guessed():
    fact = RequiredFact(
        fact_id="f9",
        statement="Something is said.",
        evidence=(Evidence(doc_id="D1", passage_id="D1:[0105]", quote="dried"),),
    )
    m = match_fact("q1", fact, [claim("The membrane was dried at 90 °C for 5 min.")])
    assert (m.matchable, m.matched, m.matched_by) == (False, None, ())


def test_fact_recall_by_hand():
    # Three facts: one matched, one missed, one that the rule cannot score.
    missed = FACT.model_copy(update={"fact_id": "f4", "key_values": ("7 minutes",)})
    no_keys = FACT.model_copy(update={"fact_id": "f5", "key_terms": (), "key_values": ()})
    question = QuestionItem(
        item_id="q1",
        question="How is it dried?",
        corpus_id="c",
        required_facts=(FACT, missed, no_keys),
    )
    matches = match_question(question, [claim("The membrane was dried at 90 °C for 5 min.")])
    assert [m.matched for m in matches] == [True, False, None]
    recall = fact_recall(matches)
    # 1 matched of 2 matchable = 0.5; the third fact is reported, not counted as a miss.
    assert (recall.facts, recall.matchable, recall.matched, recall.recall) == (3, 2, 1, 0.5)
    assert recall.unmatchable_fact_ids == ("q1/f5",)


def test_fact_recall_is_none_not_zero_when_nothing_can_be_scored():
    assert fact_recall([]).recall is None
    no_keys = FACT.model_copy(update={"key_terms": (), "key_values": ()})
    assert fact_recall([match_fact("q1", no_keys, [])]).recall is None
    # With a scorable fact and no claim at all the recall is a true zero.
    assert fact_recall([match_fact("q1", FACT, [])]).recall == 0.0


def test_reported_claims_drops_what_the_system_held_back():
    held_back = claim("The membrane was dried at 90 °C for 5 min.", reported=False)
    assert reported_claims([held_back, claim("x")]) == [claim("x")]
    assert match_fact("q1", FACT, reported_claims([held_back])).matched is False
