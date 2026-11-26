"""The chunker: every chunk must be re-readable from the document at its spans.

Each expected value here was worked out by hand from a made document
(`tests/prooflayer_docs.py`), not copied from what the chunker printed.
"""

import pytest
from prooflayer_docs import cookbook, heading, made_document, para, sentences
from prooflayer_pdfs import table_pdf, text_pdf

from prooflayer.chunk import (
    StructureChunker,
    coverage,
    skipped_blocks,
    split_text,
)
from prooflayer.ingest import PatentXmlParser, PdfParser, PlainTextParser
from prooflayer.interfaces import Chunker
from prooflayer.models import (
    SPAN_JOIN,
    BlockDraft,
    BlockKind,
    ChunkKind,
    chunk_problems,
)

SETTINGS = [(1200, 150), (300, 60), (120, 0), (100, 50), (5000, 200)]


def all_problems(chunks, document):
    return [problem for chunk in chunks for problem in chunk_problems(chunk, document)]


def long_table(rows: int = 40):
    body = [[f"S{i:02d}", f"{1000 + 5 * i} C", f"{4.0 + i / 100:.2f} g/cm3"] for i in range(rows)]
    return ([["Sample", "Temperature", "Density"], *body], 1, "Table 2. Forty samples.")


# ------------------------------------------------------------- the promise of the chunker


@pytest.mark.parametrize("max_chars,overlap", SETTINGS)
def test_every_chunk_reads_back_from_the_document_at_its_spans(max_chars, overlap):
    document = made_document(
        [
            [heading("Title"), para(sentences(30)), long_table()],
            [para(sentences(3, "second")), heading("Deeper", 2), para("x" * 700)],
        ]
    )
    chunks = StructureChunker(max_chars=max_chars, overlap_chars=overlap).chunk(document)
    assert chunks
    assert all_problems(chunks, document) == []
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert len({c.chunk_id for c in chunks}) == len(chunks)


def test_a_chunk_with_a_wrong_offset_is_caught_by_the_same_check():
    # The check above only means something if it can fail. Move one span by one character.
    document = cookbook()
    chunk = StructureChunker().chunk(document)[0]
    span = chunk.spans[0]
    moved = span.model_copy(
        update={"char_start": span.char_start + 1, "char_end": span.char_end + 1}
    )
    broken = chunk.model_copy(update={"spans": [moved, *chunk.spans[1:]]})
    assert chunk_problems(broken, document) != []


@pytest.mark.parametrize("max_chars,overlap", SETTINGS)
def test_no_text_chunk_is_longer_than_the_limit(max_chars, overlap):
    document = made_document([[para(sentences(40)), para("y" * 950), para(sentences(5))]])
    chunks = StructureChunker(max_chars=max_chars, overlap_chars=overlap).chunk(document)
    assert max(len(c.text) for c in chunks) <= max_chars


# ------------------------------------------------------------------------------ headings


def test_headings_go_into_the_path_and_never_into_the_text():
    chunks = StructureChunker().chunk(cookbook())
    texts = [c for c in chunks if c.kind is ChunkKind.text]
    assert [c.heading_path for c in texts] == [
        ["Sintering of oxide pellets"],
        ["Sintering of oxide pellets", "Method"],
        ["Sintering of oxide pellets", "Results"],
    ]
    assert not any("Method" in c.text or "Results" in c.text for c in chunks)
    # The paragraph at the top of page 2 still belongs to "Method": a page break is not a
    # heading. So the second chunk has text of both pages.
    assert {s.page_number for s in texts[1].spans} == {1, 2}
    assert texts[1].text.endswith("so that the pellets did not crack.")


def test_a_heading_of_the_same_or_a_higher_level_closes_the_ones_below():
    document = made_document(
        [
            [
                heading("One"),
                heading("One A", 2),
                heading("Detail", 3),
                para("Text under the detail heading."),
                heading("One B", 2),
                para("Text under one B."),
                heading("Two"),
                para("Text under two."),
            ]
        ]
    )
    chunks = StructureChunker().chunk(document)
    assert [c.heading_path for c in chunks] == [
        ["One", "One A", "Detail"],
        ["One", "One B"],
        ["Two"],
    ]


def test_a_very_long_heading_is_kept_as_text():
    # A paragraph the parser mistook for a heading must not vanish from what can be cited.
    long_words = "Bold opening sentence that a parser took for a heading. " * 4
    document = made_document([[heading(long_words.strip()), para("The next paragraph.")]])
    chunks = StructureChunker().chunk(document)
    assert len(chunks) == 1 and chunks[0].heading_path == []
    assert chunks[0].text.startswith("Bold opening sentence")


def test_patent_sections_start_the_path_and_reset_the_headings():
    document = made_document(
        [
            [
                heading("BACKGROUND", 2, section="description"),
                para("Known cathodes lose capacity.", section="description"),
                para("1. A cathode comprising lithium.", section="claims"),
            ]
        ]
    )
    chunks = StructureChunker().chunk(document)
    assert [c.heading_path for c in chunks] == [["description", "BACKGROUND"], ["claims"]]


