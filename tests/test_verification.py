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


# ------------------------------------------------------------------ verifier version 4
# Every passage below is made up for the test. None is copied from a benchmark item
# (docs/evalbench/FAILURE-ANALYSIS-1.md, "Before anyone changes the checker", point 2).


def _judge(passage_text, stmt, quote):
    from patentflow.schemas import Passage, PatentDocument

    p = Passage(passage_id="M:1", publication_number="M", section="description", text=passage_text)
    docs = {"M": PatentDocument(publication_number="M", title="t", provider="t", passages=[p])}
    return check_fact(fact(stmt, quote, pid="M:1", pn="M"), docs)


def _check(v, name):
    return next(c for c in v.checks if c.name == name)


# The version itself is pinned once, further down: `test_verifier_version_is_8`.

# ---- B: the sentence around the quote

FILLER = (
    "A filler alloy is described. The cobalt based filler alloy comprises in weight percentage "
    "(wt. %) of (3.0-5.0)% Cr, (1.5-2.5)% Ti, and cobalt to balance. It is applied as a paste."
)


def test_b_an_abbreviation_does_not_end_the_sentence_around_the_quote():
    from patentflow.pipeline.verification import normalize, quote_context

    context = quote_context(normalize(FILLER), normalize("(1.5-2.5)% Ti"))
    # Before version 4 the context began at "%) of (3.0-5.0)% cr": cut at "wt. ".
    assert context == (
        "the cobalt based filler alloy comprises in weight percentage "
        "(wt. %) of (3.0-5.0)% cr, (1.5-2.5)% ti, and cobalt to balance."
    )


def test_b_the_subject_before_an_abbreviation_reaches_the_verdict():
    v = _judge(
        FILLER,
        "The cobalt based filler alloy comprises in weight percentage (wt. %) of (1.5-2.5)% Ti.",
        "(1.5-2.5)% Ti",
    )
    # Version 8 rule A: the statement is the whole quote with a subject put in front of it,
    # so the best verdict is `partial`. The sentence rule still reaches the verdict's warnings.
    assert v.status == SupportStatus.partial
    assert not _check(v, "no_words_added_before_quote").passed
    assert any("sentence around the quote" in w for w in v.warnings)


@pytest.mark.parametrize(
    "abbreviation",
    ["wt.", "vol.", "e.g.", "i.e.", "fig.", "figs.", "no. 4", "approx.", "ca. 4", "vs.", "et al."],
)
def test_b_each_listed_abbreviation_is_not_a_sentence_end(abbreviation):
    from patentflow.pipeline.verification import quote_context

    sentence = f"the coated membrane {abbreviation} 7 units is rinsed twice."
    passage = f"an earlier sentence. {sentence} a later sentence."
    assert quote_context(passage, "rinsed twice") == sentence


@pytest.mark.parametrize(
    "first_sentence",
    [
        "the sheet is annealed at 400° c.",  # a degree unit really ends a sentence
        "the sheet is heated to 750° f.",
        "the remainder is al.",  # the element, not "et al."
        "the dopant is mg or ca.",  # the element, not "circa"
        "the answer is no.",
        "it is washed once.",
    ],
)
def test_b_a_real_sentence_end_still_ends_the_context(first_sentence):
    from patentflow.pipeline.verification import quote_context

    passage = f"{first_sentence} the coated membrane is rinsed twice. a later sentence."
    assert quote_context(passage, "rinsed twice") == "the coated membrane is rinsed twice."


# ---- A: framing words

BRASS = (
    "The copper alloy has the following constituents: 0.2% ≤Mn≤0.9%, 0.1% ≤Zn≤0.4%, "
    "the remainder being copper."
)


def test_a_framing_words_are_not_counted_as_content():
    # Old rule: terms were copper, alloy, contains, range. The quote is written in symbols, the
    # sentence supplies "copper" and "alloy", and "contains" and "range" are nowhere: 2 of 4.
    v = _judge(BRASS, "The copper alloy contains Mn in the range of 0.2% to 0.9%.", "0.2% ≤Mn≤0.9%")
    assert v.status == SupportStatus.supported
    assert _check(v, "terms_supported").passed
    assert any("sentence around the quote" in w for w in v.warnings)


