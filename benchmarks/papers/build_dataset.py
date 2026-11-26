"""Build `datasets/papers-mini-v0` from the PDFs that fetch_papers.py downloaded.

    .venv/bin/python benchmarks/papers/build_dataset.py            # write the dataset
    .venv/bin/python benchmarks/papers/build_dataset.py --check    # build again in a scratch
                                                                   # folder and compare

What it does, in order:

1. Reads each PDF with the engine's own parser (`prooflayer.ingest.PdfParser`, build step 09)
   and cuts it with the engine's chunker (`StructureChunker`, build step 10). One chunk becomes
   one passage of the corpus. Nothing is corrected by hand: what the parser got wrong is in the
   corpus the way the parser left it.
2. Finds sentences in the body text (`evalbench.planted.sentences`), and for each kind of fault
   keeps two per paper. Which two is decided by a checksum of the sentence, so nobody chose.
3. Writes two support items per kept sentence: a CLEAN one (the statement is the sentence
   itself) and a FAULT one (the statement is the sentence with one planted change).

No model is called. No item was judged by a person or by a model, and none is said to be.

Why the item ids are plain numbers (`pm0-0001`) and say nothing about clean or fault: an id is
shown to whatever is being tested. A judge that could read "clean" in the id would pass the
test without reading the statement. What each item is stands in `construction.jsonl`.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

from evalbench.io import file_entry, save_manifest
from evalbench.planted import (
    CONDITIONS,
    FAULT_KINDS,
    condition_has_number,
    find_entities,
    plant,
    sentences,
    stable_rank,
)
from evalbench.schema import (
    CorpusDocument,
    CorpusPassage,
    DatasetManifest,
    Origin,
    SupportItem,
)
from prooflayer.chunk import StructureChunker
from prooflayer.ingest import PdfParser
from prooflayer.models import ChunkKind

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PAPERS = HERE / "papers.json"
PDFS = ROOT / "data" / "papers"
DATASET = ROOT / "datasets" / "papers-mini-v0"
NAME, VERSION = "papers-mini-v0", "0.1.0"
PER_KIND = 2  # fault items of each kind taken from each paper
# The scarcest kind chooses first. A sentence is used once, and if "added_condition" (which
# fits every sentence) went first it could take the only sentence of a paper that has a unit.
KIND_ORDER = ("unit", "entity", "number", "negation", "added_condition")
# Parts of a paper that are not what the paper says: lists of other people's work, thanks,
# and the front matter of a publisher.
NOT_BODY = re.compile(
    r"references|bibliography|acknowledg|funding|author contributions|data availability|"
    r"declaration|conflict|competing|keywords|ccs concepts|code availability",
    re.I,
)
# Words that mark an address or an entry of a reference list that sits under no such heading.
NOT_A_CLAIM = re.compile(
    r"Proceedings|Reference Format|University|Department|Institute|Conference|Journal|Press\b|"
    r"Licensed|Copyright|Permission",
)
WRITTEN = "2026-11-26"
LIMITS = (
    "No person and no model judged any of these items: clean and fault are known only because "
    "a script made each statement from its quote, the clean statements repeat the quote word "
    "for word, and the faults are of five scripted kinds, so this measures less than an expert "
    "label would."
)


def read_papers() -> list[dict]:
    return json.loads(PAPERS.read_text(encoding="utf-8"))["papers"]


def doc_id_of(paper: dict) -> str:
    return f"arxiv:{paper['arxiv_id']}{paper['version']}"


def parse(paper: dict):
    """One paper through the engine: bytes -> Document -> chunks. Refuses bytes it does not know."""
    path = PDFS / paper["arxiv_id"] / f"{paper['arxiv_id']}{paper['version']}.pdf"
    if not path.is_file():
        raise SystemExit(f"{path} is missing: run benchmarks/papers/fetch_papers.py fetch")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != paper["sha256"]:
        # Other bytes can put a line break elsewhere, and then the passages and the items
        # would differ from the released ones while carrying the same version number.
        raise SystemExit(f"{path}: sha256 {digest} is not the one in papers.json")
    document = PdfParser().parse(data, source_name=path.name, collection=NAME)
    return document, StructureChunker().chunk(document)


def body_sentences(chunks) -> list[dict]:
    """Every usable sentence of the body text, once, with the passage it was cut from."""
    out: list[dict] = []
    seen: set[str] = set()
    for chunk in chunks:
        if chunk.kind is not ChunkKind.text or NOT_BODY.search(" ".join(chunk.heading_path)):
            continue
        for start, end in sentences(chunk.text):
            text = chunk.text[start:end]
            # Chunks overlap by 150 characters, so one sentence can sit in two of them.
            if text in seen or NOT_A_CLAIM.search(text):
                continue
            seen.add(text)
            out.append({"chunk": chunk, "text": text})
    return out


def build(folder: Path) -> dict:
    """Write every generated file into `folder` and return the facts printed at the end."""
    folder.mkdir(parents=True, exist_ok=True)
    documents: list[CorpusDocument] = []
    records: list[dict] = []
    per_paper: list[dict] = []
    conditions_used = 0
    parser_name = chunker_name = pymupdf_version = ""

    for paper in read_papers():
        doc_id = doc_id_of(paper)
        document, chunks = parse(paper)
        parser_name, chunker_name = document.parser, chunks[0].chunker
        pymupdf_version = str(document.metadata.get("pymupdf_version", ""))
        passage_id = {c.chunk_id: f"{doc_id}:c{c.ordinal:04d}" for c in chunks}
        documents.append(
            CorpusDocument(
                doc_id=doc_id,
                title=paper["title"],
                passages=tuple(
                    CorpusPassage(
                        passage_id=passage_id[c.chunk_id],
                        section=" > ".join(c.heading_path),
                        text=c.text,
                    )
                    for c in chunks
                ),
                meta={
                    "arxiv_id": paper["arxiv_id"],
                    "version": paper["version"],
                    "authors": paper["authors"],
                    "licence": paper["licence"],
                    "source_url": paper["abs_url"],
                    "pdf_sha256": paper["sha256"],
                    "categories": paper["categories"],
                },
            )
        )

        candidates = body_sentences(chunks)
        entities = find_entities(" ".join(c["text"] for c in candidates))
        used: set[str] = set()
        chosen = dict.fromkeys(FAULT_KINDS, 0)
        for kind in KIND_ORDER:
            ranked = sorted(
                (c for c in candidates if c["text"] not in used),
                key=lambda c, kind=kind: stable_rank(f"{NAME}|{doc_id}|{kind}", c["text"]),
            )
            for candidate in ranked:
                if chosen[kind] == PER_KIND:
                    break
                made = plant(kind, candidate["text"], entities=entities, pick=conditions_used)
                if made is None:
                    continue
                if kind == "added_condition":
                    conditions_used += 1  # so clauses with and without a number take turns
                used.add(candidate["text"])
                chosen[kind] += 1
                chunk = candidate["chunk"]
                common = {
                    "doc_id": doc_id,
                    "passage_id": passage_id[chunk.chunk_id],
                    "passage_text": chunk.text,
                    "quote": candidate["text"],
                    "pair": f"{doc_id}|{kind}|{chosen[kind]}",
                }
                records.append(
                    {**common, "role": "clean", "pair_kind": kind, "statement": candidate["text"]}
                )
                records.append(
                    {
                        **common,
                        "role": "fault",
                        "pair_kind": kind,
                        "statement": made.statement,
                        "changed_from": made.changed_from,
                        "changed_to": made.changed_to,
                    }
                )
        meta = document.metadata
        references = [
            c
            for c in chunks
            if re.search("references|bibliography", " ".join(c.heading_path), re.I)
        ]
        text_chunks = [c for c in chunks if c.kind is ChunkKind.text]
        per_paper.append(
            {
                "doc_id": doc_id,
                "pages": len(document.pages),
                "two_column_pages": len([p for p in str(meta["two_column_pages"]).split(",") if p]),
                "tables": meta["tables"],
                "table_candidates_dropped": meta["table_candidates_dropped"],
                "blocks_cut_side_by_side": meta["blocks_cut_side_by_side"],
                "line_end_hyphens_removed": meta["line_end_hyphens_removed"],
                "line_end_hyphens_kept": meta["line_end_hyphens_kept"],
                "headings": sum(
                    len([b for b in p.blocks if b.kind.value == "heading"]) for p in document.pages
                ),
                "chunks": len(chunks),
                "table_chunks": len(chunks) - len(text_chunks),
                "references_heading_found": bool(references),
                "chunks_under_references": len(references),
                # A chunk where fewer than 6 characters in 10 are plain letters: formulas in
                # pieces, a table read as text, or a list of numbers.
                "text_chunks_mostly_not_words": sum(
                    1
                    for c in text_chunks
                    if sum(ch.isalpha() and ch.isascii() for ch in c.text) / len(c.text) < 0.6
                ),
                "unknown_characters": sum(c.text.count("�") for c in chunks),
                "body_sentences_usable": len(candidates),
                "names_found": len(entities),
                "faults_planted": dict(chosen),
            }
        )

    # A repeatable shuffle, then plain numbers as ids: the id gives nothing away.
    records.sort(key=lambda r: stable_rank(f"{NAME}|order", f"{r['pair']}|{r['role']}"))
    for number, record in enumerate(records, start=1):
        record["item_id"] = f"pm0-{number:04d}"
    by_pair: dict[str, dict[str, str]] = {}
    for record in records:
        by_pair.setdefault(record["pair"], {})[record["role"]] = record["item_id"]

    origin = Origin(
        kind="constructed",
        source="benchmarks/papers/build_dataset.py",
        produced_by="a deterministic script (evalbench.planted); no model, no person",
    )
    items = [
        SupportItem(
            item_id=r["item_id"],
            doc_id=r["doc_id"],
            passage_id=r["passage_id"],
            family_id=r["doc_id"],
            statement=r["statement"],
            quote=r["quote"],
            passage_text=r["passage_text"],
            origin=origin,
        )
        for r in records
    ]
    construction = []
    for r in records:
        other = "fault" if r["role"] == "clean" else "clean"
        entry = {
            "item_id": r["item_id"],
            "role": r["role"],
            "fault_kind": r["pair_kind"] if r["role"] == "fault" else None,
            # The clean item and the fault item made from the same quote are a pair.
            "pair_item": by_pair[r["pair"]][other],
            "pair_kind": r["pair_kind"],
            "changed_from": r.get("changed_from"),
            "changed_to": r.get("changed_to"),
        }
        if entry["fault_kind"] == "added_condition":
            entry["condition_has_number"] = condition_has_number(r["changed_to"])
        construction.append(entry)

    def dump(record) -> str:
        return json.dumps(record, ensure_ascii=False, sort_keys=True)

    # mtime=0: gzip otherwise writes the time of day into the file, and then two builds of the
    # same text would have two checksums.
    with (
        (folder / "corpus.jsonl.gz").open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as fh,
    ):
        for document in documents:
            fh.write((dump(document.model_dump(mode="json")) + "\n").encode("utf-8"))
    (folder / "support_items.jsonl").write_text(
        "".join(dump(i.model_dump(mode="json")) + "\n" for i in items), encoding="utf-8"
    )
    (folder / "construction.jsonl").write_text(
        "".join(dump(c) + "\n" for c in construction), encoding="utf-8"
    )
    faults = [c for c in construction if c["role"] == "fault"]
    facts = {
        "schema": "evalbench.label_facts/1",
        "dataset_name": NAME,
        "dataset_version": VERSION,
        "source": "datasets/papers-mini-v0/construction.jsonl (written by benchmarks/papers/build_dataset.py)",
        "written": WRITTEN,
        "clean_items": sorted(c["item_id"] for c in construction if c["role"] == "clean"),
        "planted_fault_items": sorted(c["item_id"] for c in faults),
        "planted_fault_kinds": {
            c["item_id"]: c["fault_kind"] for c in sorted(faults, key=lambda c: c["item_id"])
        },
        # Nobody labelled this dataset, so there is no labeller whose attention could be checked.
        "attention_read_only_items": [],
        "attention_announced_items": [],
        "attention_not_counted": {},
        "ai_led_items": [],
        "limits": LIMITS,
    }
    (folder / "construction_facts.json").write_text(
        json.dumps(facts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    sources = [
        {
            "doc_id": doc_id_of(p),
            **{
                k: p[k]
                for k in (
                    "arxiv_id",
                    "version",
                    "licence",
                    "abs_url",
                    "pdf_url",
                    "title",
                    "authors",
                    "categories",
                    "sha256",
                    "bytes",
                    "chosen_by",
                )
            },
        }
        for p in read_papers()
    ]
    (folder / "sources.json").write_text(
        json.dumps({"papers": sources}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    info = {
        "built_by": "benchmarks/papers/build_dataset.py",
        "parser": parser_name,
        "pymupdf_version": pymupdf_version,
        "chunker": chunker_name,
        "fault_kinds": list(FAULT_KINDS),
        "per_kind_per_paper": PER_KIND,
        "conditions": list(CONDITIONS),
        "papers": per_paper,
    }
    (folder / "build_info.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # Pin every file in the folder, the hand-written ones (README.md, SOURCES.md) included.
    files = {
        p.relative_to(folder).as_posix(): file_entry(p)
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p.name != "dataset.json"
    }
    save_manifest(
        folder,
        DatasetManifest(
            name=NAME,
            version=VERSION,
            guide_version="none",  # there is no labelling guide: nothing here is labelled
            description=(
                "Fifteen open-access arXiv papers (CC BY 4.0 or CC0 1.0), parsed by the engine, "
                "with support items whose answer is known by construction. No human label."
            ),
            files=files,
        ),
    )
    return {
        "papers": len(documents),
        "passages": sum(len(d.passages) for d in documents),
        "items": len(items),
        "clean": len(items) - len(faults),
        "faults": {k: sum(1 for c in faults if c["fault_kind"] == k) for k in FAULT_KINDS},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="rebuild elsewhere and compare")
    args = parser.parse_args()
    if not args.check:
        print(json.dumps(build(DATASET), indent=2))
        return 0
    generated = (
        "corpus.jsonl.gz",
        "support_items.jsonl",
        "construction.jsonl",
        "construction_facts.json",
        "sources.json",
        "build_info.json",
    )
    with tempfile.TemporaryDirectory() as scratch:
        build(Path(scratch))
        different = [
            name
            for name in generated
            if (Path(scratch) / name).read_bytes() != (DATASET / name).read_bytes()
        ]
    print(
        f"rebuilt {len(generated)} generated files; different from the dataset: {different or 'none'}"
    )
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
