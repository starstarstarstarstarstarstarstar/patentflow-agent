"""Create the support items of a dataset: the 40 constructed items plus ONE seeded draw.

A support item asks one question of a human expert: does this quote, in this passage, support
this statement? This script decides WHICH items the expert will see, and in what order. It
never writes or edits a statement, a quote or a passage: every one is copied from its source.

Two sources:

1. `eval/verification_set.jsonl`: 40 items written on purpose to probe failure modes
   (origin "constructed"). Their passage text comes from the fixture corpus. Their old `gold`
   values were written by an AI, so they go to a SEPARATE file of provisional AI labels.
2. The 16 stored landscape benchmark runs (`benchmarks/results/Q*.json` name the runs, the run
   database holds them): what a real model really wrote (origin "system_output").

How the draw works (all of it is recorded in `sampling/support_draw.json`):

- Frame: every fact of the 16 runs, minus repeats, minus facts with no stored passage text,
  minus facts from documents the corpus rule excludes (SELECTION.md: notices, the examiner
  list, the privacy screen).
- Strata: the frame is split by what the verifier said. Facts the verifier held back are rare
  (about 1 in 8) but are where its mistakes are most informative, so they are over-sampled.
- Draw and order: by hash, not by a random-number generator (see `evalbench.sampling`).

Blindness: `support_items.jsonl` is what the labelling page reads, so it holds no verdict and
no stratum. The stratum of each drawn item is in `sampling/support_draw_strata.json`, which
the labelling page has no reason to open.

Run it (only the dataset's author can: it needs the private run database and lists):

  .venv/bin/python benchmarks/evalbench/draw_support_items.py           # write the files
  .venv/bin/python benchmarks/evalbench/draw_support_items.py --check   # write nothing, compare

This script sits outside the `evalbench` package because it imports PatentFlow (the run
schema and the verifier), which the package itself must not do.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from evalbench import corpus as corpus_tools
from evalbench import denylist, sampling
from evalbench.io import load_manifest, sha256_file
from evalbench.schema import LabelerKind, LabelPass, Origin, SupportItem, SupportLabelRecord
from patentflow.artsearch.extract import doc_from_root, iter_raw_documents
from patentflow.providers.uspto_bulk import split_concatenated
from patentflow.schemas import ResearchRun, Verification

# The sibling script holds the manifest and private-list helpers; reuse them, do not copy them.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_corpus as bc  # noqa: E402  (must come after the sys.path line above)
import checker_versions  # noqa: E402

# The draw was made on 2026-11-25 with checker version 3, and its strata are that checker's
# verdicts. The checker has changed since. To rebuild the same draw this script asks the frozen
# copy of version 3, never the current checker (see checker_versions.py for why).
VERIFIER_VERSION = 3
check_fact = checker_versions.frozen(VERIFIER_VERSION).check_fact

# ----------------------------------------------------------------------------- the frozen recipe
# Changing ANY value below makes a different draw. They were fixed on 2026-11-25, before any
# expert label existed, and are copied into support_draw.json.

SEED = "patent-chem-v1/support-draw/1"

# Stratum -> items per block of 20. Eight blocks give 80 / 24 / 32 / 24 = 160 items.
# The strata are defined by the verifier's own output and nothing else (see `stratum_of`).
PER_BLOCK = {
    "accepted": 10,
    "held_partial": 3,
    "held_quote_found": 4,
    "held_quote_missing": 3,
}
BLOCKS = 8
BATCH_1 = 60  # the 40 constructed items + the first block of the draw

STRATUM_DEFINITIONS = {
    "accepted": "verifier status 'supported'",
    "held_partial": "verifier status 'partial'",
    "held_quote_found": "verifier status 'unsupported' and its quote_in_passage check passed",
    "held_quote_missing": "verifier status 'unsupported' and its quote_in_passage check failed",
}

# The legacy labels carry no author and no date of their own. The only recorded fact is the
# commit that added the file, so that commit's time is used (git log: 435033e).
LEGACY_LABELLED_AT = "2026-11-18T03:55:59Z"
LEGACY_LABELER = "legacy-ai-unrecorded-model"
LEGACY_AUTHOR = "AI-assisted author of eval/verification_set.jsonl (model not recorded)"
NO_GUIDE = "none-pre-guide"  # these labels were made before any labelling guide existed

ITEMS_NAME = "support_items.jsonl"
AI_LABELS_NAME = "provisional/support_ai_labels.jsonl"
DRAW_NAME = "sampling/support_draw.json"
STRATA_NAME = "sampling/support_draw_strata.json"

DEFAULT_EXCLUDED_OUT = Path.home() / ".config" / "patentflow" / "evalbench_support_excluded.json"


def jsonl(records) -> str:
    """One JSON object per line, keys sorted: the same records always give the same bytes."""
    return "".join(
        json.dumps(r.model_dump(mode="json"), ensure_ascii=False, sort_keys=True) + "\n"
        for r in records
    )


# ----------------------------------------------------------------------------- the 40 legacy items


def fixture_passages(fixture_path: Path) -> dict[tuple[str, str], str]:
    """(document, passage id) -> text, for the fixture corpus.

    The fixture file stores no passage ids. PatentFlow numbers a document's passages 001, 002,
    ... in file order (`retrieval/index.py: load_fixture_documents`); the same rule is applied
    here, and a test checks the two agree.
    """
    raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    out = {}
    for d in raw["documents"]:
        pn = d["publication_number"]
        for i, p in enumerate(d.get("passages", [])):
            out[(pn, f"{pn}:{i + 1:03d}")] = p["text"]
    return out


def legacy_items(
    eval_path: Path, fixture_path: Path
) -> tuple[list[SupportItem], list[SupportLabelRecord]]:
    """The 40 constructed items, and their old `gold` values as provisional AI label records."""
    passages = fixture_passages(fixture_path)
    items, labels = [], []
    for line in eval_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        item_id = f"con-{row['id']}"
        items.append(
            SupportItem(
                item_id=item_id,
                doc_id=row["publication_number"],
                passage_id=row["passage_id"],
                family_id=row["publication_number"],
                statement=row["statement"],
                quote=row["quote"],
                # The address is the PAIR (document, passage). A passage id that exists but
                # belongs to another document is still a wrong address, so the text is None.
                passage_text=passages.get((row["publication_number"], row["passage_id"])),
                origin=Origin(
                    kind="constructed",
                    source=f"{eval_path.as_posix()}#{row['id']}",
                    produced_by=LEGACY_AUTHOR,
                ),
            )
        )
        labels.append(
            SupportLabelRecord(
                record_id=f"ai-legacy-{row['id']}",
                labeler_id=LEGACY_LABELER,
                labeler_kind=LabelerKind.ai,
                label_pass=LabelPass.first,
                guide_version=NO_GUIDE,
                created_at=LEGACY_LABELLED_AT,
                note=row.get("why", ""),
                item_id=item_id,
                label=row["gold"],
            )
        )
    return items, labels


# ----------------------------------------------------------------------------- the frame


def system_item_id(doc_id: str, passage_id: str, statement: str, quote: str) -> str:
    """An id made from the content only, so the same fact in two runs gets the same id.

    It must not depend on the verdict or the stratum: the labelling page shows item ids.
    \\x1f is the "unit separator" character; it cannot occur in the fields, so two different
    sets of fields can never join into the same text.
    """
    joined = "\x1f".join((doc_id, passage_id, statement, quote))
    return "sys-" + hashlib.sha256(joined.encode()).hexdigest()[:12]


def stratum_of(v: Verification) -> str:
    """The stratum of a fact, from the verifier's output alone."""
    status = v.status.value
    if status == "supported":
        return "accepted"
    if status == "partial":
        return "held_partial"
    if status == "unsupported":
        quote_found = [c.passed for c in v.checks if c.name == "quote_in_passage"]
        if len(quote_found) != 1:
            raise SystemExit(f"{v.fact_id}: expected exactly one quote_in_passage check")
        return "held_quote_found" if quote_found[0] else "held_quote_missing"
    raise SystemExit(f"{v.fact_id}: status {status!r} has no stratum; decide before drawing")


