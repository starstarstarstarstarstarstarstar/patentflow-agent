"""The ProofLayer data model: every model survives a trip to JSON, and every rule can fail.

A rule that is never seen to refuse anything is not known to work, so each rule below is tested
with data that breaks it.
"""

import json

import pytest
from prooflayer_fakes import BlockChunker, TextParser
from pydantic import ValidationError

from prooflayer.ids import sha256_hex, stable_id
from prooflayer.models import (
    BLOCK_JOIN,
    SPAN_JOIN,
    AbstainReason,
    Answer,
    Block,
    BlockDraft,
    BoundingBox,
    CheckResult,
    Chunk,
    ChunkKind,
    Claim,
    Document,
    DocumentSummary,
    Evidence,
    IndexHit,
    OcrLine,
    Page,
    RetrievalQuery,
    RetrievedChunk,
    SearchFilter,
    SourceSpan,
    SupportStatus,
    Table,
    TableCell,
    TextSource,
    Usage,
    chunk_problems,
    page_from_blocks,
    weakest_support,
)

# Two pages of made-up text. Page 1: a heading and two paragraphs. Page 2: one paragraph.
TEXT = (
    "# Sintering\n\n"
    "The pellet was sintered at 1070 C for 2 hours.\n\n"
    "Density reached 96 percent of theory.\f"
    "No lead was added."
)
BOX = BoundingBox(x0=72, y0=100, x1=540, y1=130)


def a_document() -> Document:
    return TextParser().parse(TEXT.encode(), source_name="made-up.txt")


def a_table() -> Table:
    return Table(
        table_id="tbl_1",
        page_number=1,
        n_rows=2,
        n_cols=2,
        header_rows=1,
        bbox=BOX,
        cells=[
            TableCell(row=0, col=0, text="Sample", bbox=BOX),
            TableCell(row=0, col=1, text="Density"),
            TableCell(row=1, col=0, text="A"),
            TableCell(row=1, col=1, text="96"),
        ],
    )


def a_span(start: int = 0, end: int = 10, page: int = 1) -> SourceSpan:
    return SourceSpan(document_id="doc_1", page_number=page, char_start=start, char_end=end)


def a_chunk() -> Chunk:
    # Two spans: 10 characters, a join, 4 characters.
    return Chunk(
        chunk_id="chk_1",
        document_id="doc_1",
        ordinal=0,
        text="0123456789" + SPAN_JOIN + "abcd",
        spans=[a_span(100, 110, page=1), a_span(0, 4, page=2)],
        chunker="by-hand/1",
    )


def found_evidence() -> Evidence:
    return Evidence(chunk_id="chk_1", document_id="doc_1", quote="0123", spans=[a_span(100, 104)])


def a_supported_claim(claim_id: str = "clm_1") -> Claim:
    return Claim(
        claim_id=claim_id,
        statement="It starts with 0123.",
        evidence=[found_evidence()],
        support=SupportStatus.supported,
        checks=[CheckResult(name="quote_in_source", passed=True)],
        verifier="by-hand/1",
        attributes={"value": "0123", "unit": None},
    )


def an_answer() -> Answer:
    return Answer.from_claims(
        answer_id="ans_1",
        question="How does it start?",
        text="It starts with 0123.",
        claims=[a_supported_claim()],
        dropped=[Claim(claim_id="clm_9", statement="It ends with z.")],
        retrieved=[RetrievedChunk(chunk=a_chunk(), score=2.0, rank=1, retriever="keyword")],
        usage=Usage(model="some-model", model_calls=1, prompt_tokens=120, completion_tokens=30),
    )


EVERY_MODEL = [
    BOX,
    Block(block_id="b", page_number=1, order=0, text="abc", char_start=4, char_end=7, bbox=BOX),
    BlockDraft(text="abc", source=TextSource.ocr, confidence=0.5),
    TableCell(row=0, col=1, text="x", bbox=BOX),
    a_table(),
    a_document().pages[0],
    a_document(),
    a_document().summary(),
    a_span(),
    a_chunk(),
    SearchFilter(collection="papers", document_ids=["doc_1"]),
    RetrievalQuery(text="sintering temperature", top_k=5),
    IndexHit(chunk_id="chk_1", score=1.5),
    RetrievedChunk(chunk=a_chunk(), score=0.25, rank=1, retriever="vector"),
    OcrLine(text="scanned line", bbox=BOX, confidence=0.87),
    CheckResult(name="numbers_in_quote", passed=False, detail="1070 missing"),
    found_evidence(),
    a_supported_claim(),
    Usage(model="m", latency_s=1.25),
    an_answer(),
    Answer.abstain(
        answer_id="ans_2", question="q", reason=AbstainReason.no_evidence, detail="nothing found"
    ),
]