def test_a_the_basis_of_a_percentage_is_still_content():
    # "by weight" is not said anywhere in the passage. The statement adds it.
    v = _judge(
        BRASS,
        "The copper alloy contains Mn in the range of 0.2% to 0.9% by weight.",
        "0.2% ≤Mn≤0.9%",
    )
    assert v.status == SupportStatus.partial
    assert "weight" in _check(v, "terms_supported").detail


def test_a_a_word_that_changes_the_strength_of_a_claim_is_still_content():
    v = _judge(BRASS, "The copper alloy preferably contains Mn at 0.2% to 0.9%.", "0.2% ≤Mn≤0.9%")
    assert v.status == SupportStatus.partial
    assert "preferably" in _check(v, "terms_supported").detail


def test_a_the_framing_list_is_short_and_holds_no_content_word():
    from patentflow.pipeline import verification

    framing = verification.FRAMING_WORDS
    stems = ("contain", "compris", "includ", "hav", "has", "had", "range")
    assert all(word.startswith(stems) for word in framing), sorted(framing)
    forbidden = {"weight", "mass", "mole", "atomic", "volume", "preferably", "may", "about"}
    assert framing.isdisjoint(forbidden)


def test_a_a_number_that_differs_from_the_quote_is_still_unsupported():
    # 0.4 is in the same sentence (it is the bound for Zn) but not in the quote.
    v = _judge(BRASS, "The copper alloy contains Mn in the range of 0.2% to 0.4%.", "0.2% ≤Mn≤0.9%")
    assert v.status == SupportStatus.unsupported
    assert not _check(v, "numbers_supported").passed


# ---- C: negation

PELLETS = (
    "The pellets were pressed and then sintered at 900° C. Samples were examined by microscopy "
    "after polishing, which did not show pores in the coating. They were stored in dry air."
)
EXAMINED = "Samples were examined by microscopy after polishing"


def test_c_a_negation_copied_from_the_same_sentence_is_partial_not_unsupported():
    # The statement is the whole sentence; the quote covers its first half. The "not" is in the
    # passage, in the same sentence, outside the quote.
    v = _judge(
        PELLETS,
        "Samples were examined by microscopy after polishing, which did not show pores in the "
        "coating.",
        EXAMINED,
    )
    assert v.status == SupportStatus.partial
    assert not _check(v, "negation_consistent").passed
    assert any("negation differs" in w for w in v.warnings)


def test_c_an_added_negation_is_still_unsupported():
    # No "not" anywhere in the sentence that holds the quote: the statement added it.
    v = _judge(
        PELLETS,
        "The pellets were not sintered at 900° C.",
        "The pellets were pressed and then sintered at 900° C.",
    )
    assert v.status == SupportStatus.unsupported


def test_c_a_negation_in_another_sentence_does_not_count():
    passage = "The film was not washed. The film was dried at 80° C. for 2 h in air."
    v = _judge(passage, "The film was not dried at 80° C.", "The film was dried at 80° C.")
    assert v.status == SupportStatus.unsupported


def test_c_a_different_negation_word_does_not_count():
    # The sentence says "not"; the statement says "without".
    v = _judge(PELLETS, "Samples were examined by microscopy without polishing.", EXAMINED)
    assert v.status == SupportStatus.unsupported


def test_c_a_negation_from_the_sentence_is_never_a_pass():
    # The cost of a keyword rule, pinned so nobody reads it as fixed: the "not" of the sentence
    # negates something else, the statement turns the quote round, and the verdict is `partial`
    # (held for review). It must never be `supported`.
    v = _judge(PELLETS, "Samples were not examined by microscopy after polishing.", EXAMINED)
    assert v.status == SupportStatus.partial


# ---- D: a formula that is the subject of the sentence

TITANATE = (
    "The Na2Ti3O7 powder made by this route showed a reversible discharge capacity of "
    "180 mAh/g after 50 cycles. A second batch was discarded."
)
SHOWED = "showed a reversible discharge capacity of 180 mAh/g"
FORMULA_WARNING = (
    "formula taken from the sentence around the quote, not from the quote itself; read the passage"
)


