"""Art-search index: extraction, CPC scope, store, FTS search, citation trails, OpenAlex, vectors.

Synthetic documents only (marked TEST); nothing here touches the network.
"""

from __future__ import annotations

import json
import zipfile
from datetime import date
from pathlib import Path

import httpx
import numpy as np
import pytest

from patentflow.artsearch.cites import format_trail, trail
from patentflow.artsearch.extract import iter_file, parse_user_number, patent_key
from patentflow.artsearch.harvest import pick_weekly_files
from patentflow.artsearch.openalex import OpenAlex, clean_doi, find_doi, looks_like_doi
from patentflow.artsearch.scope import in_scope, raw_maybe_in_scope
from patentflow.artsearch.search import art_search, format_results, snippet
from patentflow.artsearch.store import ArtStore, cpc_like, fts_or, query_terms


def _cpc(sec, cls, sub, grp, sg):
    return (
        f"<classification-cpc><section>{sec}</section><class>{cls}</class><subclass>{sub}</subclass>"
        f"<main-group>{grp}</main-group><subgroup>{sg}</subgroup></classification-cpc>"
    )


GRANT = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE us-patent-grant SYSTEM "us-patent-grant-v47-2022-02-17.dtd" [ ]>
<us-patent-grant lang="EN" status="TEST">
<us-bibliographic-data-grant>
<publication-reference><document-id><country>US</country><doc-number>09999901</doc-number><kind>B2</kind><date>20220104</date></document-id></publication-reference>
<application-reference appl-type="utility"><document-id><country>US</country><doc-number>16999001</doc-number><date>20190301</date></document-id></application-reference>
<classifications-cpc><main-cpc>{cpc}</main-cpc></classifications-cpc>
<invention-title>TEST ONLY MXene membrane on a porous support</invention-title>
<us-references-cited>
<us-citation><patcit num="00001"><document-id><country>US</country><doc-number>2019/0344222</doc-number><kind>A1</kind><name>Han et al.</name><date>20191100</date></document-id></patcit><category>cited by examiner</category></us-citation>
<us-citation><patcit num="00002"><document-id><country>US</country><doc-number>10183879</doc-number><kind>B2</kind><name>Smith</name><date>20190100</date></document-id></patcit><category>cited by applicant</category></us-citation>
<us-citation><nplcit num="00003"><othercit>Wang et al., &#x201c;GO on NF90,&#x201d; Sep. Purif. Technol. 254 (2021) 117604, doi: 10.1016/j.seppur.2020.117604.</othercit></nplcit><category>cited by examiner</category></us-citation>
</us-references-cited>
<us-related-documents><related-publication><document-id><country>US</country><doc-number>20200099901</doc-number><kind>A1</kind><date>20200402</date></document-id></related-publication></us-related-documents>
<us-parties><us-applicants><us-applicant><addressbook><orgname>TEST Membrane Co.</orgname></addressbook></us-applicant></us-applicants></us-parties>
</us-bibliographic-data-grant>
<abstract><p id="p-0001" num="0000">TEST ONLY. A delaminated titanium carbide MXene film is deposited on a porous support.</p></abstract>
<description>
<p id="p-0002" num="0001">The MXene dispersion was vacuum filtered onto a porous polyethersulfone support under a pressure of 0.5 MPa.</p>
<p id="p-0003" num="0000">TABLE 1 flux 12 LMH rejection 98%</p>
<p id="p-0004" num="0002">The lawn is mowed weekly.</p>
</description>
<claims><claim id="CLM-00001" num="00001"><claim-text>1. A TEST membrane comprising an MXene layer on a porous support.</claim-text></claim></claims>
</us-patent-grant>
""".replace("{cpc}", _cpc("C", "02", "F", "1", "44"))

APP_IN = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE us-patent-application SYSTEM "x.dtd" [ ]>
<us-patent-application lang="EN" status="TEST">
<us-bibliographic-data-application>
<publication-reference><document-id><country>US</country><doc-number>20200099901</doc-number><kind>A1</kind><date>20200402</date></document-id></publication-reference>
<application-reference><document-id><country>US</country><doc-number>16999001</doc-number><date>20190301</date></document-id></application-reference>
<classifications-cpc><main-cpc>{a}</main-cpc><further-cpc>{b}</further-cpc></classifications-cpc>
<invention-title>TEST ONLY zeolite catalyst</invention-title>
</us-bibliographic-data-application>
<description><p id="p-0001" num="0001">A ZSM-5 zeolite catalyst converts methanol at 450 C.</p></description>
<claims><claim num="00001"><claim-text>1. A TEST zeolite catalyst.</claim-text></claim></claims>
</us-patent-application>
""".replace("{a}", _cpc("A", "61", "K", "8", "02")).replace("{b}", _cpc("B", "01", "J", "29", "40"))

