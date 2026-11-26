"""The ProofLayer adapter answers "does this quote back this statement?" with the engine alone.

Before build step 16 only the PatentFlow adapter could judge a support item, so a dataset of
support items could not be run against the engine without PatentFlow in between.
No model, no embedder, no store: judging an item needs none of them.
"""

from evalbench.adapters.prooflayer import ProofLayerAdapter
from evalbench.schema import Origin, SupportItem

PASSAGE = "The film was annealed for 30 minutes in air. It was then cooled to room temperature."
QUOTE = "The film was annealed for 30 minutes in air."


def item(statement: str, *, quote: str = QUOTE, passage: str | None = PASSAGE) -> SupportItem:
    return SupportItem(
        item_id="t1",
        doc_id="D1",
        passage_id="D1:p1",
        family_id="D1",
        statement=statement,
        quote=quote,
        passage_text=passage,
        origin=Origin(kind="constructed", source="this test", produced_by="this test"),
    )


def judge(tmp_path, support_item: SupportItem) -> str:
    return ProofLayerAdapter(cache=tmp_path / "cache").judge_support(support_item).label.value


def test_a_statement_that_repeats_its_quote_is_supported(tmp_path) -> None:
    assert judge(tmp_path, item(QUOTE)) == "supported"


def test_a_changed_number_is_not_supported(tmp_path) -> None:
    verdict = ProofLayerAdapter(cache=tmp_path / "cache").judge_support(
        item("The film was annealed for 31 minutes in air.")
    )
    assert verdict.label.value != "supported"
    assert verdict.detail.startswith("failed: ")  # the engine's own reason, for an error list


def test_a_quote_that_is_not_in_the_passage_fails_the_quote_check(tmp_path) -> None:
    # The rules call this "unsupported", with the failed check named: `invalid_citation` is
    # kept for "nothing at the cited address". PatentFlow's adapter gives the same answer on
    # both of its paths (checked by hand in build step 16), so this pins what the rules do.
    verdict = ProofLayerAdapter(cache=tmp_path / "cache").judge_support(
        item(QUOTE, quote="The film was never annealed.")
    )
    assert verdict.label.value == "unsupported"
    assert "quote_in_passage" in verdict.detail


def test_no_passage_at_the_address_is_an_invalid_citation(tmp_path) -> None:
    assert judge(tmp_path, item(QUOTE, passage=None)) == "invalid_citation"
    assert judge(tmp_path, item(QUOTE, passage="")) == "invalid_citation"
