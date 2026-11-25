"""Build, or rebuild, the frozen corpus of a patent dataset from USPTO weekly files.

The rule this script applies is written in `datasets/patent-chem-v1/SELECTION.md`, which was
committed before any document was fetched. Read that file first; this one only carries it out.

Three commands:

  select    Apply the rule to the weekly file(s): pick by main CPC subclass, apply the
            exclusions, check the floor, apply the size cut. Writes the list of included
            document ids, the corpus file, the measured numbers and the manifest.
            Needs two private files (see --examiner-list and the private deny-list), so only
            the dataset's author can run it.

  build     Regenerate `corpus.jsonl.gz` from the public weekly file(s) plus the committed
            `included_doc_ids.tsv`. Needs no private file: anyone can run it. With --check it
            writes nothing and reports whether the result matches the recorded checksums.

  manifest  Re-pin every frozen file of the dataset folder in `dataset.json`.

Getting a weekly file (about 150 MB, needs a free USPTO Open Data Portal key):

  USPTO_ODP_API_KEY=... patentflow pgpub-download --file ipa210107.zip

This script sits outside the `evalbench` package on purpose: it reuses PatentFlow's XML
parsers, and the package itself must not import PatentFlow (tests/test_evalbench_boundary.py).

The weekly files are untrusted data: they are only ever read as XML text, and no DTD or
external entity is loaded (the parser drops the DOCTYPE before parsing).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zlib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from evalbench import corpus as corpus_tools
from evalbench import denylist
from evalbench.io import MANIFEST_NAME, file_entry, load_manifest, save_manifest, sha256_file
from evalbench.schema import CorpusDocument, CorpusPassage, DatasetManifest
from patentflow.artsearch.extract import ArtDoc, doc_from_root, iter_raw_documents
from patentflow.providers.uspto_bulk import split_concatenated

# The six main CPC subclasses of SELECTION.md, rule 3.
SUBCLASSES = ("B01D", "B01J", "C01B", "C01G", "C02F", "C25B")
FLOOR = 300

CORPUS_NAME = "corpus.jsonl.gz"
INCLUDED_NAME = "included_doc_ids.tsv"
INFO_NAME = "build_info.json"

DEFAULT_EXAMINER_LIST = (
    Path.home() / ".config" / "patentflow" / "evalbench_examiner_applications.txt"
)
DEFAULT_EXCLUDED_OUT = Path.home() / ".config" / "patentflow" / "evalbench_corpus_excluded.json"

# Folders of a dataset that are NOT pinned by the manifest: labels grow with every judgment,
# and drafts are not part of the release until the owner freezes them.
UNPINNED_DIRS = ("labels", "drafts")


@dataclass
class Candidate:
    """One application whose main CPC subclass is one of the six, before any exclusion."""

    doc: CorpusDocument
    application_number: str  # digits only; used for exclusion (b), never written to the corpus
    record_text: str  # every text node of the XML record; what the notice test reads
    weekly_file: str


@dataclass
class WeekStats:
    records: int = 0  # XML records in the file (applications plus anything else)
    applications: int = 0  # records that are published applications
    unparseable: int = 0
    no_main_cpc: int = 0
    main_not_first_listed: int = 0  # should stay 0: SELECTION.md says main == first listed
    candidates: int = 0
    per_class: Counter = field(default_factory=Counter)


def _cpc_text(el: ET.Element) -> str:
    """<section>C</section><class>01</class>... -> 'C01B32/05' (the form the parser prints)."""

    def part(tag: str) -> str:
        return (el.findtext(tag) or "").strip()

    return f"{part('section')}{part('class')}{part('subclass')}{part('main-group')}/{part('subgroup') or '00'}"


def _passages(doc_id: str, art: ArtDoc) -> tuple[CorpusPassage, ...]:
    """Give every paragraph an id that is the same on every build.

    The ids follow PatentFlow's own style so a citation made by PatentFlow can be looked up
    here: `<doc>:abs1`, `<doc>:[0023]` (the printed paragraph number), `<doc>:claim3`.
    A table or list with no printed number is filed under the paragraph it follows
    (`[~0041]`). When that would repeat an id, a counter is added (`[~0041.2]`), because the
    schema requires every passage id in a document to be different.
    """
    out: list[CorpusPassage] = []
    seen: Counter = Counter()
    for p in art.paras:
        if p.section == "abstract":
            tag = f"abs{p.num}"
        elif p.section == "claims":
            tag = f"claim{p.num}"
        else:
            tag = f"[{p.num}]"
        tag = re.sub(r"\s+", "", tag)  # an id may not contain a space
        seen[tag] += 1
        if seen[tag] > 1:
            tag = f"{tag[:-1]}.{seen[tag]}]" if tag.endswith("]") else f"{tag}.{seen[tag]}"
        out.append(CorpusPassage(passage_id=f"{doc_id}:{tag}", section=p.section, text=p.text))
    return tuple(out)


def scan_week(path: Path, stats: WeekStats | None = None) -> Iterator[Candidate]:
    """Yield every application in one weekly file whose MAIN CPC subclass is one of the six."""
    stats = stats if stats is not None else WeekStats()
    for raw in iter_raw_documents(path):
        stats.records += 1
        chunks = list(split_concatenated(raw.decode("utf-8", errors="replace")))
        if not chunks:
            stats.unparseable += 1
            continue
        try:
            root = ET.fromstring(chunks[0])
        except ET.ParseError:
            stats.unparseable += 1
            continue
        if root.tag != "us-patent-application":
            continue  # e.g. a sequence listing shipped as its own record
        stats.applications += 1
        bib = root.find("us-bibliographic-data-application")
        main = (
            bib.find("classifications-cpc/main-cpc/classification-cpc") if bib is not None else None
        )
        if main is None:
            stats.no_main_cpc += 1
            continue
        if next(bib.iter("classification-cpc")) is not main:
            stats.main_not_first_listed += 1
        main_code = _cpc_text(main)
        sub = corpus_tools.subclass_of(main_code)
        if sub not in SUBCLASSES:
            continue
        # require_scope=False: the art-search parser has its own, different CPC scope. Here the
        # choice was already made above, by the main CPC alone.
        art = doc_from_root(root, path.name, require_scope=False)
        if art is None:
            stats.unparseable += 1
            continue
        stats.candidates += 1
        stats.per_class[sub] += 1
        meta: dict[str, str | list[str]] = {
            "main_cpc": main_code,
            "main_subclass": sub,
            "cpc": list(art.cpc),
            "kind": "published application",
            "source_file": path.name,
        }
        # Dates can be missing in the source; a missing fact is left out, not written as "".
        for key, value in (("publication_date", art.pub_date), ("filing_date", art.filing_date)):
            if value:
                meta[key] = value
        doc = CorpusDocument(
            doc_id=art.pub_no, title=art.title, passages=_passages(art.pub_no, art), meta=meta
        )
        yield Candidate(
            doc=doc,
            application_number=re.sub(r"\D", "", art.appl_no),
            record_text=" ".join(root.itertext()),
            weekly_file=path.name,
        )


def read_number_list(path: Path) -> set[str]:
    """A private list file: one application number per line, '#' starts a comment."""
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        digits = re.sub(r"\D", "", line.split("#", 1)[0])
        if digits:
            out.add(digits)
    return out


def exclusion_reasons(
    cand: Candidate, examiner_numbers: set[str], private_terms: list[denylist.PrivateTerm]
) -> list[str]:
    """Every exclusion of SELECTION.md that applies to this candidate (often none)."""
    reasons = []
    if corpus_tools.notice_hits(cand.record_text):
        reasons.append("a_notice")
    if cand.application_number in examiner_numbers:
        reasons.append("b_examiner")
    line = json.dumps(cand.doc.model_dump(mode="json"), ensure_ascii=False)
    if any(t.pattern.search(cand.record_text) or t.pattern.search(line) for t in private_terms):
        reasons.append("privacy_screen")
    return reasons


def read_included(path: Path) -> dict[str, str]:
    """included_doc_ids.tsv -> {doc_id: weekly file it comes from}."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            doc_id, weekly_file = line.split("\t")
            out[doc_id] = weekly_file
    return out