@dataclass
class Frame:
    items: dict[str, SupportItem]  # item id -> item, in first-seen order
    strata: dict[str, str]  # item id -> stratum
    runs: list[dict]  # one entry per source run, for the record
    facts_in_runs: int = 0
    dropped_repeat: int = 0
    dropped_no_passage_text: int = 0
    dropped_not_representable: int = 0


def read_runs(results_dir: Path, db_path: Path) -> list[tuple[str, ResearchRun, str]]:
    """(question id, run, sha256 of its stored JSON) for each Q*.json, in file-name order."""
    # mode=ro: open the database read-only, so this script cannot change a stored run.
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    out = []
    try:
        for path in sorted(results_dir.glob("Q*.json")):
            run_id = json.loads(path.read_text(encoding="utf-8"))["run_id"]
            row = con.execute("select run_json from runs where run_id = ?", (run_id,)).fetchone()
            if row is None:
                raise SystemExit(f"{path.name}: run {run_id} is not in {db_path}")
            digest = hashlib.sha256(row[0].encode()).hexdigest()
            out.append((path.stem, ResearchRun.model_validate_json(row[0]), digest))
    finally:
        con.close()
    return out


def build_frame(runs: list[tuple[str, ResearchRun, str]]) -> Frame:
    frame = Frame(items={}, strata={}, runs=[])
    for question_id, run, digest in runs:
        docs = {d.publication_number: d for d in run.documents}
        frame.runs.append(
            {
                "question_id": question_id,
                "run_id": run.run_id,
                "facts": len(run.facts),
                "model": run.llm_model,
                "run_json_sha256": digest,
            }
        )
        for fact in run.facts:
            frame.facts_in_runs += 1
            doc = docs.get(fact.publication_number)
            passage = doc.passage(fact.passage_id) if doc else None
            if passage is None or passage.publication_number != fact.publication_number:
                # Nothing was stored at the cited address, so there is no passage to show.
                frame.dropped_no_passage_text += 1
                continue
            item_id = system_item_id(
                fact.publication_number, fact.passage_id, fact.statement, fact.quote
            )
            # The verdict is recomputed with checker version 3, the one in use when the draw
            # was made (the verdict stored in the run is version 1).
            stratum = stratum_of(check_fact(fact, docs))
            if item_id in frame.items:
                if frame.strata[item_id] != stratum:
                    raise SystemExit(f"{item_id}: the same fact got two different verdicts")
                frame.dropped_repeat += 1
                continue
            try:
                item = SupportItem(
                    item_id=item_id,
                    doc_id=fact.publication_number,
                    passage_id=fact.passage_id,
                    family_id=fact.publication_number,
                    statement=fact.statement,
                    quote=fact.quote,
                    passage_text=passage.text,
                    origin=Origin(
                        kind="system_output",
                        source=f"{run.run_id}#{fact.fact_id}",
                        produced_by=run.llm_model,
                        note=f"landscape benchmark {question_id}",
                    ),
                )
            except ValueError:
                # e.g. an empty quote: the schema cannot hold it, and it is not rewritten to fit.
                frame.dropped_not_representable += 1
                continue
            frame.items[item_id] = item
            frame.strata[item_id] = stratum
    return frame