@pytest.mark.parametrize("model", EVERY_MODEL, ids=lambda m: type(m).__name__)
def test_every_model_survives_a_trip_to_json_and_back(model):
    as_text = model.model_dump_json()
    assert type(model).model_validate_json(as_text) == model
    # And through plain Python data, which is the road a database or an HTTP body takes.
    assert type(model).model_validate(json.loads(as_text)) == model


def test_the_round_trip_list_covers_every_model_in_the_module():
    # If someone adds a model and forgets to add it above, this fails and says which.
    import prooflayer.models as m

    defined = {
        name
        for name, thing in vars(m).items()
        if isinstance(thing, type) and issubclass(thing, m.Model) and thing is not m.Model
    }
    assert defined - {type(x).__name__ for x in EVERY_MODEL} == set()


@pytest.mark.parametrize("model", [Document, Chunk, Claim, Answer, DocumentSummary])
def test_models_describe_themselves_as_json_schema(model):
    # The HTTP API and the structured model outputs are generated from these schemas.
    schema = model.model_json_schema()
    assert schema["type"] == "object" and schema["additionalProperties"] is False


# ------------------------------------------------------------------------------- ids


def test_stable_id_depends_only_on_its_parts():
    assert stable_id("chk", "doc_1", 3) == stable_id("chk", "doc_1", 3)
    assert stable_id("chk", "doc_1", 3) != stable_id("chk", "doc_1", 4)
    # The separator keeps ("ab", "c") apart from ("a", "bc").
    assert stable_id("x", "ab", "c") != stable_id("x", "a", "bc")
    assert stable_id("chk", "a").startswith("chk_") and len(stable_id("chk", "a")) == 4 + 16
    with pytest.raises(ValueError):
        stable_id("chk")
    with pytest.raises(ValueError):
        stable_id("not a word", "a")


def test_the_same_bytes_always_parse_to_the_same_ids():
    first, second = a_document(), a_document()
    assert first.document_id == second.document_id == stable_id("doc", sha256_hex(TEXT.encode()))
    assert [b.block_id for p in first.pages for b in p.blocks] == [
        b.block_id for p in second.pages for b in p.blocks
    ]


# ------------------------------------------------------------------------------- pages


def test_page_from_blocks_gets_every_offset_right():
    page = page_from_blocks("doc_1", 1, [BlockDraft(text="First."), BlockDraft(text="Second one.")])
    # Worked by hand: "First." is 6 characters, the join is 2, so "Second one." starts at 8.
    assert page.text == "First." + BLOCK_JOIN + "Second one."
    assert [(b.char_start, b.char_end) for b in page.blocks] == [(0, 6), (8, 19)]
    assert [page.text[b.char_start : b.char_end] for b in page.blocks] == ["First.", "Second one."]
    assert [b.order for b in page.blocks] == [0, 1]


def test_a_document_knows_its_pages_and_reads_spans():
    doc = a_document()
    assert [p.page_number for p in doc.pages] == [1, 2]
    assert doc.page(2).text == "No lead was added."
    span = SourceSpan(document_id=doc.document_id, page_number=2, char_start=3, char_end=7)
    assert doc.span_text(span) == "lead"
    with pytest.raises(KeyError):
        doc.page(3)
    with pytest.raises(ValueError, match="runs past the end"):
        doc.span_text(span.model_copy(update={"char_end": 500}))
    with pytest.raises(ValueError, match="not"):
        doc.span_text(a_span())  # a span of another document


def test_a_block_must_agree_with_its_offsets_and_its_page():
    with pytest.raises(ValidationError, match="the text has 3"):
        Block(block_id="b", page_number=1, order=0, text="abc", char_start=0, char_end=5)
    good = Block(block_id="b", page_number=1, order=0, text="abc", char_start=0, char_end=3)
    assert Page(page_number=1, text="abc def", blocks=[good]).blocks == [good]
    with pytest.raises(ValidationError, match="not what the page has"):
        Page(page_number=1, text="xyz def", blocks=[good])
    with pytest.raises(ValidationError, match="says it is on page 1"):
        Page(page_number=2, text="abc def", blocks=[good])
    with pytest.raises(ValidationError, match="order 0 but it is at position 1"):
        Page(page_number=1, text="abc def", blocks=[good, good])
    overlapping = Block(block_id="c", page_number=1, order=1, text="c d", char_start=2, char_end=5)
    with pytest.raises(ValidationError, match="starts before"):
        Page(page_number=1, text="abc def", blocks=[good, overlapping])