def build_from_included(included: dict[str, str], bulk_dir: Path) -> list[CorpusDocument]:
    """The public rebuild: read each weekly file once and keep exactly the listed documents."""
    docs = []
    for weekly_file in sorted(set(included.values())):
        path = bulk_dir / weekly_file
        if not path.is_file():
            raise SystemExit(
                f"missing weekly file {path}: download it first (see this script's help)"
            )
        docs.extend(c.doc for c in scan_week(path) if included.get(c.doc.doc_id) == weekly_file)
    missing = sorted(set(included) - {d.doc_id for d in docs})
    if missing:
        raise SystemExit(f"{len(missing)} listed documents were not found, e.g. {missing[:3]}")
    return docs


def pin_manifest(
    folder: Path, *, name: str, version: str, guide_version: str, description: str
) -> DatasetManifest:
    """Write dataset.json with a checksum for every frozen file in the folder."""
    files = {}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if not path.is_file() or rel.name == MANIFEST_NAME or rel.parts[0] in UNPINNED_DIRS:
            continue
        files[rel.as_posix()] = file_entry(path)
    manifest = DatasetManifest(
        name=name,
        version=version,
        guide_version=guide_version,
        description=description,
        files=files,
    )
    save_manifest(folder, manifest)
    return manifest


DESCRIPTION = (
    "US published patent applications from the first USPTO publication week(s) of 2021 whose main "
    "CPC subclass is C01B, C01G, C02F, C25B, B01D or B01J. Selection rule: SELECTION.md."
)


