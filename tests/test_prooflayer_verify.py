"""The rule-based checker behind the engine's `Verifier` interface (`prooflayer.verify`).

Two kinds of test:

- made-up text, where the right answer is known by reading the test;
- the 200 real benchmark items, where the engine's verifier must give the verdict PatentFlow's
  `check_fact` gives, and every quote it places must read back as the quote.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from prooflayer_fakes import BlockChunker, TextParser

from evalbench.adapters import load_adapter
from evalbench.io import read_jsonl
from evalbench.schema import SupportItem
from prooflayer.interfaces import Verifier
from prooflayer.models import Chunk, Claim, Evidence, SourceSpan, SupportStatus
from prooflayer.verify import RuleVerifier, check_support
from prooflayer.verify.locate import find_quote, normalized_with_origins
from prooflayer.verify.rule_verifier import WHOLE_CHUNK_WARNING
from prooflayer.verify.rules import normalize

REAL = Path(__file__).resolve().parents[1] / "datasets" / "patent-chem-v1"

TEXT = (
    "# Method\n\n"
    "The slurry was stirred for 2 hours\nand   filtered. It was then dried at 300 °C.\n\n"
    "The yield was “about 5 g” of white powder."
    "\f"
    "The powder was not washed."
)


def parsed():
    document = TextParser().parse(TEXT.encode(), source_name="made-up.txt")
    chunks = BlockChunker().chunk(document)
    return document, {c.chunk_id: c for c in chunks}, chunks


def claim(statement: str, *quotes: tuple[Chunk, str]) -> Claim:
    return Claim(
        claim_id="clm-1",
        statement=statement,
        evidence=[
            Evidence(chunk_id=c.chunk_id, document_id=c.document_id, quote=q) for c, q in quotes
        ],
    )


def check(claim: Claim, name: str):
    return next(c for c in claim.checks if c.name == name)


def test_it_fits_the_verifier_interface_and_names_its_version():
    verifier = RuleVerifier()
    assert isinstance(verifier, Verifier)
    assert verifier.name == "rules/8"


def test_a_backed_statement_is_supported_and_its_quote_reads_back_from_the_page():
    document, known, chunks = parsed()
    # The quote has one space where the document has a line break and three spaces.
    draft = claim(
        "The slurry was stirred for 2 hours.", (chunks[0], "stirred for 2 hours and filtered")
    )
    checked = RuleVerifier().verify(draft, known)
    assert checked.support is SupportStatus.supported
    assert checked.verifier == "rules/8"
    (span,) = checked.evidence[0].spans
    # The span points at the ORIGINAL characters, line break and extra spaces included.
    assert document.span_text(span) == "stirred for 2 hours\nand   filtered"
    assert [c.name for c in checked.checks] == [
        "citation_exists",
        "quote_in_passage",
        "numbers_supported",
        "units_supported",
        "terms_supported",
        "formulas_supported",
        "negation_consistent",
        "names_supported",  # version 5, rule E: last, so the older checks keep their places
        "earlier_work_named",  # version 7, rule P: after it, for the same reason
        "no_words_added_before_quote",  # version 8, rule A: last, for the same reason
    ]


def test_a_changed_number_is_unsupported():
    _, known, chunks = parsed()
    checked = RuleVerifier().verify(
        claim("The slurry was stirred for 3 hours.", (chunks[0], "stirred for 2 hours")), known
    )
    assert checked.support is SupportStatus.unsupported
    assert not check(checked, "numbers_supported").passed
    # The quote itself is real, so it is still placed: a reader can see what was misread.
    assert checked.evidence[0].located


def test_a_quote_that_is_not_in_the_chunk_is_unsupported_and_gets_no_position():
    _, known, chunks = parsed()
    checked = RuleVerifier().verify(
        claim("The slurry was stirred for 2 hours.", (chunks[0], "stirred for 2 hours overnight")),
        known,
    )
    assert checked.support is SupportStatus.unsupported
    assert not check(checked, "quote_in_passage").passed
    assert checked.evidence[0].spans == []


def test_an_unknown_chunk_is_an_invalid_citation():
    _, known, chunks = parsed()
    ghost = Evidence(chunk_id="chk-nowhere", document_id=chunks[0].document_id, quote="stirred")
    draft = Claim(claim_id="clm-1", statement="It was stirred.", evidence=[ghost])
    checked = RuleVerifier().verify(draft, known)
    assert checked.support is SupportStatus.invalid_citation
    assert not check(checked, "citation_exists").passed


def test_a_chunk_of_another_document_is_an_invalid_citation():
    _, known, chunks = parsed()
    wrong = Evidence(chunk_id=chunks[0].chunk_id, document_id="doc-other", quote="stirred")
    draft = Claim(claim_id="clm-1", statement="It was stirred.", evidence=[wrong])
    checked = RuleVerifier().verify(draft, known)
    assert checked.support is SupportStatus.invalid_citation
    assert "doc-other" in check(checked, "citation_exists").detail


def test_a_claim_with_no_quote_is_unsupported():
    checked = RuleVerifier().verify(Claim(claim_id="clm-1", statement="It was stirred."), {})
    assert checked.support is SupportStatus.unsupported
    assert not check(checked, "has_evidence").passed


def test_positions_that_come_in_with_the_claim_are_thrown_away():
    # A generator could hand in a quote with a made-up position. The verifier works the
    # position out again from the stored text and never keeps what it was given.
    document, known, chunks = parsed()
    made_up = SourceSpan(document_id=document.document_id, page_number=2, char_start=0, char_end=5)
    draft = Claim(
        claim_id="clm-1",
        statement="The slurry was stirred for 2 hours.",
        evidence=[
            Evidence(
                chunk_id=chunks[0].chunk_id,
                document_id=document.document_id,
                quote="stirred for 2 hours",
                spans=[made_up],
            )
        ],
    )
    checked = RuleVerifier().verify(draft, known)
    (span,) = checked.evidence[0].spans
    assert span.page_number == 1
    assert document.span_text(span) == "stirred for 2 hours"

    lie = draft.model_copy(
        update={"evidence": [draft.evidence[0].model_copy(update={"quote": "boiled for 9 days"})]}
    )
    assert RuleVerifier().verify(lie, known).evidence[0].spans == []


def test_curly_quotation_marks_in_the_document_do_not_hide_a_quote():
    document, known, chunks = parsed()
    checked = RuleVerifier().verify(
        claim("The yield was about 5 g.", (chunks[1], 'yield was "about 5 g"')), known
    )
    assert checked.support is SupportStatus.supported
    (span,) = checked.evidence[0].spans
    assert document.span_text(span) == "yield was “about 5 g”"


# ---- several quotes for one statement


def test_with_two_quotes_the_best_single_quote_decides_and_the_check_says_which():
    _, known, chunks = parsed()
    checked = RuleVerifier().verify(
        claim(
            "The slurry was stirred for 2 hours.",
            (chunks[1], "white powder"),
            # The quote holds the subject: version 8 rule A holds back a quote without it.
            (chunks[0], "The slurry was stirred for 2 hours"),
        ),
        known,
    )
    assert checked.support is SupportStatus.supported
    used = check(checked, "evidence_used")
    assert "quote 2 of 2 decides" in used.detail
    assert "quote 1: unsupported" in used.detail
    # Both quotes are real, so both are placed, whichever one decided.
    assert all(e.located for e in checked.evidence)


def test_numbers_are_not_added_up_across_quotes():
    # "2 hours" is in one quote and "300 °C" in the other. Neither quote alone carries both
    # numbers, so the statement is unsupported. This is the strict reading, chosen on purpose
    # (docs/DECISIONS.md entry 7); the test fails the day somebody loosens it unnoticed.
    _, known, chunks = parsed()
    checked = RuleVerifier().verify(
        claim(
            "The slurry was stirred for 2 hours and dried at 300 °C.",
            (chunks[0], "stirred for 2 hours"),
            (chunks[0], "dried at 300 °C"),
        ),
        known,
    )
    assert checked.support is SupportStatus.unsupported
    # One quote that holds both is enough.
    whole = claim(
        "The slurry was stirred for 2 hours and dried at 300 °C.",
        (chunks[0], "stirred for 2 hours\nand   filtered. It was then dried at 300 °C"),
    )
    assert RuleVerifier().verify(whole, known).support is SupportStatus.supported


def test_extra_label_words_are_the_applications_to_add():
    _, known, chunks = parsed()
    # The label words stand AFTER the quote: in front of it, version 8 rule A gives `partial`
    # whatever the label words are ("The examiner noted the slurry was stirred." is partial).
    draft = claim(
        "The slurry was stirred, the examiner noted.", (chunks[0], "The slurry was stirred")
    )
    plain = RuleVerifier().verify(draft, known)
    told = RuleVerifier(extra_label_words=frozenset({"examiner", "noted"})).verify(draft, known)
    assert plain.support is not SupportStatus.supported
    assert told.support is SupportStatus.supported


# ---- placing a quote


def test_a_quote_across_a_page_break_comes_back_as_two_spans():
    document, _, chunks = parsed()
    last_of_page_1, first_of_page_2 = chunks[1], chunks[2]
    joined = Chunk(
        chunk_id="chk-two-pages",
        document_id=document.document_id,
        ordinal=9,
        text=last_of_page_1.text + "\n" + first_of_page_2.text,
        spans=[*last_of_page_1.spans, *first_of_page_2.spans],
        chunker="test/1",
    )
    checked = RuleVerifier().verify(
        claim("White powder was not washed.", (joined, "white powder. The powder was not washed")),
        {joined.chunk_id: joined},
    )
    first, second = checked.evidence[0].spans
    assert (first.page_number, second.page_number) == (1, 2)
    assert document.span_text(first) == "white powder."
    assert document.span_text(second) == "The powder was not washed"


@pytest.mark.parametrize(
    ("text", "quote", "expected"),
    [
        ("Area of 5 m² per gram.", "5 m2 per gram", "5 m² per gram"),  # one sign for "2"
        ("The ﬁlter cake was dried.", "filter cake", "ﬁlter cake"),  # one sign for "fi"
        ("Cooled to −45 °C overnight.", "-45 °c", "−45 °C"),  # a real minus sign, capitals
        ("  Leading spaces. End", "leading spaces", "Leading spaces"),
    ],
)
def test_a_quote_is_placed_in_the_original_text_whatever_normalising_did(text, quote, expected):
    start, end = find_quote(text, quote)
    assert text[start:end] == expected


def test_the_character_map_agrees_with_the_rules_or_says_it_cannot():
    for text in (TEXT, "Area of 5 m² per gram.", "a b  c\n\nd"):
        mapped, origins = normalized_with_origins(text)
        assert mapped == normalize(text)
        assert len(origins) == len(mapped)
    # An accent written as its own character joins the letter before it only when the whole
    # text is normalised at once. The map sees that it would be wrong and gives up.
    assert normalized_with_origins("café au lait") is None


def test_when_the_place_cannot_be_worked_out_the_whole_chunk_is_marked_and_it_says_so():
    text = "The café served 5 g of Sugar."
    chunk = Chunk(
        chunk_id="chk-accent",
        document_id="doc-accent",
        ordinal=0,
        text=text,
        spans=[
            SourceSpan(document_id="doc-accent", page_number=1, char_start=0, char_end=len(text))
        ],
        chunker="test/1",
    )
    # Lower-case "sugar" is not in the text as written, so the second chance fails too.
    # The statement is the quote itself: version 8 rule A holds back added words in front.
    checked = RuleVerifier().verify(
        claim("The café served 5 g of sugar.", (chunk, "The café served 5 g of sugar")),
        {chunk.chunk_id: chunk},
    )
    assert checked.support is SupportStatus.supported
    assert checked.evidence[0].spans == chunk.spans
    assert WHOLE_CHUNK_WARNING in checked.warnings


# ---- the 200 real items


def _as_claim_and_chunks(item: SupportItem) -> tuple[Claim, dict[str, Chunk]]:
    """One benchmark item in the engine's shapes: the passage is a one-page, one-span chunk."""
    known: dict[str, Chunk] = {}
    if item.passage_text:
        known[item.passage_id] = Chunk(
            chunk_id=item.passage_id,
            document_id=item.doc_id,
            ordinal=0,
            text=item.passage_text,
            spans=[
                SourceSpan(
                    document_id=item.doc_id,
                    page_number=1,
                    char_start=0,
                    char_end=len(item.passage_text),
                )
            ],
            chunker="benchmark-item/1",
        )
    evidence = Evidence(chunk_id=item.passage_id, document_id=item.doc_id, quote=item.quote)
    return Claim(claim_id=item.item_id, statement=item.statement, evidence=[evidence]), known


