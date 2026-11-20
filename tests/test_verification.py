import pytest

from patentflow.pipeline.verification import (
    apply_judge,
    check_fact,
    find_conflicts,
    formulas,
    numbers,
)
from patentflow.schemas import ExtractedFact, FactCategory, SupportStatus

PN = "US20240063389A1"


def fact(stmt, quote, pid=f"{PN}:004", pn=PN, value=None):
    return ExtractedFact(
        publication_number=pn,
        passage_id=pid,
        category=FactCategory.condition,
        statement=stmt,
        quote=quote,
        value=value,
        extractor="test",
    )


@pytest.fixture
def docs(fixture_docs):
    return fixture_docs[1]


def test_numbers_and_formulas():
    assert numbers("700° C. to 1,000° C.") == ["700", "1000"]
    assert numbers("−45° C. to −40° C.") == ["-45", "-40"]
    assert numbers("US20180040887A1 and Na3Ti3O7") == []
    assert formulas("Na3+xTi3O7 vs US20180040887A1, SiO2") == ["Na3+xTi3O7", "SiO2"]


def test_supported(docs):
    v = check_fact(
        fact(
            "Calcination temperature: 700° C. to 1,000° C.",
            "the calcination may be conducted at 700° C. to 1,000° C.",
        ),
        docs,
    )
    assert v.status == SupportStatus.supported
    assert all(c.passed for c in v.checks)
    assert any("offline fixture" in w for w in v.warnings)


@pytest.mark.parametrize(
    "stmt,quote",
    [
        (
            "Calcination temperature: 700° C. to 1,200° C.",
            "the calcination may be conducted at 700° C. to 1,000° C.",
        ),  # number
        (
            "Calcination temperature: 700 K to 1,000 K",
            "the calcination may be conducted at 700° C. to 1,000° C.",
        ),  # unit
        (
            "Calcination temperature: 700° C. to 1,000° C.",
            "the calcination may be conducted at 700° C. to 1,200° C.",
        ),  # quote not verbatim
        (
            "Calcination is not conducted at 700° C. to 1,000° C.",
            "the calcination may be conducted at 700° C. to 1,000° C.",
        ),  # negation added
    ],
)
def test_unsupported(docs, stmt, quote):
    assert check_fact(fact(stmt, quote), docs).status == SupportStatus.unsupported


def test_sign_and_formula_mismatch(docs):
    q = "the lyophilizing may be conducted at −45° C. to −40° C."
    assert (
        check_fact(fact("Lyophilizing: 45° C. to 40° C.", q, f"{PN}:003"), docs).status
        == SupportStatus.unsupported
    )
    q2 = "the electrode material comprises a sodium titanate having the formula Na3+xTi3O7"
    f2 = fact(
        "Sodium titanate Na2Ti3O7 electrode material", q2, "US20180040887A1:001", "US20180040887A1"
    )
    assert check_fact(f2, docs).status == SupportStatus.unsupported


def test_invalid_citations(docs):
    q = "the calcination may be conducted at 700° C. to 1,000° C."
    assert check_fact(fact("x y z", q, f"{PN}:999"), docs).status == SupportStatus.invalid_citation
    assert (
        check_fact(fact("x y z", q, f"{PN}:004", "US9368789B2"), docs).status
        == SupportStatus.invalid_citation
    )
    assert (
        check_fact(fact("x y z", q, f"{PN}:004", "US0000000A1"), docs).status
        == SupportStatus.invalid_citation
    )


def test_judge_only_downgrades(docs):
    v = check_fact(
        fact(
            "Calcination temperature: 700° C. to 1,000° C.",
            "the calcination may be conducted at 700° C. to 1,000° C.",
        ),
        docs,
    )
    assert apply_judge(v, "unsupported", "no", "m").status == SupportStatus.partial
    bad = check_fact(
        fact(
            "Calcination temperature: 900° C.",
            "the calcination may be conducted at 700° C. to 1,000° C.",
        ),
        docs,
    )
    assert apply_judge(bad, "supported", "yes", "m").status == SupportStatus.unsupported


def test_conflicts_need_non_overlapping_ranges():
    a = fact("Temperature (calcination): 700° C. to 1,000° C.", "qqq", value="700-1000 °C")
    b = fact("Temperature (calcination): 745° C.", "qqq", value="745 °C")
    c = fact("Temperature (calcination): 1,200° C.", "qqq", value="1200 °C")
    assert find_conflicts([a, b]) == []
    assert len(find_conflicts([a, c])) == 1


# ------------------------------------------------------------------ verifier version 2
ALLOY = (
    "An aluminium alloy sheet is provided. The aluminium alloy comprises, in weight %, "
    "0.1% ≤Si≤0.5%, 0.25% ≤Fe≤0.8%, Cu≤0.6%, the balance being aluminium. "
    "The sheet is then annealed at 400° C. for 2 h."
)


def _alloy_docs():
    from patentflow.schemas import Passage, PatentDocument

    p = Passage(passage_id="A:1", publication_number="A", section="description", text=ALLOY)
    return {"A": PatentDocument(publication_number="A", title="Alloy", provider="t", passages=[p])}


def _alloy(stmt, quote):
    return check_fact(fact(stmt, quote, pid="A:1", pn="A"), _alloy_docs())


def test_words_around_a_short_quote_count_and_are_flagged():
    v = _alloy("The aluminium alloy comprises Si at 0.1% to 0.5% in weight %.", "0.1% ≤Si≤0.5%")
    assert v.status == SupportStatus.supported
    assert any("sentence around the quote" in w for w in v.warnings)


def test_context_never_supplies_the_wrong_element():
    # numbers are in the quote and every other word is nearby, but the quote is about Si
    v = _alloy("The aluminium alloy comprises Fe at 0.1% to 0.5% in weight %.", "0.1% ≤Si≤0.5%")
    assert v.status != SupportStatus.supported
    assert any("element not in quote: Fe" in c.detail for c in v.checks)


def test_context_stops_at_the_sentence():
    # "annealed" is in the passage, but in another sentence than the quoted range
    v = _alloy("The aluminium alloy is annealed with Si at 0.1% to 0.5%.", "0.1% ≤Si≤0.5%")
    assert v.status != SupportStatus.supported


def test_context_needs_a_quote_that_anchors_the_statement():
    # no number and almost no word of the statement in the quote: nothing ties the two together
    v = _alloy("The aluminium alloy sheet comprises the balance.", "is provided")
    assert v.status != SupportStatus.supported


def test_context_never_supplies_numbers_or_units():
    v = _alloy("The aluminium alloy comprises Si at 0.1% to 0.8% in weight %.", "0.1% ≤Si≤0.5%")
    assert v.status == SupportStatus.unsupported


def test_quotation_mark_style_does_not_decide_whether_a_quote_is_found():
    from patentflow.schemas import Passage, PatentDocument

    pn, pid = "APP1-NOA", "APP1-NOA:p1"
    text = "An examiner’s amendment to the record appears below. The film is called “dense”."
    passage = Passage(passage_id=pid, publication_number=pn, section="office_action", text=text)
    docs = {
        pn: PatentDocument(publication_number=pn, title="t", provider="test", passages=[passage])
    }
    for quote in (
        "An examiner's amendment to the record appears below.",
        'The film is called "dense".',
    ):
        assert (
            check_fact(fact(quote, quote, pid=pid, pn=pn), docs).status == SupportStatus.supported
        )
    # a different word is still a different quote
    other = "An applicant's amendment to the record appears below."
    assert check_fact(fact(other, other, pid=pid, pn=pn), docs).status != SupportStatus.supported