def test_d_a_formula_that_is_the_subject_of_the_sentence_passes_with_a_warning():
    v = _judge(TITANATE, "Na2Ti3O7 showed a reversible discharge capacity of 180 mAh/g.", SHOWED)
    assert _check(v, "formulas_supported").passed
    assert FORMULA_WARNING in v.warnings
    # Version 8 rule A: "Na2Ti3O7" stands in front of the whole quote, so `partial` at best.
    assert v.status == SupportStatus.partial
    assert not _check(v, "no_words_added_before_quote").passed


def test_d_a_changed_formula_is_still_unsupported():
    # Na2Ti3O9 is in neither the quote nor the sentence.
    v = _judge(TITANATE, "Na2Ti3O9 showed a reversible discharge capacity of 180 mAh/g.", SHOWED)
    assert v.status == SupportStatus.unsupported
    assert not _check(v, "formulas_supported").passed
    assert FORMULA_WARNING not in v.warnings


def test_d_a_formula_from_another_sentence_is_still_unsupported():
    passage = (
        "Na2Ti3O7 was bought and used as received. The powder showed a reversible discharge "
        "capacity of 180 mAh/g after 50 cycles."
    )
    v = _judge(passage, "Na2Ti3O7 showed a reversible discharge capacity of 180 mAh/g.", SHOWED)
    assert v.status == SupportStatus.unsupported


def test_d_a_formula_in_the_quote_needs_no_warning():
    quote = "The Na2Ti3O7 powder made by this route showed a reversible discharge capacity"
    v = _judge(TITANATE, "The Na2Ti3O7 powder showed a reversible discharge capacity.", quote)
    assert v.status == SupportStatus.supported
    assert FORMULA_WARNING not in v.warnings


def test_d_a_formula_swapped_for_its_neighbour_in_the_same_place_is_caught_since_version_5():
    # This was the pinned cost of rule D. The quote is about SiO2. The statement gives the same
    # range to Al2O3, which stands later in the same sentence. Version 3 said `unsupported`
    # (formula not in the quote). Version 4 found the formula in the sentence and let it
    # through with a warning. Version 5 says `unsupported` again, by rule E: the statement has
    # Al2O3 exactly where the quote has SiO2, one name exchanged for another.
    # Rule D still passes the formula check here, and the warning is still given: the two
    # rules look at different things, and the stricter one decides.
    passage = (
        "The glass frit powder of the first example contains 5 to 10% SiO2 and 1 to 3% Al2O3. "
        "It is milled for 2 h."
    )
    quote = "The glass frit powder of the first example contains 5 to 10% SiO2"
    v = _judge(
        passage, "The glass frit powder of the first example contains 5 to 10% Al2O3.", quote
    )
    assert v.status == SupportStatus.unsupported
    assert _check(v, "formulas_supported").passed
    assert FORMULA_WARNING in v.warnings
    assert not _check(v, "names_supported").passed


def test_d_former_cost_a_formula_put_in_front_as_the_subject_is_held_back_by_rule_a():
    # What was left of the cost of rule D after version 5. Here the wrong formula is not put in
    # the place of the right one. It is put in FRONT, as a subject the quote does not have.
    # Nothing is exchanged, so rule E has nothing to see, and rule D finds Al2O3 in the
    # sentence. The statement is wrong (the quote's range belongs to SiO2); versions 5 to 7
    # passed it. Version 8 rule A: words in front of the whole quote give `partial`.
    passage = (
        "The frit contains Al2O3 as a second oxide, and SiO2 is present in the milled frit "
        "powder at 5 to 10% by mass. It is sieved for 2 h."
    )
    quote = "is present in the milled frit powder at 5 to 10% by mass"
    v = _judge(passage, "Al2O3 is present in the milled frit powder at 5 to 10% by mass.", quote)
    assert v.status == SupportStatus.partial
    assert not _check(v, "no_words_added_before_quote").passed
    assert FORMULA_WARNING in v.warnings


# ------------------------------------------------------------------ verifier version 5
# A swapped name and a swapped unit in a sentence-long statement. Every sentence below is made
# up for the test; none is a benchmark item. Why version 4 let these through:
# docs/prooflayer/EVAL.md section 7. What version 5 does: docs/evalbench/CHECKER-V5.md.

