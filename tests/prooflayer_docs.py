"""Documents made by hand for the chunker and store tests.

Why made by hand and not parsed from a file: the expected answer of a test has to be worked
out by a person, not by the code under test. Here every page is a short list of blocks, so the
offsets can be counted on paper.
"""

from __future__ import annotations

from collections.abc import Sequence

from prooflayer.ids import document_id_for, sha256_hex, stable_id
from prooflayer.ingest.tables import build_table, table_text
from prooflayer.models import BlockDraft, BlockKind, Document, page_from_blocks

# A table as the tests write it: (rows, how many of them are header rows, caption or None).
TableSpec = tuple[list[list[str]], int, str | None]


def heading(words: str, level: int = 1, section: str | None = None) -> BlockDraft:
    return BlockDraft(text=words, kind=BlockKind.heading, heading_level=level, section=section)


def para(words: str, section: str | None = None) -> BlockDraft:
    return BlockDraft(text=words, section=section)


def made_document(
    pages: Sequence[Sequence[BlockDraft | TableSpec]],
    *,
    seed: str = "made",
    collection: str = "default",
    title: str = "A made document",
) -> Document:
    """A document from lists of blocks, one list per page. A `TableSpec` in a list becomes a
    table block plus its `Table`, the way the parsers build one."""
    digest = sha256_hex(seed.encode("utf-8"))
    document_id = document_id_for(collection, digest)
    built = []
    for number, items in enumerate(pages, start=1):
        drafts: list[BlockDraft] = []
        specs: dict[str, TableSpec] = {}
        for item in items:
            if isinstance(item, BlockDraft):
                drafts.append(item)
                continue
            table_id = stable_id("tbl", document_id, number, len(specs))
            specs[table_id] = item
            drafts.append(
                BlockDraft(text=table_text(item[0]), kind=BlockKind.table, table_id=table_id)
            )
        page = page_from_blocks(document_id, number, drafts)
        if specs:
            block_of = {b.table_id: b.block_id for b in page.blocks if b.table_id}
            tables = [
                build_table(
                    table_id=table_id,
                    page_number=number,
                    rows=rows,
                    header_rows=header_rows,
                    caption=caption,
                    block_id=block_of[table_id],
                )
                for table_id, (rows, header_rows, caption) in specs.items()
            ]
            page = page.model_copy(update={"tables": tables})
        built.append(page)
    return Document(
        document_id=document_id,
        collection=collection,
        title=title,
        source_name=f"{seed}.txt",
        media_type="text/plain",
        sha256=digest,
        parser="made/1",
        pages=built,
    )


def sentences(count: int, word: str = "pellet") -> str:
    """`count` different sentences, each a little over 50 characters, in one paragraph."""
    return " ".join(
        f"Sample {i} of the {word} batch was sintered at {900 + i} C for two hours."
        for i in range(1, count + 1)
    )


def cookbook(collection: str = "default", seed: str = "cookbook") -> Document:
    """Two pages: nested headings, a short and a long paragraph, a table, a page number."""
    return made_document(
        [
            [
                heading("Sintering of oxide pellets"),
                para("This report describes how the pellets were pressed and sintered."),
                heading("Method", level=2),
                para(sentences(12)),
                BlockDraft(text="1", kind=BlockKind.text),  # a page number
            ],
            [
                para("The furnace was cooled slowly so that the pellets did not crack."),
                heading("Results", level=2),
                (
                    [
                        ["Sample", "Temperature", "Density"],
                        ["A", "1070 C", "5.1 g/cm3"],
                        ["B", "1100 C", "5.3 g/cm3"],
                    ],
                    1,
                    "Table 1. Density after sintering.",
                ),
                para("Density rose with temperature, as Table 1 shows."),
                BlockDraft(text="arXiv:0000.00000v1", kind=BlockKind.other),
            ],
        ],
        seed=seed,
        collection=collection,
    )