# ------------------------------------------------------------------- size limit, overlap


def test_split_text_prefers_a_sentence_end_then_a_space_then_cuts_hard():
    text = 'The operator said "stop now." Then the furnace was opened and the pellets weighed.'
    slices = [text[a:b] for a, b in split_text(text, 40)]
    # By hand: the sentence ends at character 29, in the second half of the 40 in reach, so
    # the cut is taken there, and the closing quote mark stays with its sentence.
    assert slices[0] == 'The operator said "stop now."'
    # A sentence end in the FIRST half of the reach is not taken (it would leave a crumb):
    # here the cut falls back to the last space in reach.
    early = 'He said "no." ' + "word " * 12
    first = split_text(early, 40)[0]
    assert early[first[0] : first[1]] == 'He said "no." word word word word word'
    assert all(len(s) <= 40 for s in slices)
    assert " ".join(slices) == text  # nothing but white space is lost at a cut
    assert [b - a for a, b in split_text("z" * 95, 40)] == [40, 40, 15]
    assert split_text("   ", 40) == []
    assert split_text("short", 40) == [(0, 5)]


def test_a_long_paragraph_is_cut_at_sentence_ends():
    document = made_document([[para(sentences(12))]])
    chunks = StructureChunker(max_chars=300, overlap_chars=0).chunk(document)
    assert len(chunks) > 1
    assert all(c.text.endswith("two hours.") for c in chunks)
    assert all(c.text.startswith("Sample ") for c in chunks)


def test_the_overlap_is_the_end_of_the_chunk_before_and_points_at_the_same_characters():
    document = made_document([[para(sentences(12))]])
    chunks = StructureChunker(max_chars=300, overlap_chars=80).chunk(document)
    assert len(chunks) > 2
    assert chunks[0].metadata["overlap_chars"] == 0
    for before, after in zip(chunks, chunks[1:]):
        n = after.metadata["overlap_chars"]
        assert 20 <= n <= 80
        assert before.text.endswith(after.text[:n])
        # Same characters of the same page, not a copy: the spans end at the same offset.
        assert after.locate(0, n)[-1].char_end == before.spans[-1].char_end
        assert after.text[n : n + len(SPAN_JOIN)] == SPAN_JOIN
    assert all_problems(chunks, document) == []


def test_no_overlap_is_carried_across_a_heading():
    document = made_document(
        [[heading("A"), para(sentences(3)), heading("B"), para(sentences(3, "disc"))]]
    )
    chunks = StructureChunker(max_chars=400, overlap_chars=100).chunk(document)
    assert [c.heading_path for c in chunks] == [["A"], ["B"]]
    assert chunks[1].metadata["overlap_chars"] == 0
    assert "pellet" not in chunks[1].text


def test_settings_that_make_no_sense_are_refused():
    with pytest.raises(ValueError):
        StructureChunker(max_chars=50)
    with pytest.raises(ValueError):
        StructureChunker(max_chars=200, overlap_chars=150)


# -------------------------------------------------------------------------------- tables


def test_a_small_table_is_one_chunk_of_its_own():
    document = cookbook()
    tables = [c for c in StructureChunker().chunk(document) if c.kind is ChunkKind.table]
    assert len(tables) == 1
    table = tables[0]
    assert table.text == (
        "Sample | Temperature | Density\nA | 1070 C | 5.1 g/cm3\nB | 1100 C | 5.3 g/cm3"
    )
    assert table.table_id == document.pages[1].tables[0].table_id
    assert table.heading_path == ["Sintering of oxide pellets", "Results"]
    assert table.metadata["caption"] == "Table 1. Density after sintering."
    assert len(table.spans) == 1


def test_a_long_table_is_cut_by_rows_and_every_piece_begins_with_the_header_row():
    document = made_document([[para("Before the table."), long_table(40)]])
    chunker = StructureChunker(max_chars=300, overlap_chars=50)
    tables = [c for c in chunker.chunk(document) if c.kind is ChunkKind.table]
    assert len(tables) > 3
    body_rows = []
    for chunk in tables:
        lines = chunk.text.split("\n")
        assert lines[0] == "Sample | Temperature | Density"
        assert chunk.metadata["header_repeated"] is True
        assert len(chunk.text) <= 300
        assert len(chunk.spans) == len(lines)  # one span per row: a row can be cited alone
        body_rows += lines[1:]
    # By hand: 40 body rows, each in exactly one chunk, in order.
    assert [row.split(" | ")[0] for row in body_rows] == [f"S{i:02d}" for i in range(40)]
    assert tables[0].metadata["first_row"] == 1 and tables[-1].metadata["last_row"] == 40
    assert all_problems(tables, document) == []