APP_OUT = """<?xml version="1.0" encoding="UTF-8"?>
<us-patent-application lang="EN" status="TEST">
<us-bibliographic-data-application>
<publication-reference><document-id><country>US</country><doc-number>20200099902</doc-number><kind>A1</kind><date>20200402</date></document-id></publication-reference>
<classifications-cpc><main-cpc>{a}</main-cpc></classifications-cpc>
<invention-title>TEST ONLY filter cartridge (B01D 46, out of scope)</invention-title>
</us-bibliographic-data-application>
<description><p num="0001">A MXene coated air filter.</p></description>
</us-patent-application>
""".replace("{a}", _cpc("B", "01", "D", "46", "00"))


@pytest.fixture
def weekly_zip(tmp_path: Path) -> Path:
    z = tmp_path / "ipg220104.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("ipg220104.xml", GRANT + APP_IN + APP_OUT)
    return z


@pytest.fixture
def store(tmp_path: Path, weekly_zip: Path) -> ArtStore:
    s = ArtStore(tmp_path / "art.sqlite3")
    docs = [d for _, d in iter_file(weekly_zip) if d]
    s.add_week("ipg220104.zip", "PTGRXML", "2022-01-04", docs, 3, 1, "now")
    return s


def test_scope_rules():
    assert in_scope("C01B32/184") and in_scope("C25B 1/04") and in_scope("C02F1/44")
    assert in_scope("B01D69/12") and in_scope("B01J29/40") and in_scope("B01J37/02")
    assert not in_scope("B01D46/00") and not in_scope("B01J19/00") and not in_scope("C01F7/00")
    assert raw_maybe_in_scope(_cpc("B", "01", "D", "71", "02").encode())
    assert not raw_maybe_in_scope(_cpc("B", "01", "D", "46", "00").encode())


def test_number_normalization():
    assert patent_key("US", "2019/0344222") == "US20190344222"
    assert patent_key("US", "20190344222") == "US20190344222"
    assert patent_key("US", "010183879") == "US10183879"
    assert patent_key("US", "D0634567") == "USD634567"
    assert patent_key("EP", "1930293") == "EP1930293"
    assert parse_user_number("US 2019/0344222 A1") == "US20190344222"
    assert parse_user_number("US 10,183,879 B2") == "US10183879"
    assert parse_user_number("10183879") == "US10183879"
    assert parse_user_number("US11084012B2") == "US11084012"


def test_extract_keeps_in_scope_with_pinpoints(weekly_zip: Path):
    docs = [d for _, d in iter_file(weekly_zip)]
    assert len(docs) == 3
    grant, app, out = docs
    assert out is None  # B01D 46 only
    assert app.pub_no == "US20200099901A1" and app.doc_type == "app"  # kept via further-cpc B01J29
    assert grant.pub_no == "US9999901B2" and grant.key == "US9999901"
    assert grant.related_pub_keys == ["US20200099901"]
    nums = [(p.section, p.num) for p in grant.paras]
    assert ("description", "0001") in nums and ("description", "~0001") in nums
    assert ("claims", "1") in nums
    kinds = [(c.kind, c.key) for c in grant.citations]
    assert ("patent", "US20190344222") in kinds and ("patent", "US10183879") in kinds
    assert grant.citations[2].kind == "npl" and "NF90" in grant.citations[2].text


def test_fts_search_returns_paragraph_pinpoint(store: ArtStore):
    res = art_search(store, "MXene vacuum filtered onto a porous support at 0.5 MPa", k=5)
    assert res and res[0].pub_no == "US9999901B2"
    assert res[0].paras[0].pinpoint == "[0001]"
    assert "0.5 MPa" in res[0].paras[0].text
    assert "unnumbered, after [0001]" in _pin(store, "TABLE 1 flux")
    # filters: date and CPC
    assert not art_search(store, "MXene porous support", before="2022-01-01", k=5)
    assert art_search(store, "MXene porous support", cpc=["C02F"], k=5)
    assert not art_search(store, "MXene porous support", cpc=["B01J29"], k=5)
    assert art_search(store, "zeolite catalyst methanol", cpc=["B01J29"], k=5)[0].pub_no.startswith(
        "US20200099901"
    )
    text = format_results(res, "MXene")
    assert "US9999901B2" in text and "column:line" in text


def _pin(store: ArtStore, q: str) -> str:
    return art_search(store, q, k=1)[0].paras[0].pinpoint


def test_query_building():
    assert query_terms("A membrane comprising MXene at 0.5 MPa") == [
        "membrane",
        "mxene",
        "0.5",
        "mpa",
    ]
    assert fts_or(["0.5", "mpa"]) == '"0 5" OR "mpa"'
    assert cpc_like("B01D69") == "B01D69/%" and cpc_like("c02f") == "C02F%"
    s = snippet("x " * 400 + "the MXene layer here " + "y " * 400, "MXene layer", width=80)
    assert "MXene layer" in s


