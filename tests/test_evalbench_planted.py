"""Planted faults: one known change to a sentence, made by plain rules.

Each test states the sentence, the kind of fault and the exact statement that must come out.
Nothing here needs a model, a file or the network.
"""

from __future__ import annotations

import pytest

from evalbench import planted
from evalbench.planted import FAULT_KINDS, find_entities, plant, sentences, stable_rank


def test_number_fault_changes_one_number_and_nothing_else() -> None:
    out = plant("number", "The film was annealed for 30 minutes in air.")
    assert out is not None
    assert out.statement == "The film was annealed for 31 minutes in air."
    assert (out.changed_from, out.changed_to) == ("30", "31")


def test_number_fault_keeps_the_number_of_digits_at_nine() -> None:
    # 9 + 1 would be "10": one more digit, easy to spot by length alone. So 9 goes down.
    out = plant("number", "The gap is 1.9 eV for the cubic phase.")
    assert out is not None
    assert out.statement == "The gap is 1.8 eV for the cubic phase."


def test_number_fault_leaves_citations_figures_and_years_alone() -> None:
    # [12] is a reference, "Fig. 3" a pointer, 2019 a year: changing them plants no fault in
    # what the sentence SAYS. With no other number there is nothing to plant.
    assert plant("number", "As shown in Fig. 3, the method of Smith [12] from 2019 fails.") is None


def test_number_fault_never_lands_on_a_number_already_in_the_sentence() -> None:
    # 30 -> 31 would repeat the other number; a checker that only asks "is 31 somewhere in
    # the quote?" would then pass a real fault for a silly reason. Take the next number.
    out = plant("number", "We used 30 samples and 31 controls in total.")
    assert out is not None
    assert out.statement == "We used 30 samples and 32 controls in total."


def test_unit_fault_swaps_the_unit_and_keeps_the_number() -> None:
    out = plant("unit", "The layer is 50 nm thick after deposition.")
    assert out is not None
    assert out.statement == "The layer is 50 μm thick after deposition."
    assert (out.changed_from, out.changed_to) == ("nm", "μm")


def test_unit_fault_does_not_take_an_initial_for_a_unit() -> None:
    # "2020 W. Smith": W is somebody's initial, not watts.
    assert plant("unit", "In 2020 W. Smith repeated the measurement with care.") is None


def test_entity_fault_swaps_one_name_for_another_from_the_same_paper() -> None:
    out = plant(
        "entity",
        "The DFT results agree with experiment.",
        entities=("DFT", "GGA", "PBE"),
    )
    assert out is not None
    assert out.statement == "The GGA results agree with experiment."
    assert (out.changed_from, out.changed_to) == ("DFT", "GGA")


def test_entity_fault_skips_a_name_the_sentence_already_holds() -> None:
    out = plant(
        "entity",
        "The DFT and GGA results agree with experiment.",
        entities=("DFT", "GGA", "PBE"),
    )
    assert out is not None
    assert out.statement == "The PBE and GGA results agree with experiment."


def test_entity_fault_needs_a_second_name() -> None:
    assert plant("entity", "The DFT results agree.", entities=("DFT",)) is None


def test_negation_fault_adds_not() -> None:
    out = plant("negation", "The model is trained on the full dataset.")
    assert out is not None
    assert out.statement == "The model is not trained on the full dataset."


def test_negation_fault_removes_not() -> None:
    out = plant("negation", "The estimate cannot be improved by more data.")
    assert out is not None
    assert out.statement == "The estimate can be improved by more data."
    out = plant("negation", "The two phases are not stable at room temperature.")
    assert out is not None
    assert out.statement == "The two phases are stable at room temperature."


def test_negation_fault_leaves_a_sentence_with_another_negation_alone() -> None:
    # "is not" added next to "never" makes a double negative nobody can score.
    assert plant("negation", "The bound is never reached without extra terms.") is None