def test_a_document_refuses_bad_page_numbers_ids_and_checksums():
    doc = a_document()
    fields = doc.model_dump()
    with pytest.raises(ValidationError, match="numbered 1, 2, 3"):
        Document.model_validate({**fields, "pages": fields["pages"][1:]})
    with pytest.raises(ValidationError, match="sha256"):
        Document.model_validate({**fields, "sha256": "ABC"})
    page_one = page_from_blocks(doc.document_id, 1, [BlockDraft(text="same")])
    with pytest.raises(ValidationError, match="says it is on page 1"):
        # Page 1 relabelled as page 2: its blocks still say page 1, so the copy is refused.
        page_one.model_copy(update={"page_number": 2})
    with pytest.raises(ValidationError, match="at least 1"):
        Document.model_validate({**fields, "pages": []})


def test_two_blocks_in_one_document_cannot_share_an_id():
    one = Block(block_id="same", page_number=1, order=0, text="a", char_start=0, char_end=1)
    two = one.model_copy(update={"page_number": 2})
    pages = [
        Page(page_number=1, text="a", blocks=[one]),
        Page(page_number=2, text="a", blocks=[two]),
    ]
    with pytest.raises(ValidationError, match="share an id"):
        Document(
            document_id="d",
            source_name="x.txt",
            media_type="text/plain",
            sha256="0" * 64,
            parser="by-hand/1",
            pages=pages,
        )


# ------------------------------------------------------------------------------- tables, boxes


def test_a_table_gives_rows_and_refuses_cells_that_do_not_fit():
    table = a_table()
    assert table.rows() == [["Sample", "Density"], ["A", "96"]]
    # A cell nobody filled reads as an empty string, it does not shift its neighbours.
    sparse = Table(
        table_id="t", page_number=1, n_rows=2, n_cols=2, cells=[TableCell(row=1, col=1, text="x")]
    )
    assert sparse.rows() == [["", ""], ["", "x"]]
    with pytest.raises(ValidationError, match="outside the table"):
        Table(table_id="t", page_number=1, n_rows=1, n_cols=1, cells=[TableCell(row=0, col=1)])
    with pytest.raises(ValidationError, match="given twice"):
        Table(
            table_id="t",
            page_number=1,
            n_rows=1,
            n_cols=1,
            cells=[TableCell(row=0, col=0), TableCell(row=0, col=0)],
        )
    with pytest.raises(ValidationError, match="more header rows"):
        Table(table_id="t", page_number=1, n_rows=1, n_cols=1, header_rows=2)


def test_a_table_on_a_page_must_name_a_block_of_that_page():
    with pytest.raises(ValidationError, match="is not here"):
        Page(
            page_number=1,
            text="x",
            tables=[Table(table_id="t", page_number=1, n_rows=1, n_cols=1, block_id="nowhere")],
        )


def test_a_box_needs_its_corners_in_order():
    with pytest.raises(ValidationError, match="x0 <= x1"):
        BoundingBox(x0=10, y0=0, x1=5, y1=1)
    around = BoundingBox.around([BoundingBox(x0=0, y0=5, x1=2, y1=6), BOX])
    assert around == BoundingBox(x0=0, y0=5, x1=540, y1=130)
    assert BoundingBox.around([]) is None


# ------------------------------------------------------------------------------- chunks


def test_a_span_holds_at_least_one_character():
    assert len(a_span(3, 10)) == 7
    with pytest.raises(ValidationError, match="at least one character"):
        a_span(5, 5)


def test_a_chunk_refuses_spans_that_do_not_add_up():
    with pytest.raises(ValidationError, match="cover 15 characters"):
        a_chunk().model_copy(update={"text": "too short"})
    with pytest.raises(ValidationError, match="another document"):
        Chunk(
            chunk_id="c",
            document_id="doc_OTHER",
            ordinal=0,
            text="0123456789",
            spans=[a_span()],
            chunker="by-hand/1",
        )
    with pytest.raises(ValidationError):
        Chunk(chunk_id="c", document_id="doc_1", ordinal=0, text="x", spans=[], chunker="h/1")