ANNEAL = (
    "The band gap of the annealed film was computed with DFT and compared with the optical "
    "measurement of the same sample."
)
CHAMBER = (
    "The chamber was held at a pressure of 12 kPa for the whole deposition run and then "
    "cooled slowly."
)
STIRRED = (
    "The slurry was stirred for 30 minutes in air before it was cast on the copper foil and dried."
)
PURITY = (
    "The washed powder reached a purity of 95% after the second step of the process and was "
    "stored dry."
)


def test_verifier_version_is_8():
    from patentflow.pipeline import verification

    assert verification.VERIFIER_VERSION == 8


def test_e_a_swapped_name_in_a_long_statement_is_unsupported():
    # One word differs: GGA where the quote says DFT. 13 of the 14 content words are in the
    # quote, far above the 8 in 10 that `terms_supported` asks for, so version 4 passed it.
    v = _judge(ANNEAL, ANNEAL.replace("DFT", "GGA"), ANNEAL)
    assert v.status == SupportStatus.unsupported
    assert not _check(v, "names_supported").passed
    assert "GGA" in _check(v, "names_supported").detail


def test_f_a_swapped_unit_the_list_does_not_know_is_unsupported():
    # kPa and MPa are not among the eleven units of `UNITS`, so version 4 saw no unit at all.
    v = _judge(CHAMBER, CHAMBER.replace("kPa", "MPa"), CHAMBER)
    assert v.status == SupportStatus.unsupported
    assert not _check(v, "units_supported").passed


def test_f_a_swapped_unit_written_as_a_word_is_unsupported():
    v = _judge(STIRRED, STIRRED.replace("30 minutes", "30 seconds"), STIRRED)
    assert v.status == SupportStatus.unsupported
    assert not _check(v, "units_supported").passed


def test_f_percent_turned_into_ppm_is_unsupported():
    v = _judge(PURITY, PURITY.replace("95%", "95 ppm"), PURITY)
    assert v.status == SupportStatus.unsupported
    assert not _check(v, "units_supported").passed


# ---- E and F: what must NOT be taken for an exchanged word


def test_e_a_name_the_statement_adds_as_its_subject_is_not_an_exchange():
    # "NMC" replaces nothing: the quote starts at "kept". Whether the added subject is
    # allowed is decided by the rule for the sentence around the quote, as before.
    passage = "The NMC cathode kept a capacity of 180 mAh/g after 100 cycles. It was then opened."
    v = _judge(
        passage,
        "The NMC cathode kept a capacity of 180 mAh/g after 100 cycles.",
        "kept a capacity of 180 mAh/g after 100 cycles",
    )
    assert _check(v, "names_supported").passed
    # Version 8 rule A: "The NMC cathode" stands in front of the whole quote, so `partial`.
    assert v.status == SupportStatus.partial
    assert not _check(v, "no_words_added_before_quote").passed


def test_e_two_names_in_another_order_are_not_an_exchange():
    # Both names are in both texts. The line-up sees a word moved, not a word replaced.
    quote = "The NMC and LFP cathodes were cycled at room temperature for the whole test."
    v = _judge(quote, quote.replace("NMC and LFP", "LFP and NMC"), quote)
    assert _check(v, "names_supported").passed
    assert v.status == SupportStatus.supported


@pytest.mark.parametrize(
    ("in_quote", "in_statement"),
    [
        ("PVDF", "PVdF"),  # capitals
        ("GPT-4", "GPT4"),  # a hyphen
        ("CNT", "CNTs"),  # a plural
    ],
)
def test_e_two_spellings_of_one_name_are_not_an_exchange(in_quote, in_statement):
    quote = f"The electrode was coated with a thin layer of {in_quote} before the first cycle."
    v = _judge(quote, quote.replace(in_quote, in_statement), quote)
    assert _check(v, "names_supported").passed
    assert v.status == SupportStatus.supported


def test_f_a_unit_spelled_out_where_the_quote_shortens_it_is_the_same_unit():
    quote = "The slurry was stirred for 30 min in air before it was cast on the copper foil."
    v = _judge(quote, quote.replace("30 min", "30 minutes"), quote)
    assert _check(v, "units_supported").passed
    assert v.status == SupportStatus.supported