def cmd_select(args: argparse.Namespace) -> int:
    private_terms = denylist.load_private_terms()
    if private_terms is None or not args.examiner_list.is_file():
        # Without both private lists the exclusions cannot be applied, and a corpus built
        # without them would silently break the rule. Stop instead.
        raise SystemExit(
            "select needs the private deny-list and the examiner list; neither may be skipped"
        )
    examiner_numbers = read_number_list(args.examiner_list)

    kept: list[Candidate] = []
    excluded: dict[str, list[str]] = {}
    weeks_info = []
    for name in args.weeks:
        stats = WeekStats()
        week_kept = 0
        for cand in scan_week(args.bulk_dir / name, stats):
            reasons = exclusion_reasons(cand, examiner_numbers, private_terms)
            if reasons:
                excluded[cand.doc.doc_id] = reasons
            else:
                kept.append(cand)
                week_kept += 1
        weeks_info.append(
            {
                "weekly_file": name,
                "records": stats.records,
                "applications": stats.applications,
                "unparseable": stats.unparseable,
                "no_main_cpc": stats.no_main_cpc,
                "main_not_first_listed": stats.main_not_first_listed,
                "candidates_in_six_subclasses": stats.candidates,
                "candidates_per_class": dict(sorted(stats.per_class.items())),
                "kept_after_exclusions": week_kept,
            }
        )
        print(f"{name}: {stats.candidates} candidates, {week_kept} kept; running total {len(kept)}")
        if len(kept) >= FLOOR:
            break  # whole weeks only: the week that meets the floor is the last one read
    weeks_used = [w["weekly_file"] for w in weeks_info]
    if len(kept) < FLOOR:
        print(f"FLOOR NOT MET ({len(kept)} < {FLOOR}): add the next weekly file and run again")
        return 3

    after_cut = corpus_tools.size_cut([c.doc for c in kept], args.max_bytes)
    cut_ids = {d.doc_id for d in after_cut}
    week_of = {c.doc.doc_id: c.weekly_file for c in kept}

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    lines = [f"{doc_id}\t{week_of[doc_id]}" for doc_id in sorted(cut_ids)]
    (out / INCLUDED_NAME).write_text(
        "# doc_id <tab> USPTO weekly file it is read from. Written by build_corpus.py select.\n"
        + "\n".join(lines)
        + "\n",
        encoding="utf-8",
    )
    facts = corpus_tools.write_corpus(after_cut, out / CORPUS_NAME)

    reason_counts = Counter(r for reasons in excluded.values() for r in reasons)
    info = {
        "rule": "SELECTION.md",
        "weeks": weeks_info,
        "weeks_used": weeks_used,
        "floor": FLOOR,
        "candidates": sum(w["candidates_in_six_subclasses"] for w in weeks_info),
        # A document can match more than one exclusion, so these can add up to more than
        # `excluded_documents`.
        "excluded_by_reason": {
            "a_copyright_or_mask_work_notice": reason_counts["a_notice"],
            "b_labeller_is_or_was_examiner": reason_counts["b_examiner"],
            "privacy_screen": reason_counts["privacy_screen"],
        },
        "excluded_documents": len(excluded),
        "kept_after_exclusions": len(kept),
        "removed_by_size_cut": len(kept) - len(after_cut),
        "max_bytes": args.max_bytes,
        "documents": facts["documents"],
        "documents_per_class": dict(
            sorted(Counter(d.meta["main_subclass"] for d in after_cut).items())
        ),
        "documents_per_week": dict(sorted(Counter(week_of[d.doc_id] for d in after_cut).items())),
        "passages": facts["passages"],
        "compressed_bytes": facts["compressed_bytes"],
        "uncompressed_bytes": facts["uncompressed_bytes"],
        "sha256": facts["sha256"],
        # The checksum of the text before compression. Compare this one across machines:
        # two builds of the zlib library can compress the same text into different bytes.
        "uncompressed_sha256": facts["uncompressed_sha256"],
        "zlib_version": zlib.ZLIB_RUNTIME_VERSION,
    }
    (out / INFO_NAME).write_text(
        json.dumps(info, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # Which documents were excluded stays on this machine. The repository gets the counts only.
    args.excluded_out.parent.mkdir(parents=True, exist_ok=True)
    args.excluded_out.write_text(
        json.dumps(excluded, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    args.excluded_out.chmod(0o600)

    pin_manifest(
        out,
        name=args.name,
        version=args.version,
        guide_version=args.guide_version,
        description=DESCRIPTION,
    )
    print(json.dumps({k: v for k, v in info.items() if k != "weeks"}, indent=2, sort_keys=True))
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    out = args.out
    docs = build_from_included(read_included(out / INCLUDED_NAME), args.bulk_dir)
    if not args.check:
        facts = corpus_tools.write_corpus(docs, out / CORPUS_NAME)
        print(json.dumps(facts, indent=2, sort_keys=True))
        return 0
    # --check: build in memory and compare with what the dataset recorded.
    import hashlib

    raw = corpus_tools.corpus_lines(docs)
    packed = corpus_tools.corpus_gzip(docs)
    info = json.loads((out / INFO_NAME).read_text(encoding="utf-8"))
    same_text = hashlib.sha256(raw).hexdigest() == info["uncompressed_sha256"]
    same_file = hashlib.sha256(packed).hexdigest() == sha256_file(out / CORPUS_NAME)
    print(f"documents rebuilt: {len(docs)}")
    print(f"uncompressed text identical to the recorded checksum: {same_text}")
    print(f"compressed file identical to {CORPUS_NAME}: {same_file}")
    if same_text and not same_file:
        print(
            "the text is the same; only the compression differs (another zlib build): not an error"
        )
    return 0 if same_text else 1


def cmd_manifest(args: argparse.Namespace) -> int:
    old = load_manifest(args.out)
    new = pin_manifest(
        args.out,
        name=old.name,
        version=old.version,
        guide_version=old.guide_version,
        description=old.description,
    )
    print(f"{MANIFEST_NAME}: {len(new.files)} files pinned")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--out", type=Path, default=Path("datasets/patent-chem-v1"), help="dataset folder"
    )
    ap.add_argument(
        "--bulk-dir", type=Path, default=Path("data/uspto_bulk"), help="where weekly files are"
    )
    sub = ap.add_subparsers(dest="command", required=True)

    s = sub.add_parser("select", help="apply the selection rule (needs the private lists)")
    s.add_argument("--weeks", nargs="+", required=True, help="weekly files in publication order")
    s.add_argument("--examiner-list", type=Path, default=DEFAULT_EXAMINER_LIST)
    s.add_argument("--excluded-out", type=Path, default=DEFAULT_EXCLUDED_OUT)
    s.add_argument("--max-bytes", type=int, default=corpus_tools.DEFAULT_MAX_BYTES)
    s.add_argument("--name", default="patent-chem-v1")
    s.add_argument("--version", default="0.1.0")
    s.add_argument("--guide-version", default="0.1-draft")
    s.set_defaults(run=cmd_select)

    b = sub.add_parser("build", help="regenerate the corpus from the weekly files + included ids")
    b.add_argument(
        "--check", action="store_true", help="write nothing; compare with the recorded checksums"
    )
    b.set_defaults(run=cmd_build)

    m = sub.add_parser("manifest", help="re-pin every frozen file in dataset.json")
    m.set_defaults(run=cmd_manifest)

    args = ap.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