def test_locate_turns_a_slice_of_a_chunk_into_places_on_the_page():
    chunk = a_chunk()  # text "0123456789\nabcd": page 1 at 100..110, then page 2 at 0..4
    # Inside the first span.
    assert chunk.locate(2, 5) == [a_span(102, 105, page=1)]
    # Inside the second span: chunk offset 11 is the first character of the second span.
    assert chunk.locate(12, 14) == [a_span(1, 3, page=2)]
    # Across the join: "89" + join + "ab" comes back as two places, the join belongs to neither.
    assert chunk.locate(8, 13) == [a_span(108, 110, page=1), a_span(0, 2, page=2)]
    # The whole text gives the chunk's own spans back.
    assert chunk.locate(0, len(chunk.text)) == chunk.spans
    with pytest.raises(ValueError, match="only a join"):
        chunk.locate(10, 11)
    for start, end in [(-1, 3), (3, 3), (5, 2), (0, 99)]:
        with pytest.raises(ValueError, match="not inside"):
            chunk.locate(start, end)


def test_every_chunk_of_a_parsed_document_reads_back_from_its_spans():
    doc = a_document()
    chunks = BlockChunker().chunk(doc)
    assert [c.text for c in chunks] == [
        "The pellet was sintered at 1070 C for 2 hours.",
        "Density reached 96 percent of theory.",
        "No lead was added.",
    ]
    assert [c.heading_path for c in chunks] == [["# Sintering"], ["# Sintering"], ["# Sintering"]]
    assert [c.spans[0].page_number for c in chunks] == [1, 1, 2]
    for chunk in chunks:
        assert chunk_problems(chunk, doc) == []
    # And the quote "1070 C" is found on the page where the chunk says it is.
    start = chunks[0].text.index("1070 C")
    (place,) = chunks[0].locate(start, start + len("1070 C"))
    assert doc.span_text(place) == "1070 C"


def test_chunk_problems_catches_a_chunk_that_lies_about_its_source():
    doc = a_document()
    honest = BlockChunker().chunk(doc)[0]
    # Same length, different words: the chunk's own arithmetic still adds up.
    altered = honest.model_copy(update={"text": honest.text.replace("1070", "1700")})
    assert chunk_problems(altered, doc) == [
        f"chunk {honest.chunk_id}: its text is not the text at its spans"
    ]
    span = honest.spans[0]
    shifted = honest.model_copy(
        update={
            "spans": [
                span.model_copy(update={"char_start": 9000, "char_end": 9000 + len(honest.text)})
            ]
        }
    )
    assert "runs past the end" in chunk_problems(shifted, doc)[0]
    wrong_page = honest.model_copy(update={"spans": [span.model_copy(update={"page_number": 7})]})
    assert "no page 7" in chunk_problems(wrong_page, doc)[0]


def test_chunk_kind_and_table_link_are_kept():
    chunk = a_chunk().model_copy(update={"kind": ChunkKind.table, "table_id": "tbl_1"})
    assert Chunk.model_validate_json(chunk.model_dump_json()).kind is ChunkKind.table


# ------------------------------------------------------------------------------- claims


def test_a_new_claim_is_unverified_and_says_so():
    claim = Claim(claim_id="c", statement="Something.")
    assert claim.support is SupportStatus.unverified and claim.verifier is None


def test_a_claim_cannot_be_supported_without_a_quote_found_in_the_source():
    not_found = Evidence(chunk_id="chk_1", document_id="doc_1", quote="made up")
    assert not_found.located is False and found_evidence().located is True
    for status in (SupportStatus.supported, SupportStatus.partial):
        with pytest.raises(ValidationError, match="found in the source"):
            Claim(claim_id="c", statement="s", evidence=[not_found], support=status, verifier="v/1")
        with pytest.raises(ValidationError, match="found in the source"):
            Claim(claim_id="c", statement="s", support=status, verifier="v/1")
    # The bad verdicts need no evidence at all.
    Claim(claim_id="c", statement="s", support=SupportStatus.invalid_citation, verifier="v/1")
    Claim(claim_id="c", statement="s", support=SupportStatus.unsupported, verifier="v/1")


def test_a_verdict_names_who_gave_it():
    with pytest.raises(ValidationError, match="must name the verifier"):
        Claim(claim_id="c", statement="s", support=SupportStatus.unsupported)
    with pytest.raises(ValidationError, match="has no verdict"):
        Claim(claim_id="c", statement="s", verifier="v/1")


def test_with_verdict_makes_a_new_claim_and_leaves_the_old_one_alone():
    draft = Claim(claim_id="c", statement="s", evidence=[found_evidence()], warnings=["old"])
    checked = draft.with_verdict(
        SupportStatus.partial,
        verifier="v/1",
        checks=[CheckResult(name="n", passed=False)],
        warnings=["new"],
    )
    assert draft.support is SupportStatus.unverified
    assert (checked.support, checked.verifier) == (SupportStatus.partial, "v/1")
    assert checked.warnings == ["old", "new"] and checked.evidence == draft.evidence
    with pytest.raises(ValidationError):
        Claim(claim_id="c", statement="s").with_verdict(SupportStatus.supported, verifier="v/1")


