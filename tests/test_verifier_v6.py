"""Version 6 of the support checker: four loosenings that keep the meaning, on made-up text.

Each rule has a case it must now accept and a case that looks close but changes the meaning,
which it must still hold back. The texts are invented; no patent is quoted. Background:
benchmarks/VERIFIER-V6.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

from patentflow.pipeline.verification import PROSECUTION_LABEL_WORDS, PROSECUTION_LABEL_WORDS_V5
from prooflayer.verify.rules import VERIFIER_VERSION, check_support

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks" / "evalbench"))
from checker_versions import frozen_source, module_from_source  # noqa: E402

V5 = module_from_source("rules_v5_for_test", frozen_source(5))


def status(statement, quote, passage, labels=frozenset()):
    return check_support(statement, quote, passage, labels).status.value


def v5_status(statement, quote, passage, labels=frozenset()):
    return V5.check_support(statement, quote, passage, labels).status.value


V6 = module_from_source("rules_v6_for_test", frozen_source(6))
V7 = module_from_source("rules_v7_for_v6_test", frozen_source(7))


def test_version_is_at_least_6():
    # Version 7 keeps every version 6 rule; the one case it reverses is marked below.
    assert VERIFIER_VERSION >= 6


# --- G: a bracket the model left out of a copied sentence is not content
BRACKET_PASSAGE = (
    "The resin may be applied from a dispenser (for example a nozzle, a roller, or a stencil). "
    "Of these, the nozzle is preferred."
)


def test_g_dropped_bracket_is_found():
    quote = (
        "The resin may be applied from a dispenser (for example a nozzle, a roller, or a stencil."
    )
    assert v5_status(quote, quote, BRACKET_PASSAGE) == "unsupported"
    assert status(quote, quote, BRACKET_PASSAGE) == "supported"


def test_g_full_stop_where_the_source_goes_on():
    # Version 6 refused this. Version 7 (rule T) reverses it on purpose: the model's added last
    # full stop is not content, and a quote may end before the source sentence does
    # (docs/evalbench/CHECKER-V7.md). The text up to the mark must still be in the passage.
    passage = "A layer comprising: a core of silica; and a shell of alumina around the core."
    quote = "A layer comprising: a core of silica."
    assert V6.check_support(quote, quote, passage).status.value == "unsupported"
    assert status(quote, quote, passage) == "supported"


# --- H: a whole claim element, with the words of the claim's preamble
CLAIM = (
    "8. A method of manufacturing a glazed ceramic floor tile, comprising: mixing a clay powder with water; "
    "pressing the mixture into a mould; and firing the pressed mixture in a kiln."
)


def test_h_claim_element_with_its_preamble():
    statement = "A method of manufacturing a glazed ceramic floor tile comprises pressing the mixture into a mould"
    quote = "pressing the mixture into a mould"
    assert v5_status(statement, quote, CLAIM) != "supported"
    assert V7.check_support(statement, quote, CLAIM).status.value == "supported"
    # Version 8 rule A: the preamble stands in front of the whole quote, so `partial` at best.
    v = check_support(statement, quote, CLAIM)
    assert v.status.value == "partial"
    assert not next(c for c in v.checks if c.name == "no_words_added_before_quote").passed


def test_h_part_of_an_element_is_not_enough():
    statement = (
        "A method of manufacturing a glazed ceramic floor tile comprises pressing the mixture"
    )
    assert status(statement, "pressing the mixture", CLAIM) != "supported"


def test_h_words_from_another_element_are_not_the_preamble():
    # "clay", "powder" and "water" are in the claim, but in the FIRST element, not the preamble.
    statement = (
        "A ceramic tile made from clay powder and water comprises pressing the mixture into a mould"
    )
    assert status(statement, "pressing the mixture into a mould", CLAIM) != "supported"


# --- I: the element of a formula the sentence names as its subject
OXIDE = (
    "The particles of ZnO have a round shape with a diameter of 5-15 nm and are aggregated "
    "with an aggregate size of 500-900 nm."
)


def test_i_subject_formula_from_the_sentence():
    statement = "The particles of ZnO are aggregated with an aggregate size of 500-900 nm"
    quote = "and are aggregated with an aggregate size of 500-900 nm"
    assert v5_status(statement, quote, OXIDE) != "supported"
    assert status(statement, quote, OXIDE) == "supported"


def test_i_other_formula_stays_held_back():
    statement = "The particles of CuO are aggregated with an aggregate size of 500-900 nm"
    quote = "and are aggregated with an aggregate size of 500-900 nm"
    assert status(statement, quote, OXIDE) != "supported"


# --- J: "not limited to" and "without prejudice" do not negate anything
def test_j_not_limited_to_is_not_a_negation():
    passage = "Suitable solvents include, but are not limited to, water, ethanol and acetone."
    statement = "Suitable solvents include water, ethanol and acetone"
    quote = "Suitable solvents include, but are not limited to, water, ethanol and acetone"
    assert v5_status(statement, quote, passage) == "partial"
    assert status(statement, quote, passage) == "supported"


def test_j_without_prejudice_is_not_a_negation():
    passage = "Claims 1-20 have been cancelled without prejudice and new claims 21-30 are added."
    statement = "Claims 1-20 have been cancelled and new claims 21-30 are added"
    quote = "Claims 1-20 have been cancelled without prejudice and new claims 21-30 are added"
    assert status(statement, quote, passage) == "supported"


def test_j_a_real_negation_still_counts():
    passage = "The coating is not suitable for use above 300 C, and is not limited to one layer."
    statement = "The coating is suitable for use above 300 C"
    quote = "The coating is not suitable for use above 300 C"
    assert status(statement, quote, passage) != "supported"


# --- K: "adding" and "added" are one word
NOTE = "[Claim 4 as amended by this paper. Added: porous | layer. Deleted: dense]"


def test_k_verb_forms_match():
    statement = "Claim 4 was amended by adding 'porous' and 'layer' and deleting 'dense'."
    assert v5_status(statement, NOTE, NOTE, PROSECUTION_LABEL_WORDS_V5) == "partial"
    assert status(statement, NOTE, NOTE, PROSECUTION_LABEL_WORDS) == "supported"


def test_k_a_different_word_is_still_missing():
    statement = "Claim 4 was amended by removing 'porous' and 'layer' and inserting 'dense'."
    assert status(statement, NOTE, NOTE, PROSECUTION_LABEL_WORDS) != "supported"


# --- L: in a prosecution run "claims" names what the numbers count
def test_l_claims_is_a_label_word_in_prosecution():
    listing = "1. - 30. (Canceled)"
    assert status("Claims 1-30 were canceled.", listing, listing, PROSECUTION_LABEL_WORDS) == (
        "supported"
    )
    assert status("Claims 1-30 were canceled.", listing, listing) != "supported"  # not in landscape


def test_l_numbers_still_have_to_match():
    listing = "1. - 30. (Canceled)"
    assert status("Claims 1-31 were canceled.", listing, listing, PROSECUTION_LABEL_WORDS) == (
        "unsupported"
    )
