"""The frozen corpus: selection tests, the repeatable file, and the dataset that was built.

No test here touches the network. The selection logic is exercised on a small synthetic
weekly file (tests/data/TEST_evalbench_week.xml) whose expected result was worked out by hand:

  record  main CPC   what happens                                 why
  A       C01B       kept                                         main CPC is one of the six
  B       B01D       excluded (a)                                 carries a copyright notice
  C       H01M       not selected                                 C01B is only a FURTHER CPC
  (F)     -          skipped                                      a sequence listing, not an application
  D       C02F       excluded (b)                                 application number on the examiner list
  E       none       not selected                                 no main CPC
  G       B01J       excluded by the privacy screen               text names a number on the private list
"""

import gzip
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from evalbench import corpus as corpus_tools
from evalbench import denylist
from evalbench.io import load_manifest, read_jsonl, sha256_file, verify_manifest
from evalbench.schema import CorpusDocument, CorpusPassage

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "datasets" / "patent-chem-v1"
FIXTURE_DIR = ROOT / "tests" / "data"
FIXTURE = "TEST_evalbench_week.xml"
SIX = {"B01D", "B01J", "C01B", "C01G", "C02F", "C25B"}


@pytest.fixture(scope="module")
def bc():
    """The build script, loaded from its file (it is a script, not part of a package)."""
    path = ROOT / "benchmarks" / "evalbench" / "build_corpus.py"
    spec = importlib.util.spec_from_file_location("build_corpus", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_corpus"] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


def doc(doc_id: str, text: str = "some text") -> CorpusDocument:
    return CorpusDocument(
        doc_id=doc_id, passages=(CorpusPassage(passage_id=f"{doc_id}:[0001]", text=text),)
    )


# ------------------------------------------------------------------ small pure helpers


def test_subclass_is_the_first_four_characters():
    assert corpus_tools.subclass_of("C01B32/05") == "C01B"
    assert corpus_tools.subclass_of(" b01d 61/02") == "B01D"
    assert corpus_tools.subclass_of("not a code") is None


def test_notice_test_finds_each_form_and_leaves_plain_chemistry_alone():
    hits = corpus_tools.notice_hits
    assert hits("© 1983 John Doe") == ["copyright sign or mask-work sign"]
    assert hits("subject to COPYRIGHT protection") == ["the word copyright"]
    assert hits("a mask-work owner") == ["mask work"]
    assert hits("*M* John Doe") == ["*M*"]
    assert hits("(c) 2019 Example Inc.") == ["(c) before a year"]
    # A lettered step followed by a small number is ordinary claim language, not a notice.
    assert hits("step (c) 20 g of the catalyst is added; (d) the mask is removed") == []


def test_corpus_file_is_sorted_and_has_no_timestamp():
    packed = corpus_tools.corpus_gzip([doc("US3"), doc("US1"), doc("US2")])
    # Bytes 4 to 7 of a gzip file hold the time it was made; zero means "not recorded".
    assert packed[4:8] == b"\x00\x00\x00\x00"
    ids = [json.loads(line)["doc_id"] for line in gzip.decompress(packed).splitlines()]
    assert ids == ["US1", "US2", "US3"]
    # The order the documents arrive in must not change the file.
    assert packed == corpus_tools.corpus_gzip([doc("US2"), doc("US3"), doc("US1")])


def test_a_repeated_doc_id_is_refused():
    with pytest.raises(ValueError, match="share a doc_id"):
        corpus_tools.corpus_lines([doc("US1"), doc("US1")])


def test_size_cut_keeps_everything_when_it_fits():
    docs = [doc("US1"), doc("US2")]
    assert corpus_tools.size_cut(docs, max_bytes=10_000) == docs


def test_size_cut_keeps_the_lowest_hashes_not_the_first_documents():
    # Text that does not compress, so each document costs a known amount of space.
    docs = [doc(f"US{i}", hashlib.sha256(str(i).encode()).hexdigest() * 8) for i in range(8)]
    limit = len(corpus_tools.corpus_gzip(docs)) // 2
    kept = corpus_tools.size_cut(docs, max_bytes=limit)
    by_hash = sorted(docs, key=lambda d: hashlib.sha256(d.doc_id.encode()).hexdigest())
    assert 0 < len(kept) < len(docs)
    assert kept == by_hash[: len(kept)]  # exactly a prefix of the hash order
    assert len(corpus_tools.corpus_gzip(kept)) <= limit  # it fits
    assert len(corpus_tools.corpus_gzip(by_hash[: len(kept) + 1])) > limit  # one more would not


# ------------------------------------------------------------------ selection on the fixture


def test_scan_picks_by_main_cpc_only(bc):
    stats = bc.WeekStats()
    found = list(bc.scan_week(FIXTURE_DIR / FIXTURE, stats))
    assert [c.doc.doc_id for c in found] == [
        "US20990000011A1",  # A
        "US20990000012A1",  # B
        "US20990000014A1",  # D
        "US20990000017A1",  # G
    ]
    assert (stats.records, stats.applications, stats.no_main_cpc) == (7, 6, 1)
    assert stats.main_not_first_listed == 0
    assert dict(stats.per_class) == {"C01B": 1, "B01D": 1, "C02F": 1, "B01J": 1}


def test_passage_ids_are_stable_and_unique(bc):
    a = next(bc.scan_week(FIXTURE_DIR / FIXTURE)).doc
    assert [p.passage_id.split(":", 1)[1] for p in a.passages] == [
        "abs1",
        "[0001]",
        "[0002]",
        "[~0002]",  # first unnumbered block after paragraph 0002
        "[~0002.2]",  # second one: the counter keeps the ids different
        "claim1",
        "claim2",
    ]
    assert a.meta["main_cpc"] == "C01B32/05"
    assert a.meta["main_subclass"] == "C01B"
    assert a.meta["cpc"] == ["C01B32/05", "H01M4/587"]
    assert a.meta["publication_date"] == "2099-01-07"
    # The application number is used for exclusion (b) only; it is not part of the corpus.
    assert "99000011" not in json.dumps(a.model_dump(mode="json"))


def test_each_exclusion_fires_for_its_own_reason(bc):
    terms = [denylist.PrivateTerm(1, denylist._term_pattern("99000099"))]
    reasons = {
        c.doc.doc_id[-4:-2]: bc.exclusion_reasons(c, {"99000014"}, terms)
        for c in bc.scan_week(FIXTURE_DIR / FIXTURE)
    }
    assert reasons == {
        "11": [],
        "12": ["a_notice"],
        "14": ["b_examiner"],
        "17": ["privacy_screen"],
    }


def run_select(bc, tmp_path, monkeypatch, floor=1):
    """Run the whole `select` command on the fixture with temporary private lists."""
    private = tmp_path / "private_terms.txt"
    private.write_text("99000099\n")
    examiner = tmp_path / "examiner.txt"
    examiner.write_text("# test list\n99/000,014\n")
    monkeypatch.setenv(denylist.PRIVATE_LIST_ENV, str(private))
    monkeypatch.setattr(bc, "FLOOR", floor)
    out = tmp_path / "dataset"
    args = ["--out", str(out), "--bulk-dir", str(FIXTURE_DIR), "select", "--weeks", FIXTURE]
    args += ["--examiner-list", str(examiner), "--excluded-out", str(tmp_path / "excluded.json")]
    return bc.main(args), out


def test_select_writes_a_dataset_that_verifies(bc, tmp_path, monkeypatch, capsys):
    code, out = run_select(bc, tmp_path, monkeypatch)
    assert code == 0
    assert verify_manifest(out) == []
    docs = read_jsonl(out / "corpus.jsonl.gz", CorpusDocument)
    assert [d.doc_id for d in docs] == ["US20990000011A1"]
    info = json.loads((out / "build_info.json").read_text())
    assert info["candidates"] == 4
    assert info["excluded_by_reason"] == {
        "a_copyright_or_mask_work_notice": 1,
        "b_labeller_is_or_was_examiner": 1,
        "privacy_screen": 1,
    }
    assert (info["documents"], info["passages"]) == (1, 7)
    # Which documents were excluded is private: it must not be in the dataset folder.
    public = "".join(p.read_text(errors="replace") for p in out.iterdir() if p.suffix != ".gz")
    for excluded_id in ("US20990000012A1", "US20990000014A1", "US20990000017A1"):
        assert excluded_id not in public
    assert excluded_id in (tmp_path / "excluded.json").read_text()


def test_select_stops_when_the_floor_is_not_met(bc, tmp_path, monkeypatch, capsys):
    code, out = run_select(bc, tmp_path, monkeypatch, floor=2)  # only 1 document survives
    assert code == 3
    assert "FLOOR NOT MET (1 < 2)" in capsys.readouterr().out
    assert not (out / "corpus.jsonl.gz").exists()  # nothing half-built is left behind


def test_rebuilding_twice_gives_the_same_checksum(bc, tmp_path, monkeypatch, capsys):
    code, out = run_select(bc, tmp_path, monkeypatch)
    first = sha256_file(out / "corpus.jsonl.gz")
    base = ["--out", str(out), "--bulk-dir", str(FIXTURE_DIR), "build"]
    # The public rebuild needs no private list: take the private files away to prove it.
    monkeypatch.setenv(denylist.PRIVATE_LIST_ENV, str(tmp_path / "does_not_exist.txt"))
    (out / "corpus.jsonl.gz").unlink()
    assert bc.main(base) == 0
    second = sha256_file(out / "corpus.jsonl.gz")
    assert bc.main(base) == 0
    third = sha256_file(out / "corpus.jsonl.gz")
    assert first == second == third
    assert bc.main(base + ["--check"]) == 0
    assert verify_manifest(out) == []


def test_rebuild_fails_when_a_listed_document_is_missing(bc, tmp_path, monkeypatch, capsys):
    code, out = run_select(bc, tmp_path, monkeypatch)
    with (out / "included_doc_ids.tsv").open("a") as fh:
        fh.write(f"US20990000099A1\t{FIXTURE}\n")
    with pytest.raises(SystemExit, match="1 listed documents were not found"):
        bc.main(["--out", str(out), "--bulk-dir", str(FIXTURE_DIR), "build"])


# ------------------------------------------------------------------ the dataset in the repository


@pytest.fixture(scope="module")
def corpus_docs() -> list[CorpusDocument]:
    # read_jsonl raises on the first line that is not a valid CorpusDocument.
    return read_jsonl(DATASET / "corpus.jsonl.gz", CorpusDocument)


def test_manifest_verifies():
    assert verify_manifest(DATASET) == []
    manifest = load_manifest(DATASET)
    assert (manifest.name, manifest.version, manifest.guide_version) == (
        "patent-chem-v1",
        "0.1.0",
        "0.1-draft",
    )
    for name in ("corpus.jsonl.gz", "SELECTION.md", "REDISTRIBUTION.md", "included_doc_ids.tsv"):
        assert name in manifest.files


def test_every_line_is_a_document_and_ids_are_unique_and_sorted(corpus_docs):
    ids = [d.doc_id for d in corpus_docs]
    assert len(ids) == load_manifest(DATASET).files["corpus.jsonl.gz"].records
    assert len(ids) == len(set(ids))
    assert ids == sorted(ids)


def test_corpus_is_exactly_the_committed_id_list(corpus_docs):
    listed = [
        line.split("\t")[0]
        for line in (DATASET / "included_doc_ids.tsv").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert [d.doc_id for d in corpus_docs] == listed


def test_every_main_cpc_is_in_the_six_subclasses(corpus_docs):
    for d in corpus_docs:
        # Work the subclass out again from the full code rather than trusting the stored field.
        assert corpus_tools.subclass_of(d.meta["main_cpc"]) in SIX, d.doc_id
        assert d.meta["main_subclass"] == corpus_tools.subclass_of(d.meta["main_cpc"])
        assert d.meta["cpc"][0] == d.meta["main_cpc"]  # main CPC is the first one listed


def test_passage_ids_are_unique_across_the_corpus_and_no_document_is_empty(corpus_docs):
    seen = set()
    for d in corpus_docs:
        assert d.passages, d.doc_id
        for p in d.passages:
            assert p.passage_id.startswith(d.doc_id + ":")
            assert p.passage_id not in seen
            seen.add(p.passage_id)


def test_no_document_carries_a_notice(corpus_docs):
    for d in corpus_docs:
        text = " ".join([d.title, *(p.text for p in d.passages)])
        assert corpus_tools.notice_hits(text) == [], d.doc_id


def test_build_info_matches_the_file(corpus_docs):
    info = json.loads((DATASET / "build_info.json").read_text())
    assert info["documents"] == len(corpus_docs)
    assert info["passages"] == sum(len(d.passages) for d in corpus_docs)
    assert info["compressed_bytes"] == (DATASET / "corpus.jsonl.gz").stat().st_size
    assert info["compressed_bytes"] <= corpus_tools.DEFAULT_MAX_BYTES
    assert info["sha256"] == sha256_file(DATASET / "corpus.jsonl.gz")
    raw = gzip.decompress((DATASET / "corpus.jsonl.gz").read_bytes())
    assert info["uncompressed_sha256"] == hashlib.sha256(raw).hexdigest()
    assert sum(info["documents_per_class"].values()) == len(corpus_docs)
    assert sum(info["documents_per_week"].values()) == len(corpus_docs)
    assert info["documents"] >= info["floor"] or info["removed_by_size_cut"] > 0


def test_decompressed_corpus_has_no_private_term():
    # The deny-list scanner reads files as text, so it cannot see inside the .gz. Look inside
    # here. On a machine without the private list (CI) only the generic markers are checked.
    text = gzip.decompress((DATASET / "corpus.jsonl.gz").read_bytes()).decode("utf-8")
    assert denylist.check_text("corpus", text, denylist.load_private_terms()) == []


def test_denylist_scanner_looks_inside_gzip_files(tmp_path):
    # The corpus is committed compressed. Read as plain text, compressed bytes are noise, so a
    # private term inside would never match and the scan would report "findings: 0" wrongly.
    (tmp_path / "corpus.jsonl.gz").write_bytes(gzip.compress(b"see application 99/000,099\n"))
    terms = [denylist.PrivateTerm(1, denylist._term_pattern("99000099"))]
    found = denylist.scan_tree(tmp_path, ["corpus.jsonl.gz"], terms)
    assert [str(f) for f in found] == ["corpus.jsonl.gz:1: private term (private list line 1)"]
    # A file that only claims to be gzip is still scanned as plain text, not skipped.
    (tmp_path / "fake.gz").write_bytes(b"not gzip: 99000099\n")
    assert len(denylist.scan_tree(tmp_path, ["fake.gz"], terms)) == 1
