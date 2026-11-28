"""Version 7 of the support checker: spliced quotes (owner ruling 2026-11-28) and an added last mark.

Each rule has a case it must now accept and cases that look close but change the meaning, which it
must still hold back. The texts are invented; no patent is quoted. The ruling is in
datasets/patent-gate-v1/GUIDE.md (version 1.1); the measurements in docs/evalbench/CHECKER-V7.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

from prooflayer.verify.rules import VERIFIER_VERSION, check_support, splice_pieces

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks" / "evalbench"))
from checker_versions import frozen_source, module_from_source  # noqa: E402

V6 = module_from_source("rules_v6_for_v7_test", frozen_source(6))
V7 = module_from_source("rules_v7_for_v7_test", frozen_source(7))


def status(statement, quote, passage):
    return check_support(statement, quote, passage).status.value


def v6_status(statement, quote, passage):
    return V6.check_support(statement, quote, passage).status.value


def test_live_version_is_8_and_the_frozen_copy_is_7():
    # Version 7 itself is pinned in its frozen copy; the live file is version 8 (rule A,
    # tests/test_verifier_v8.py).
    assert VERIFIER_VERSION == 8
    assert V7.VERIFIER_VERSION == 7


# --- T: a last full stop or semicolon the model added is not content
def test_t_added_full_stop_is_ignored():
    passage = "The coating is applied by spraying, although other methods may be used."
    quote = "The coating is applied by spraying."
    assert v6_status(quote, quote, passage) == "unsupported"
    assert status(quote, quote, passage) == "supported"


def test_t_a_changed_word_before_the_mark_is_still_not_found():
    passage = "The coating is applied by spraying, although other methods may be used."
    quote = "The coating is applied by dipping."
    assert status(quote, quote, passage) == "unsupported"


# --- S: pieces of one passage, verbatim, in order, the left-out part limiting nothing
RANGE = (
    "The firing temperature is preferably 50 °C or more, more preferably 80 °C or more, "
    "even more preferably 120 °C or more."
)


def test_s_dropped_alternative_is_accepted():
    quote = "The firing temperature is even more preferably 120 °C or more."
    assert v6_status(quote, quote, RANGE) == "unsupported"
    r = check_support(quote, quote, RANGE)
    assert r.status.value == "supported"
    assert any("pieces" in w for w in r.warnings)


def test_s_pieces_out_of_order_fail():
    quote = "even more preferably 120 °C or more, The firing temperature is"
    assert status(quote, quote, RANGE) == "unsupported"


def test_s_a_changed_number_still_fails():
    quote = "The firing temperature is even more preferably 150 °C or more."
    assert status(quote, quote, RANGE) == "unsupported"


def test_s_a_number_may_not_be_joined_to_another_numbers_bound():
    # "less than 5" + "00 nm" style joins are impossible on whole tokens; and a number at the
    # inner edge of a piece would take its bound or unit from somewhere else.
    passage = "The particles have a size of less than 10 μm. The film is 300 nm thick."
    quote = "The particles have a size of less than 300 nm thick"
    assert status(quote, quote, passage) == "unsupported"


def test_s_left_out_negation_or_limit_fails():
    for left_out in ("not ", "only ", "in one example, ", "in comparative example 1, "):
        passage = f"The binder is {left_out}cured at room temperature for two hours in air."
        quote = "The binder is cured at room temperature for two hours in air."
        assert status(quote, quote, passage) == "unsupported", left_out


def test_s_left_out_comparison_sign_fails():
    passage = "The layers have an energy order of the absorbing layer < the transport layer < the metal layer."
    quote = "The layers have an energy order of the absorbing layer the transport layer the metal layer."
    assert status(quote, quote, passage) == "unsupported"


def test_s_more_than_three_pieces_fail():
    passage = "Alpha beta gamma delta, one; epsilon zeta eta theta, two; iota kappa lambda mu, three; nu xi omicron pi."
    quote = "Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi."
    assert status(quote, quote, passage) == "unsupported"


def test_s_piece_of_one_or_two_words_fails():
    passage = (
        "The mixture of the first powder and the second powder is pressed at 20 MPa into a pellet."
    )
    quote = "The mixture is pressed at 20 MPa into a pellet."
    assert splice_pieces("the mixture is pressed at 20 mpa into a pellet", passage.lower()) is None
    assert status(quote, quote, passage) == "unsupported"


def test_s_a_word_changed_inside_a_piece_fails():
    passage = "The deposits are bound to the walls by the silicon binder, which is cured."
    quote = "The deposits are bound to the walls by a silicon binder."
    assert status(quote, quote, passage) == "unsupported"


def test_s_statement_checks_still_run_on_the_joined_quote():
    # The quote is a valid splice, but the statement gives a number the quote does not.
    quote = "The firing temperature is even more preferably 120 °C or more."
    statement = "The firing temperature is even more preferably 150 °C or more."
    assert status(statement, quote, RANGE) == "unsupported"


def test_contiguous_quotes_are_unchanged():
    quote = "more preferably 80 °C or more"
    assert status(quote, quote, RANGE) == v6_status(quote, quote, RANGE) == "supported"


# --- P: earlier work named in the passage before the quote, and not in the statement
PRIOR = (
    "Conventionally, the powder is calcined at 900 °C for 5 hours in air. This consumes much energy. "
    "In the present method, the powder is calcined at 600 °C for 2 hours in nitrogen."
)


def test_p_earlier_work_before_the_quote_holds_the_fact_back():
    quote = "the powder is calcined at 900 °C for 5 hours in air"
    assert v6_status(quote, quote, PRIOR) == "supported"
    r = check_support(quote, quote, PRIOR)
    assert r.status.value == "partial"
    assert next(c for c in r.checks if c.name == "earlier_work_named").passed is False


def test_p_a_statement_that_names_the_earlier_work_is_not_held_back_by_rule_p():
    quote = "the powder is calcined at 900 °C for 5 hours in air"
    statement = "Conventionally, the powder is calcined at 900 °C for 5 hours in air."
    assert V7.check_support(statement, quote, PRIOR).status.value == "supported"
    # Version 8 rule A: "Conventionally" stands in front of the whole quote, so `partial`.
    # Rule P itself still gives no warning: the statement names the earlier work.
    v = check_support(statement, quote, PRIOR)
    assert v.status.value == "partial"
    assert not next(c for c in v.checks if c.name == "no_words_added_before_quote").passed
    assert "the quote may describe earlier work; read the passage" not in v.warnings


def test_p_earlier_work_named_only_after_the_quote_does_not_hold_it_back():
    passage = (
        "The powder is calcined at 600 °C for 2 hours in nitrogen. This is unlike the prior art."
    )
    quote = "The powder is calcined at 600 °C for 2 hours in nitrogen"
    assert status(quote, quote, passage) == "supported"


def test_p_a_publication_number_counts_as_earlier_work():
    passage = (
        "KR 20200051931 teaches that lithium oxide is produced by thermal decomposition at 500 °C."
    )
    quote = "lithium oxide is produced by thermal decomposition at 500 °C"
    assert status(quote, quote, passage) == "partial"


# --- S: a closed group may not be cut to some of its members
def test_s_members_left_out_of_a_closed_group_fail():
    # "consisting of" names the whole group; cut to one member, the quote says the group IS that
    # member (the owner labelled two such facts `partial`, patent-chem-v1).
    passage = (
        "The filler is selected from the group consisting of: (a) silica particles; "
        "(b) alumina particles of 10 nm or more; and (c) combinations thereof."
    )
    quote = "The filler is selected from the group consisting of: (b) alumina particles of 10 nm or more"
    assert status(quote, quote, passage) == "unsupported"


def test_s_a_dropped_broader_range_is_still_accepted():
    passage = "The layer is formed to a thickness of about 5 Å to about 40 Å, such as about 20 Å to about 25 Å."
    quote = "The layer is formed to a thickness of about 20 Å to about 25 Å."
    assert status(quote, quote, passage) == "supported"


def test_p_the_application_describing_itself_is_not_earlier_work():
    passage = (
        "The present disclosure discloses a preparation method of a hard carbon anode material."
    )
    quote = "a preparation method of a hard carbon anode material"
    assert status(quote, quote, passage) == "supported"


def test_p_a_statement_that_cites_its_source_passes():
    passage = "Several models have been proposed. In [47] a hidden Markov model for disease progression is proposed."
    quote = "In [47] a hidden Markov model for disease progression is proposed."
    assert status(quote, quote, passage) == "supported"