# 200 items. Version 6: 3 have no passage, 27 have a quote that is not in the passage, 170 have a
# quote that is, all 170 placed to the character. Version 7 finds 10 more (rules T and S); each is
# placed too, a spliced quote as one span per piece. None needs the whole-chunk fallback.
PLACED_EXACTLY = 170
PLACED_IN_PIECES = 10
PLACED_AS_WHOLE_CHUNK = 0


def test_on_all_200_real_items_the_engine_verifier_agrees_with_patentflows_check_fact():
    adapter = load_adapter("patentflow")
    adapter.prepare([])
    verifier = RuleVerifier()
    items = read_jsonl(REAL / "support_items.jsonl", SupportItem)
    assert len(items) == 200
    placed = in_pieces = whole_chunk = 0
    for item in items:
        draft, known = _as_claim_and_chunks(item)
        checked = verifier.verify(draft, known)
        assert checked.support.value == adapter.judge_support(item).label.value, item.item_id
        for evidence in checked.evidence:
            if not evidence.located:
                continue
            if WHOLE_CHUNK_WARNING in checked.warnings:
                whole_chunk += 1
                continue
            parts = [item.passage_text[s.char_start : s.char_end] for s in evidence.spans]
            if len(parts) == 1:
                placed += 1
            else:
                in_pieces += 1
            # What is marked on the page is the quote: whole, without an added last mark
            # (rule T), or its pieces joined (rule S). Never text the quote does not hold.
            joined = normalize(" ".join(parts))
            assert normalize(item.quote).rstrip(" .;,:").startswith(joined.rstrip(" .;,:")), (
                item.item_id
            )
            assert len(joined) >= 0.8 * len(normalize(item.quote)), item.item_id
    # Counted on 2026-11-28 (version 7). A change detector: if a quote stops being placed, look.
    assert (placed, in_pieces, whole_chunk) == (
        PLACED_EXACTLY,
        PLACED_IN_PIECES,
        PLACED_AS_WHOLE_CHUNK,
    )


