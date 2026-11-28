"""Summary sentences are checked against the quotes they cite (`prooflayer.verify.sentences`).

A summary sentence has no quote of its own, so the quote-in-passage step cannot run. What can:
every number, unit, formula, element symbol and name of the sentence must be in a cited quote, and
the sentence may not add a negation. The texts are invented.
"""

from __future__ import annotations

from prooflayer.verify.sentences import check_sentence

Q1 = "The anode layer is annealed at 600 °C for 2 h in argon."
Q2 = "A coating of SiO2 with PVDF binder reduces capacity fade to 5% after 200 cycles."


def reasons(sentence, quotes=(Q1, Q2), **kw):
    r = check_sentence(sentence, list(quotes), **kw)
    assert r.passed == (not r.reasons)
    return r.reasons


def test_a_sentence_built_from_its_quotes_passes():
    assert (
        reasons(
            "The anode layer is annealed at 600 °C for 2 h, and a SiO2 coating with PVDF limits fade to 5%."
        )
        == []
    )


def test_a_changed_number_is_withheld():
    assert any("number" in r for r in reasons("The anode layer is annealed at 650 °C."))


def test_a_changed_unit_is_withheld():
    assert any("unit" in r for r in reasons("The anode layer is annealed at 600 K for 2 h."))


def test_a_changed_formula_is_withheld():
    assert any("formula" in r for r in reasons("A coating of TiO2 reduces capacity fade to 5%."))


def test_a_changed_element_symbol_is_withheld():
    assert any(
        "element" in r
        for r in reasons("The Ge anode layer is annealed at 600 °C.", quotes=(Q1, "The Si anode."))
    )


def test_a_changed_name_is_withheld():
    assert any(
        "name" in r for r in reasons("A coating of SiO2 with PTFE binder reduces fade to 5%.")
    )


def test_an_added_negation_is_withheld():
    assert any("negation" in r for r in reasons("The anode layer is not annealed in argon."))


def test_a_negation_in_the_quote_may_be_repeated():
    q = "The electrolyte is free of fluorine."
    assert reasons("The electrolyte is free of fluorine.", quotes=(q,)) == []


def test_a_number_the_caller_allows_passes():
    s = "Annealing appears in 3 publication(s) at 600 °C."
    assert any("number" in r for r in reasons(s))
    assert reasons(s, number_ok=lambda n, text: n == "3") == []


def test_a_name_the_caller_allows_passes():
    s = "US2024123456A1 anneals the anode layer at 600 °C."
    assert reasons(s, allowed_names={"US2024123456A1"}) == []


def test_no_quotes_means_withheld():
    assert reasons("Anything at all.", quotes=()) != []


def test_a_number_moved_to_another_unit_is_withheld():
    # Both 2 and "min" occur in the quotes, but never as "2 min": the sentence says 2 minutes
    # where the quote says 2 h.
    quotes = (Q1, "The slurry is stirred for 30 min.")
    assert any(
        "quantity" in r for r in reasons("The anode layer is annealed for 2 min.", quotes=quotes)
    )


def test_a_changed_time_unit_is_withheld():
    q = ("The film is dried for 12 hours.",)
    assert any("quantity" in r for r in reasons("The film is dried for 12 minutes.", quotes=q))
    assert reasons("The film is dried for 12 hours.", quotes=q) == []


def test_a_unit_spelled_two_ways_still_passes():
    q = ("The film is dried for 12 hours at 80 °C.",)
    assert reasons("The film is dried for 12 h at 80°C.", quotes=q) == []


def test_a_unit_written_once_for_a_list_covers_its_numbers():
    q = ("Calcination lasts between 1 and 30, in particular 1 to 20, preferably 1 to 10 hours.",)
    assert reasons("Calcination lasts 1 to 30 hours.", quotes=q) == []
    assert any("quantity" in r for r in reasons("Calcination lasts 1 to 30 minutes.", quotes=q))


def test_degrees_written_as_a_word():
    q = ("The layer is deposited at about 400 degrees C. to about 450 degrees C.",)
    assert reasons("The layer is deposited at about 400° C. to about 450° C.", quotes=q) == []
    q = ("A range between about 200 degrees Celsius and about 300 degrees Celsius.",)
    assert reasons("A range of about 200° C. to about 300° C.", quotes=q) == []
