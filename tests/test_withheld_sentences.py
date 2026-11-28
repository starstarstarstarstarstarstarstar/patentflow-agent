"""Summary sentences that cite allowed facts but say something no cited quote says are WITHHELD
and shown in the report with the reasons (`patentflow.pipeline.synthesis.validate_sentences`)."""

from __future__ import annotations

from patentflow.pipeline.synthesis import validate_sentences
from patentflow.schemas import CitedSentence, Synthesis

QUOTES = {
    "F_a": "The film is dried for 12 hours at 80 °C.",
    "F_b": "The binder is PVDF.",
}
PUBS = {"F_a": "US2024000001A1", "F_b": "US2024000002A1"}


def split(*sentences):
    return validate_sentences(list(sentences), QUOTES, names=PUBS, theme="Drying")


def test_a_backed_sentence_is_kept():
    kept, dropped, held = split(
        CitedSentence(
            text="US2024000001A1 dries the film for 12 h at 80 °C (F_a) with a PVDF binder (F_b).",
            fact_ids=["F_a", "F_b"],
        )
    )
    assert (len(kept), dropped, held) == (1, 0, [])


def test_a_sentence_with_a_changed_quantity_is_withheld_with_reasons():
    kept, dropped, held = split(
        CitedSentence(text="The film is dried for 12 minutes at 80 °C.", fact_ids=["F_a"])
    )
    assert kept == [] and dropped == 0
    assert held[0].theme == "Drying" and held[0].fact_ids == ["F_a"]
    assert any("quantity" in r for r in held[0].reasons)


def test_a_bad_citation_is_still_dropped_not_withheld():
    kept, dropped, held = split(
        CitedSentence(text="The film is dried for 12 hours.", fact_ids=["F_zzz"]),
        CitedSentence(text="The film is dried for 12 hours.", fact_ids=[]),
    )
    assert (kept, dropped, held) == ([], 2, [])


def test_old_runs_load_with_no_withheld_sentences():
    assert Synthesis.model_validate({"themes": []}).withheld_sentences == []