# ----------------------------------------------------------------------------- corpus exclusions

_PUBLICATION_NUMBER = re.compile(
    rb"<publication-reference>.*?<doc-number>\s*(\d+)\s*</doc-number>", re.S
)


def scan_documents(weekly_file: Path, wanted: set[str]) -> dict[str, tuple[str, str]]:
    """publication number -> (application number digits, all text of the XML record).

    The weekly file holds thousands of records and only a few are wanted, so each record's
    publication number is first read with a cheap text search near its top; only wanted
    records (and any record the search cannot read) are parsed as XML.
    """
    wanted_digits = {re.sub(r"\D", "", w[2:-2]) for w in wanted}
    found = {}
    for raw in iter_raw_documents(weekly_file):
        m = _PUBLICATION_NUMBER.search(raw[:8000])
        if m and m.group(1).decode() not in wanted_digits:
            continue
        chunks = list(split_concatenated(raw.decode("utf-8", errors="replace")))
        if not chunks:
            continue
        try:
            root = ET.fromstring(chunks[0])
        except ET.ParseError:
            continue
        if root.tag != "us-patent-application":
            continue
        art = doc_from_root(root, weekly_file.name, require_scope=False)
        if art is not None and art.pub_no in wanted:
            found[art.pub_no] = (re.sub(r"\D", "", art.appl_no), " ".join(root.itertext()))
    return found