def test_evidence_spans_must_be_in_the_document_it_names():
    with pytest.raises(ValidationError, match="different document"):
        Evidence(chunk_id="c", document_id="doc_OTHER", quote="q", spans=[a_span()])


# ------------------------------------------------------------------------------- answers


def test_weakest_support_orders_the_statuses_from_worst_to_best():
    s = SupportStatus
    assert weakest_support([s.supported, s.supported]) is s.supported
    assert weakest_support([s.supported, s.partial]) is s.partial
    assert weakest_support([s.partial, s.unverified]) is s.unverified
    assert weakest_support([s.unverified, s.unsupported, s.supported]) is s.unsupported
    assert weakest_support([s.unsupported, s.invalid_citation]) is s.invalid_citation
    assert weakest_support([]) is s.unsupported
    # Every status has a place in the order; a new one added without a place fails here.
    assert all(weakest_support([status]) is status for status in s)


def test_an_answer_is_only_as_good_as_its_weakest_claim():
    weak = Claim(claim_id="clm_2", statement="s", support=SupportStatus.unsupported, verifier="v/1")
    mixed = Answer.from_claims(
        answer_id="a", question="q", text="t", claims=[a_supported_claim(), weak]
    )
    assert mixed.support is SupportStatus.unsupported
    assert an_answer().support is SupportStatus.supported
    with pytest.raises(ValidationError, match="weakest claim is 'unsupported'"):
        Answer(
            answer_id="a",
            question="q",
            text="t",
            claims=[a_supported_claim(), weak],
            support=SupportStatus.supported,
        )
    # Copying an answer with weaker claims but the old status is refused too.
    with pytest.raises(ValidationError, match="weakest claim"):
        an_answer().model_copy(update={"claims": [weak]})


def test_an_answer_with_no_claim_behind_it_is_refused():
    with pytest.raises(ValidationError, match="at least one claim"):
        Answer(answer_id="a", question="q", text="Trust me.", support=SupportStatus.supported)
    with pytest.raises(ValidationError, match="at least one claim"):
        Answer.from_claims(answer_id="a", question="q", text="Trust me.", claims=[])


def test_an_answer_that_abstains_says_why_and_claims_nothing():
    dropped = Claim(
        claim_id="c", statement="s", support=SupportStatus.invalid_citation, verifier="v/1"
    )
    answer = Answer.abstain(
        answer_id="a",
        question="q",
        reason=AbstainReason.insufficient_support,
        detail="1 claim made, 0 survived checking",
        dropped=[dropped],
    )
    assert answer.abstained and answer.text == "" and answer.claims == []
    assert answer.support is SupportStatus.unsupported and answer.dropped == [dropped]
    fields = answer.model_dump()
    with pytest.raises(ValidationError, match="must give a reason"):
        Answer.model_validate({**fields, "abstain_reason": None})
    with pytest.raises(ValidationError, match="no text and no claims"):
        Answer.model_validate({**fields, "text": "but actually"})
    with pytest.raises(ValidationError, match="has support 'unsupported'"):
        Answer.model_validate({**fields, "support": "supported"})
    with pytest.raises(ValidationError, match="abstained is False"):
        Answer.model_validate({**an_answer().model_dump(), "abstain_reason": "no_evidence"})


# ------------------------------------------------------------------------------- the base rules


def test_a_misspelt_field_is_an_error_not_a_silent_drop():
    with pytest.raises(ValidationError, match="char_strat"):
        SourceSpan(document_id="d", page_number=1, char_strat=0, char_end=5)


def test_models_cannot_be_edited_in_place():
    claim = a_supported_claim()
    with pytest.raises(ValidationError, match="frozen"):
        claim.support = SupportStatus.unsupported


def test_a_changed_copy_is_checked_again():
    # Pydantic's own model_copy(update=...) writes the new value in without looking, which
    # would leave a span that ends before it starts (DEBUGGING-NOTES entry 1).
    with pytest.raises(ValidationError, match="at least one character"):
        a_span(4, 10).model_copy(update={"char_end": 2})
    moved = a_span(0, 10).model_copy(update={"char_end": 20})
    assert len(moved) == 20
    # A copy with nothing changed is an equal, separate object.
    same = a_chunk().model_copy()
    assert same == a_chunk() and same is not a_chunk()


def test_query_limits():
    with pytest.raises(ValidationError):
        RetrievalQuery(text="")
    with pytest.raises(ValidationError):
        RetrievalQuery(text="q", top_k=0)
    assert RetrievalQuery(text="q").where == SearchFilter()