def test_the_plain_string_entry_point_never_says_invalid_citation_or_unverified():
    # Whether an address exists is the caller's question. The rules only compare three strings.
    for quote in ("stirred for 2 hours", "not in the text", ""):
        result = check_support("It was stirred for 2 hours.", quote, "It was stirred for 2 hours.")
        assert result.status in (
            SupportStatus.supported,
            SupportStatus.partial,
            SupportStatus.unsupported,
        )
        assert result.quote_found == (quote == "stirred for 2 hours")


# ---- version 5: one word exchanged for another (made-up text; the fuller set of cases is in
# tests/test_verification.py, section "verifier version 5")


def test_the_line_up_finds_the_one_exchanged_word_and_says_what_stood_there():
    from prooflayer.verify.rules import Exchange, exchanged_words

    quote = "The film was grown by MBE and held at 12 kPa for 30 minutes."
    # Nothing exchanged: a statement that repeats its quote.
    assert exchanged_words(quote, quote) == []
    # A name for a name: no number in front, so `number_before` is empty.
    assert exchanged_words(quote.replace("MBE", "CVD"), quote) == [Exchange("MBE", "CVD", "")]
    # The word after the same number: the number is kept, to be shown to the reader.
    assert exchanged_words(quote.replace("kPa", "MPa"), quote) == [Exchange("kPa", "MPa", "12")]
    assert exchanged_words(quote.replace("minutes", "days"), quote) == [
        Exchange("minutes", "days", "30")
    ]
    # An ordinary word for another is not returned: it could be a synonym.
    assert exchanged_words(quote.replace("grown", "deposited"), quote) == []
    # Words added or dropped are not an exchange. The older rules weigh those.
    assert exchanged_words(quote.replace("The film", "The thin GaN film"), quote) == []
    assert exchanged_words("The film was held at 12 kPa.", quote) == []


def test_the_engine_verifier_rejects_a_swapped_name_and_a_swapped_unit_without_patentflow():
    _, known, chunks = parsed()
    quote = "stirred for 2 hours and filtered"
    swapped_unit = RuleVerifier().verify(
        claim("The slurry was stirred for 2 days and filtered.", (chunks[0], quote)), known
    )
    assert swapped_unit.support is SupportStatus.unsupported
    assert "after the number 2" in check(swapped_unit, "units_supported").detail

    text = "The band gap was computed with DFT for every annealed film of the series."
    result = check_support(text.replace("DFT", "GGA"), text, text)
    assert result.status is SupportStatus.unsupported
    names = next(c for c in result.checks if c.name == "names_supported")
    assert not names.passed and "'DFT'" in names.detail and "'GGA'" in names.detail