def excluded_documents(
    frame: Frame,
    records: dict[str, tuple[str, str]],
    examiner_numbers: set[str],
    private_terms: list[denylist.PrivateTerm],
) -> dict[str, list[str]]:
    """document -> the exclusions of SELECTION.md that apply to it (only documents with any)."""
    lines_by_doc: dict[str, list[str]] = {}
    for item in frame.items.values():
        line = json.dumps(item.model_dump(mode="json"), ensure_ascii=False)
        lines_by_doc.setdefault(item.doc_id, []).append(line)
    out = {}
    for doc_id, lines in sorted(lines_by_doc.items()):
        application_number, record_text = records[doc_id]
        reasons = []
        if corpus_tools.notice_hits(record_text):
            reasons.append("a_notice")
        if application_number in examiner_numbers:
            reasons.append("b_examiner")
        if any(t.pattern.search(text) for t in private_terms for text in (record_text, *lines)):
            reasons.append("privacy_screen")
        if reasons:
            out[doc_id] = reasons
    return out


# ----------------------------------------------------------------------------- putting it together


def build(args: argparse.Namespace) -> tuple[dict[str, str], dict[str, list[str]], dict]:
    """Work out every output file as text. Returns (files, excluded documents, report numbers)."""
    private_terms = denylist.load_private_terms()
    if private_terms is None or not args.examiner_list.is_file():
        # Same rule as the corpus build: without both private lists the exclusions cannot be
        # applied, and skipping them silently would break the rule. Stop instead.
        raise SystemExit("the draw needs the private deny-list and the examiner list")
    examiner_numbers = bc.read_number_list(args.examiner_list)

    constructed, ai_labels = legacy_items(args.legacy, args.fixture)
    frame = build_frame(read_runs(args.results, args.db))

    wanted = {item.doc_id for item in frame.items.values()}
    records = scan_documents(args.weekly_file, wanted)
    missing = sorted(wanted - set(records))
    if missing:
        # A document that cannot be checked against the exclusions must not slip through.
        raise SystemExit(f"{len(missing)} documents are not in {args.weekly_file.name}")
    excluded = excluded_documents(frame, records, examiner_numbers, private_terms)

    usable = {i: s for i, s in frame.strata.items() if frame.items[i].doc_id not in excluded}
    by_stratum: dict[str, list[str]] = {name: [] for name in PER_BLOCK}
    for item_id, stratum in usable.items():
        by_stratum[stratum].append(item_id)
    allocation = {name: PER_BLOCK[name] * BLOCKS for name in PER_BLOCK}
    drawn = sampling.stratified_draw(by_stratum, allocation, SEED)
    draw_order = sampling.blocked_order(drawn, PER_BLOCK, SEED)

    # The fixed labelling order: the constructed items in file order, then the draw.
    ordered_items = constructed + [frame.items[i] for i in draw_order]
    order = [item.item_id for item in ordered_items]
    if len(order) != len(set(order)):
        raise SystemExit("two items share an id")
    stratum_of_item = {i: s for s, ids in drawn.items() for i in ids}
    batch_1_drawn = [i for i in order[:BATCH_1] if i in stratum_of_item]

    reason_counts = Counter(r for reasons in excluded.values() for r in reasons)
    draw_record = {
        "schema": "support-draw/1",
        "seed": SEED,
        "method": (
            "Within each stratum the candidate ids are sorted by sha256('<seed>:draw:<item id>') "
            "and taken from the top. The i-th id drawn from a stratum (counting from 0) goes to "
            "block i // per_block. Inside a block ids are sorted by sha256('<seed>:order:<item "
            "id>'). Code: evalbench.sampling."
        ),
        "verifier_version": VERIFIER_VERSION,
        "sources": {
            "runs": frame.runs,
            "weekly_files": {args.weekly_file.name: sha256_file(args.weekly_file)},
        },
        "frame": {
            "facts_in_runs": frame.facts_in_runs,
            "dropped_repeat_of_an_earlier_fact": frame.dropped_repeat,
            "dropped_no_passage_text": frame.dropped_no_passage_text,
            "dropped_not_representable": frame.dropped_not_representable,
            "documents": len(wanted),
            "documents_excluded": {
                name: reason_counts.get(name, 0)
                for name in ("a_notice", "b_examiner", "privacy_screen")
            },
            "documents_excluded_total": len(excluded),
            "facts_dropped_with_excluded_documents": len(frame.items) - len(usable),
            "usable": len(usable),
        },
        "strata": [
            {
                "name": name,
                "definition": STRATUM_DEFINITIONS[name],
                "available": len(by_stratum[name]),
                "allocated": allocation[name],
                "drawn": len(drawn[name]),
                "per_block": PER_BLOCK[name],
            }
            for name in PER_BLOCK
        ],
        "block_size": sum(PER_BLOCK.values()),
        "blocks": BLOCKS,
        "constructed": {
            "source": args.legacy.as_posix(),
            "items": len(constructed),
            "passage_text_null": sum(1 for i in constructed if i.passage_text is None),
        },
        "batch_1": {
            "size": min(BATCH_1, len(order)),
            "constructed": sum(1 for i in order[:BATCH_1] if i not in stratum_of_item),
            "drawn": len(batch_1_drawn),
            "drawn_by_stratum": {
                name: sum(1 for i in batch_1_drawn if stratum_of_item[i] == name)
                for name in PER_BLOCK
            },
        },
        "items_total": len(order),
        "order": order,
    }
    strata_record = {
        "schema": "support-draw-strata/1",
        "note": (
            "Stratum of each drawn item, needed to weight estimates. Kept out of "
            "support_items.jsonl and support_draw.json so that neither can show a verdict."
        ),
        "strata": {i: stratum_of_item[i] for i in sorted(stratum_of_item)},
    }
    files = {
        ITEMS_NAME: jsonl(ordered_items),
        AI_LABELS_NAME: jsonl(ai_labels),
        DRAW_NAME: json.dumps(draw_record, indent=2, ensure_ascii=False) + "\n",
        STRATA_NAME: json.dumps(strata_record, indent=2, ensure_ascii=False) + "\n",
    }
    return files, excluded, draw_record


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--out", type=Path, default=Path("datasets/patent-chem-v1"))
    ap.add_argument("--legacy", type=Path, default=Path("eval/verification_set.jsonl"))
    ap.add_argument(
        "--fixture", type=Path, default=Path("data/fixtures/sodium_ion_anode_snippets.json")
    )
    ap.add_argument("--results", type=Path, default=Path("benchmarks/results"))
    ap.add_argument("--db", type=Path, default=Path("var/patentflow.sqlite3"))
    ap.add_argument("--weekly-file", type=Path, default=Path("data/raw/ipa241226.zip"))
    ap.add_argument("--examiner-list", type=Path, default=bc.DEFAULT_EXAMINER_LIST)
    ap.add_argument("--excluded-out", type=Path, default=DEFAULT_EXCLUDED_OUT)
    ap.add_argument(
        "--check", action="store_true", help="write nothing; compare with the files on disk"
    )
    args = ap.parse_args(argv)

    files, excluded, record = build(args)

    if args.check:
        different = [
            name
            for name, text in files.items()
            if not (args.out / name).is_file()
            or (args.out / name).read_text(encoding="utf-8") != text
        ]
        for name in different:
            print(f"DIFFERENT: {name}")
        print(f"check: {len(files) - len(different)} of {len(files)} files identical")
        return 1 if different else 0

    for name, text in files.items():
        target = args.out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    # Which documents were excluded, and why, stays outside the repository (as for the corpus).
    args.excluded_out.parent.mkdir(parents=True, exist_ok=True)
    args.excluded_out.write_text(json.dumps(excluded, indent=2, sort_keys=True) + "\n")
    old = load_manifest(args.out)
    bc.pin_manifest(
        args.out,
        name=old.name,
        version=old.version,
        guide_version=old.guide_version,
        description=old.description,
    )
    print(json.dumps({k: v for k, v in record.items() if k not in ("order", "sources")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