def test_resume_skips_done_weeks(store: ArtStore):
    assert store.done_weeks() == {"ipg220104.zip"}
    # Re-adding the same week replaces documents rather than duplicating them.
    docs = [d for d in [d for _, d in iter_file(Path(store.path).parent / "ipg220104.zip")] if d]
    store.add_week("ipg220104.zip", "PTGRXML", "2022-01-04", docs, 3, 1, "now")
    assert store.stats()["documents"] == 2


def test_pick_weekly_files_uses_latest_revision():
    entries = [
        {"fileName": "ipa230202.zip", "fileSize": 1},
        {"fileName": "ipa230202_r1.zip", "fileSize": 2},
        {"fileName": "ipa230202_r2.zip", "fileSize": 3},
        {"fileName": "ipa230209.zip", "fileSize": 4},
        {"fileName": "us-patent-application-v46-2022-02-17.dtd"},
        {"fileName": "ipa191226.zip"},
    ]
    got = pick_weekly_files("APPXML", entries, date(2020, 1, 1), date(2025, 12, 31))
    assert [w.file_name for w in got] == ["ipa230202_r2.zip", "ipa230209.zip"]
    assert got[0].week == "2023-02-02"


def test_citation_trail_backward_forward(store: ArtStore):
    # The publication itself has no reference list, but its grant (same application) does.
    t = trail(store, "US 2020/0099901")
    assert {p[0] for p in t.family} == {"US9999901B2", "US20200099901A1"}
    assert len(t.backward_patents) == 2 and len(t.backward_npl) == 1
    assert t.backward_npl[0]["doi"] == "10.1016/j.seppur.2020.117604"
    # Forward: who in the corpus cites Han US 2019/0344222
    f = trail(store, "US 2019/0344222")
    assert not f.family and [x["pub_no"] for x in f.forward] == ["US9999901B2"]
    out = format_trail(f, forward=True)
    assert "US9999901B2" in out and "cited by examiner" in out


def test_doi_helpers():
    assert looks_like_doi("10.1016/j.x.2020.1") and looks_like_doi("https://doi.org/10.1/x")
    assert not looks_like_doi("US 2019/0344222")
    assert clean_doi("https://doi.org/10.1/ABC") == "10.1/ABC"
    assert find_doi("see doi: 10.1016/j.seppur.2020.117604.") == "10.1016/j.seppur.2020.117604"


def test_openalex_client_sends_no_personal_info():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/works/doi:10.1/x":
            return httpx.Response(
                200,
                json={
                    "id": "https://openalex.org/W1",
                    "doi": "https://doi.org/10.1/x",
                    "title": "T",
                    "publication_year": 2020,
                    "cited_by_count": 2,
                    "referenced_works": ["https://openalex.org/W2"],
                },
            )
        if req.url.params.get("filter", "").startswith("cites:"):
            return httpx.Response(
                200,
                json={
                    "meta": {"count": 1},
                    "results": [
                        {
                            "id": "https://openalex.org/W3",
                            "title": "Citing",
                            "publication_year": 2022,
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {"id": "https://openalex.org/W2", "title": "Ref", "publication_year": 2010}
                ]
            },
        )

    oa = OpenAlex(transport=httpx.MockTransport(handler), min_gap_s=0)
    w, raw = oa.work("10.1/x")
    assert w.openalex_id == "W1"
    assert [r.title for r in oa.references(raw)] == ["Ref"]
    n, works = oa.cited_by("W1")
    assert n == 1 and works[0].title == "Citing"
    for r in seen:
        assert "mailto" not in str(r.url) and "@" not in r.headers.get("user-agent", "")
        assert "@" not in str(r.url)


def test_vector_index_roundtrip(tmp_path: Path):
    faiss = pytest.importorskip("faiss")
    assert faiss
    from patentflow.artsearch.vectors import VectorIndex, build_index

    rng = np.random.default_rng(0)
    v = rng.standard_normal((3000, 384)).astype(np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    vec = tmp_path / "vec"
    vec.mkdir()
    np.save(vec / "shard_00001.f16.npy", v[:2000].astype(np.float16))
    np.save(vec / "shard_00001.ids.npy", np.arange(1, 2001, dtype=np.int64))
    np.save(vec / "shard_00002.f16.npy", v[2000:].astype(np.float16))
    np.save(vec / "shard_00002.ids.npy", np.arange(5001, 6001, dtype=np.int64))
    meta = build_index(vec, nlist=16, m=16, train_n=3000)
    assert meta["total"] == 3000 and json.loads((vec / "ivfpq.json").read_text())["sizes"] == [
        2000,
        1000,
    ]
    idx = VectorIndex(vec, nprobe=16)
    got = idx.search(v[2500], k=5)
    assert got[0][0] == 5501 and got[0][1] > 0.99
    assert idx.search(v[10], k=3)[0][0] == 11