def test_added_condition_goes_before_the_full_stop() -> None:
    out = plant("added_condition", "The yield increases with temperature.", pick=0)
    assert out is not None
    assert out.statement == f"The yield increases with temperature, {planted.CONDITIONS[0]}."
    assert out.changed_from == ""


def test_added_condition_takes_a_different_clause_for_a_different_pick() -> None:
    a = plant("added_condition", "The yield increases with temperature.", pick=0)
    b = plant("added_condition", "The yield increases with temperature.", pick=1)
    assert a is not None and b is not None and a.statement != b.statement


@pytest.mark.parametrize("kind", FAULT_KINDS)
def test_a_planted_statement_is_never_the_sentence_itself(kind: str) -> None:
    sentence = "The DFT gap is 30 nm wide and is stable."
    out = plant(kind, sentence, entities=("DFT", "PBE"))
    assert out is not None and out.statement != sentence and out.kind == kind


def test_an_unknown_kind_is_an_error() -> None:
    with pytest.raises(ValueError, match="unknown fault kind"):
        plant("spelling", "The model is trained.")


def test_sentences_are_exact_pieces_of_the_text() -> None:
    text = (
        "Intro words. The first usable sentence has enough words to be kept by the rule. "
        "Short one. The second usable sentence also has enough words to be kept, see Fig. 2 "
        "for details."
    )
    found = sentences(text)
    assert [text[a:b] for a, b in found] == [
        "The first usable sentence has enough words to be kept by the rule.",
        "The second usable sentence also has enough words to be kept, see Fig. 2 for details.",
    ]


def test_sentences_drop_formula_debris_and_reference_entries() -> None:
    debris = "The sum x = y + z ∑ ∫ α β γ δ ε ζ η θ over k of f g h is then equal to a b c d."
    reference = "J. K. Smith and A. B. Jones, Journal of Physical Results of Many Things 12, 345."
    cut = "The value was measured (see the second appendix for the whole list of the values."
    assert sentences(f"{debris} {reference} {cut}") == []


def test_entities_are_names_with_two_capitals_in_order_of_first_use() -> None:
    text = "DFT and the GGA were used. Then DFT again, with BaZrS3 and Table II."
    assert find_entities(text) == ["DFT", "GGA", "BaZrS3"]


def test_stable_rank_is_the_same_every_time_and_differs_by_seed() -> None:
    assert stable_rank("a", "text") == stable_rank("a", "text")
    assert stable_rank("a", "text") != stable_rank("b", "text")


# ---- Found by READING the first build of datasets/papers-mini-v0, before any checker ran.
# Each of these planted a "fault" that was no fault in what the sentence says.


def test_number_fault_leaves_every_number_of_a_reference_list_alone() -> None:
    # First build: "[11, 40, 47]" became "[11, 41, 47]". The rule looked only at the ONE
    # character in front of a number, and in front of 40 there is a space, not a bracket.
    sentence = "This protects the mental health of adolescents [11, 40, 47] in most cases."
    assert plant("number", sentence) is None
    ranged = "The compound has an exceptional stability[1, 11– 13] in the 3 phases studied."
    out = plant("number", ranged)
    assert out is not None and (out.changed_from, out.changed_to) == ("3", "4")


def test_unit_fault_needs_a_number_that_stands_alone() -> None:
    # First build: "GPT-4V" became "GPT-4mV". The 4 belongs to a name, V is not volts.
    assert plant("unit", "We use GPT-4V [59] twice to write the summaries of each clip.") is None


def test_a_one_letter_unit_needs_a_space_before_it() -> None:
    # First build: "202K video clips" (K = thousand) became "202°C video clips".
    assert plant("unit", "The tuning set holds 202K video clips of several scenes.") is None
    out = plant("unit", "The sample was cooled to 202 K before the measurement.")
    assert (
        out is not None
        and out.statement == "The sample was cooled to 202 °C before the measurement."
    )


def test_a_caption_is_not_a_sentence_of_the_body() -> None:
    caption = "Table 3: Prediction performance when the small model is replaced by the large model."
    assert sentences(caption) == []