def test_a_row_longer_than_the_limit_is_kept_whole_and_marked():
    wide = ([["Name", "Notes"], ["A", "n" * 400], ["B", "short"]], 1, None)
    document = made_document([[wide]])
    tables = StructureChunker(max_chars=200, overlap_chars=0).chunk(document)
    assert [c.metadata.get("oversize", False) for c in tables] == [True, False]
    assert all_problems(tables, document) == []


# ----------------------------------------------------------------- what is left out, said


def test_short_and_sideways_blocks_are_in_no_chunk_and_are_listed():
    document = cookbook()
    chunks = StructureChunker().chunk(document)
    skipped = skipped_blocks(document)
    assert [(s.block.text, s.reason) for s in skipped] == [
        ("1", "too_short"),
        ("arXiv:0000.00000v1", "kind_other"),
    ]
    joined = "\n".join(c.text for c in chunks)
    assert "arXiv" not in joined
    counts = coverage(document, chunks)
    assert counts["unaccounted"] == 0
    assert counts["skipped"] == len("1") + len("arXiv:0000.00000v1")
    assert counts["in_headings"] == len("Sinteringofoxidepellets") + len("Method") + len("Results")
    assert counts["total"] == sum(counts[k] for k in ("in_chunks", "in_headings", "skipped"))


def test_coverage_shows_text_that_fell_through():
    # Hand the function only half of the chunks: the rest must show up as unaccounted.
    document = cookbook()
    chunks = StructureChunker().chunk(document)
    assert coverage(document, chunks[:1])["unaccounted"] > 0


# ------------------------------------------------------------------------- ids, parsers


def test_chunk_ids_repeat_and_change_with_the_settings():
    document = cookbook()
    first = [c.chunk_id for c in StructureChunker().chunk(document)]
    assert first == [c.chunk_id for c in StructureChunker().chunk(document)]
    other = [c.chunk_id for c in StructureChunker(max_chars=800).chunk(document)]
    assert not set(first) & set(other)
    assert StructureChunker().name == "structure/1:1200:150"
    assert isinstance(StructureChunker(), Chunker)


def test_the_same_bytes_in_two_collections_are_two_documents():
    data = b"Title\n\nOne paragraph of plain text for the id test."
    parser = PlainTextParser()
    a = parser.parse(data, source_name="a.txt", collection="alice")
    again = parser.parse(data, source_name="renamed.txt", collection="alice")
    b = parser.parse(data, source_name="a.txt", collection="bob")
    assert a.document_id == again.document_id
    assert a.document_id != b.document_id and a.sha256 == b.sha256


MADE_UP_PATENT = """<?xml version="1.0" encoding="UTF-8"?>
<us-patent-application>
<us-bibliographic-data-application><invention-title>Made-up cathode</invention-title>
</us-bibliographic-data-application>
<abstract><p>A made-up cathode material is described.</p></abstract>
<description><heading>BACKGROUND</heading><p>Known cathodes lose capacity on cycling.</p>
<table><tgroup cols="2"><thead><row><entry>Sample</entry><entry>Capacity</entry></row></thead>
<tbody><row><entry>A</entry><entry>180 mAh/g</entry></row></tbody></tgroup></table>
</description>
<claims><claim><claim-text>1. A cathode comprising lithium.</claim-text></claim></claims>
</us-patent-application>
"""


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(lambda: PdfParser().parse(text_pdf(), source_name="t.pdf"), id="pdf-text"),
        pytest.param(lambda: PdfParser().parse(table_pdf(), source_name="t.pdf"), id="pdf-table"),
        pytest.param(
            lambda: PlainTextParser().parse(
                ("Heading\n\n" + sentences(20) + "\n\fPage two.\n").encode(), source_name="t.txt"
            ),
            id="plain-text",
        ),
        pytest.param(
            lambda: PatentXmlParser().parse(MADE_UP_PATENT.encode(), source_name="p.xml"),
            id="patent-xml",
        ),
    ],
)
def test_documents_from_the_real_parsers_chunk_soundly(document):
    parsed = document()
    for settings in SETTINGS:
        chunks = StructureChunker(max_chars=settings[0], overlap_chars=settings[1]).chunk(parsed)
        assert chunks
        assert all_problems(chunks, parsed) == []
        assert coverage(parsed, chunks)["unaccounted"] == 0


def test_a_table_block_without_its_table_is_still_chunked():
    document = made_document(
        [[BlockDraft(text="a | b\nc | d", kind=BlockKind.table), para("After the table.")]]
    )
    chunks = StructureChunker().chunk(document)
    assert [c.kind for c in chunks] == [ChunkKind.table, ChunkKind.text]
    assert chunks[0].metadata["header_rows"] == 0


def test_a_heading_of_one_short_word_is_still_a_heading():
    # The bug this pins down: "Aim" has 3 characters, and the rule that drops crumbs of
    # formulas dropped it too, so the paragraph below lost its heading.
    document = made_document([[heading("Aim"), para("To measure the density of the pellets.")]])
    assert skipped_blocks(document) == []
    assert StructureChunker().chunk(document)[0].heading_path == ["Aim"]