def test_f_the_degree_sign_may_stand_apart_from_its_letter():
    quote = "The powder was calcined at 900° C. in a tube furnace under flowing argon."
    v = _judge(quote, quote.replace("900° C.", "900 °C"), quote)
    assert _check(v, "units_supported").passed
    assert v.status == SupportStatus.supported


def test_f_the_small_words_after_a_number_are_not_units():
    # "5 and" against "5 to": a word after the same number changed, but neither is a unit.
    quote = "The layer has a thickness from 5 to 10 nm over the whole area of the wafer."
    v = _judge(quote, quote.replace("from 5 to 10", "between 5 and 10"), quote)
    assert _check(v, "units_supported").passed
    assert v.status == SupportStatus.supported


# ---- E and F: what they cost and what they still miss, pinned so nobody reads it as fixed


def test_f_known_cost_one_letter_is_not_taken_for_a_spelled_out_unit():
    # "h" and "hours" are the same unit, and the rule rejects the statement all the same. One
    # letter is too little to go on: "m" also begins "mm", "min" and "mol". Version 4 already
    # rejected this pair the other way round (statement "2 h", quote "2 hours").
    quote = "The slurry was stirred for 2 h in air before it was cast on the copper foil."
    v = _judge(quote, quote.replace("2 h", "2 hours"), quote)
    assert v.status == SupportStatus.unsupported
    assert "after the number 2" in _check(v, "units_supported").detail


def test_e_known_cost_two_abbreviations_of_one_material_are_taken_for_two_names():
    # NMC and NCM are the same cathode material. A rule that compares letters cannot know.
    quote = "The NMC cathode was cycled at room temperature for the whole test."
    v = _judge(quote, quote.replace("NMC", "NCM"), quote)
    assert v.status == SupportStatus.unsupported


def test_e_two_names_that_trade_roles_are_caught():
    # Both names are in both texts, but each stands in the other's place with the same words
    # between them: the statement says the opposite of the quote.
    quote = "In the second test the NMC cell outperforms the LFP cell at every measured rate."
    v = _judge(
        quote, quote.replace("NMC cell outperforms the LFP", "LFP cell outperforms the NMC"), quote
    )
    assert v.status == SupportStatus.unsupported
    assert not _check(v, "names_supported").passed


def test_e_known_cost_a_list_in_another_order_with_words_between_is_rejected():
    # The price of the test above. Here the order means nothing, the statement is true, and
    # the rule rejects it: the line-up cannot tell a list from a comparison. With the two
    # names side by side ("NMC and LFP cathodes") it is not rejected; see the test further up.
    quote = "Both the NMC cathode and the LFP cathode were cycled at room temperature."
    v = _judge(quote, quote.replace("NMC cathode and the LFP", "LFP cathode and the NMC"), quote)
    assert v.status == SupportStatus.unsupported


def test_e_known_limit_an_ordinary_word_exchanged_for_another_still_passes():
    # "silicon" for "germanium" is as wrong as "GGA" for "DFT". It is written like any other
    # word, and by rules alone it cannot be told from a synonym ("film" for "layer").
    quote = (
        "The germanium wafer was etched in a dilute acid bath and rinsed twice before the "
        "oxide layer was grown on its polished front side."
    )
    v = _judge(quote, quote.replace("germanium", "silicon"), quote)
    assert v.status == SupportStatus.supported


def test_e_known_limit_a_name_written_like_an_ordinary_word_still_passes():
    quote = (
        "The Raman spectrum of the annealed film was recorded at room temperature with a "
        "green laser and a long working distance objective."
    )
    v = _judge(quote, quote.replace("Raman", "Infrared"), quote)
    assert v.status == SupportStatus.supported


def test_e_known_limit_two_words_exchanged_in_a_row_still_pass():
    # "DFT results" became "GGA values": two words in a row, so no single word has a partner.
    quote = (
        "The DFT results for the annealed film were compared with the optical measurement of "
        "the same sample in the second part of the study."
    )
    v = _judge(quote, quote.replace("DFT results", "GGA values"), quote)
    assert v.status == SupportStatus.supported
