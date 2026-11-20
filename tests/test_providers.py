import json
import zipfile
from datetime import date

import httpx
import pytest
import respx
from conftest import CORPUS, TEST_DATA

from patentflow.providers import get_provider
from patentflow.providers.http import JsonHttpClient, ProviderAuthError, ProviderError
from patentflow.providers.offline import OfflineFixtureProvider
from patentflow.providers.pgpub_download import OdpKeyError, PgpubDownloader
from patentflow.providers.uspto_bulk import (
    UsptoBulkXmlProvider,
    iter_bulk_file,
    parse_any,
    split_concatenated,
)
from patentflow.providers.uspto_odp import UsptoOdpProvider, build_odp_query, parse_odp_record
from patentflow.schemas import SearchQuery

ODP = "https://api.uspto.gov/api/v1"


def test_offline_provider_always_warns():
    p = OfflineFixtureProvider(CORPUS)
    res = p.search(SearchQuery(any_terms=["hard carbon"]))
    assert res.is_offline_fixture
    assert any("OFFLINE FIXTURE" in w for w in res.warnings)
    assert res.documents and all(d.is_fixture for d in res.documents)


def test_retired_patentsview_is_not_a_silent_default(settings):
    with pytest.raises(ProviderError):
        get_provider(settings, "patentsview").search(SearchQuery(any_terms=["x"]))
    with pytest.raises(ProviderError):
        get_provider(settings, "nope")


def test_redbook_parser_fields_and_entities():
    docs = list(iter_bulk_file(TEST_DATA / "TEST_redbook_two_apps.xml"))
    assert [d.publication_number for d in docs] == ["US20990000001A1", "US20990000002A1"]
    d = docs[0]
    assert d.publication_date == date(2099, 1, 1)
    assert d.priority_date == date(2097, 3, 1)
    assert d.assignees == ["TEST Synthetic Battery Co."]
    assert d.inventors == ["Ada Example"]
    assert d.cpc == ["H01M4/587"]
    ids = [p.passage_id for p in d.passages]
    assert ids == [
        "US20990000001A1:abs1",
        "US20990000001A1:[0001]",
        "US20990000001A1:[0002]",
        "US20990000001A1:claim1",
    ]
    assert "1300°C" in d.passages[0].text  # &deg; resolved without loading the DTD
    assert docs[1].assignees == ["TEST Garden Tools LLC"]


def test_st96_parser():
    (d,) = list(iter_bulk_file(TEST_DATA / "TEST_st96_one_app.xml"))
    assert d.publication_number == "US20990000003A1"
    assert d.publication_date == date(2099, 1, 8)
    assert d.filing_date == date(2098, 8, 1)
    assert d.inventors == ["Bo Sample"]
    assert d.assignees == ["TEST ST96 Labs"]
    assert {p.section for p in d.passages} == {"abstract", "description", "claims"}
    assert d.passage("US20990000003A1:claim1").text == "A TEST anode comprising Na2Ti3O7."


def test_parser_refuses_entity_expansion_and_bad_xml():
    evil = (
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;&a;">]><us-patent-application>&b;</us-patent-application>'
    )
    chunks = list(split_concatenated(evil))
    assert "ENTITY" not in chunks[0]
    assert parse_any(chunks[0]) is None  # no bibliographic data, no crash, no expansion
    assert parse_any("<not xml") is None


def test_nested_zip_streaming_and_ingest(tmp_path):
    inner = tmp_path / "inner.zip"
    with zipfile.ZipFile(inner, "w") as z:
        z.write(TEST_DATA / "TEST_redbook_two_apps.xml", "US20990000001A1.XML")
    outer = tmp_path / "ipa990101.zip"
    with zipfile.ZipFile(outer, "w") as z:
        z.write(inner, "US20990000001A1/US20990000001A1.ZIP")
        z.write(TEST_DATA / "TEST_st96_one_app.xml", "st96.xml")
    assert len(list(iter_bulk_file(outer))) == 3
    prov = UsptoBulkXmlProvider(tmp_path / "idx.sqlite3")
    assert prov.ingest([outer], keep="sodium") == 2  # the lawn mower is filtered out
    res = prov.search(SearchQuery(any_terms=["hard carbon"]))
    assert [d.publication_number for d in res.documents] == ["US20990000001A1"]
    assert not res.is_offline_fixture


def test_empty_bulk_index_warns(tmp_path):
    res = UsptoBulkXmlProvider(tmp_path / "e.sqlite3").search(SearchQuery(any_terms=["x"]))
    assert res.documents == [] and "ingest-bulk" in res.warnings[0]


def test_downloader_needs_key(tmp_path):
    with pytest.raises(OdpKeyError, match="USPTO_ODP_API_KEY"):
        PgpubDownloader(base_url=ODP, api_key="", cache_dir=tmp_path)


def test_downloader_file_paths():
    assert (
        PgpubDownloader.file_path_for("APPXML", "ipa241226.zip")
        == "datasets/products/files/APPXML/2024/ipa241226.zip"
    )


@respx.mock
def test_downloader_lists_and_downloads_without_leaking_key(tmp_path):
    listing = {
        "bulkDataProductBag": [
            {
                "productIdentifier": "APPXML",
                "productFileBag": {
                    "fileDataBag": [
                        {
                            "fileName": "ipa990101.zip",
                            "fileSize": 4,
                            "fileDownloadURI": f"{ODP}/datasets/products/files/APPXML/2099/"
                            "ipa990101.zip",
                            "fileDataFromDate": "2099-01-01",
                        }
                    ]
                },
            }
        ]
    }
    route = respx.get(f"{ODP}/datasets/products/appxml").mock(
        return_value=httpx.Response(200, json=listing)
    )
    respx.get(f"{ODP}/datasets/products/files/APPXML/2099/ipa990101.zip").mock(
        return_value=httpx.Response(302, headers={"location": "https://cdn.example.org/f.zip"})
    )
    cdn = respx.get("https://cdn.example.org/f.zip").mock(
        return_value=httpx.Response(200, content=b"PK\x03\x04")
    )
    d = PgpubDownloader(base_url=ODP, api_key="k-123", cache_dir=tmp_path)
    paths = d.fetch_range(date(2099, 1, 1), date(2099, 1, 7))
    assert route.calls[0].request.headers["X-API-KEY"] == "k-123"
    assert "x-api-key" not in {k.lower() for k in cdn.calls[0].request.headers}
    assert paths[0].read_bytes() == b"PK\x03\x04"
    assert not list(tmp_path.glob("*.part"))


@respx.mock
def test_downloader_401_gives_key_help(tmp_path):
    respx.get(f"{ODP}/datasets/products/appxml").mock(return_value=httpx.Response(401))
    d = PgpubDownloader(base_url=ODP, api_key="bad", cache_dir=tmp_path)
    with pytest.raises(OdpKeyError, match="401"):
        d.list_files(date(2099, 1, 1), date(2099, 1, 7))


def test_downloader_refuses_unsafe_names_and_foreign_hosts(tmp_path):
    d = PgpubDownloader(base_url=ODP, api_key="k", cache_dir=tmp_path)
    with pytest.raises(ValueError):
        d.download("../etc/passwd")
    with pytest.raises(ValueError, match="non-USPTO"):
        d.download("ipa990101.zip", uri="https://evil.example.com/ipa990101.zip")


def test_odp_query_and_record_parsing():
    q = build_odp_query(SearchQuery(any_terms=["hard carbon", "anode"]))
    assert "hard carbon" in q and "OR" in q
    rec = {
        "applicationNumberText": "99000001",
        "applicationMetaData": {
            "inventionTitle": "TEST anode",
            "earliestPublicationNumber": "US20990000001A1",
            "earliestPublicationDate": "2099-01-01",
            "filingDate": "2098-06-15",
            "firstApplicantName": "TEST Co",
        },
    }
    d = parse_odp_record(rec)
    assert d.publication_number == "US20990000001A1" and d.passages == []


@respx.mock
def test_odp_provider_auth_error_and_metadata_warning(tmp_path):
    respx.get(f"{ODP}/patent/applications/search").mock(
        side_effect=[
            httpx.Response(403),
            httpx.Response(
                200,
                json={
                    "count": 1,
                    "patentFileWrapperDataBag": [
                        {
                            "applicationNumberText": "1",
                            "applicationMetaData": {
                                "inventionTitle": "TEST",
                                "earliestPublicationNumber": "US20990000009A1",
                            },
                        }
                    ],
                },
            ),
        ]
    )
    p = UsptoOdpProvider(base_url=ODP, api_key="k", sleep=lambda s: None)
    with pytest.raises(ProviderAuthError):
        p.search(SearchQuery(any_terms=["anode"]))
    res = p.search(SearchQuery(any_terms=["anode"]))
    assert res.documents[0].publication_number == "US20990000009A1"
    assert "metadata only" in res.warnings[0]


@respx.mock
def test_http_client_retries_429_then_succeeds(tmp_path):
    respx.get("https://x.uspto.gov/a").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(503),
            httpx.Response(200, json={"ok": 1}),
        ]
    )
    c = JsonHttpClient(
        base_url="https://x.uspto.gov",
        headers={},
        timeout_s=5,
        max_retries=3,
        requests_per_minute=6000,
        sleep=lambda s: None,
        cache_dir=tmp_path,
    )
    assert c.request_json("GET", "a") == {"ok": 1}
    assert c.request_json("GET", "a") == {"ok": 1}  # second call served from cache
    assert respx.calls.call_count == 3


def test_odp_requires_key(settings):
    with pytest.raises(ProviderError, match="API key"):
        get_provider(settings, "uspto_odp")


def test_fixture_json_has_no_invented_fields():
    raw = json.loads(CORPUS.read_text())
    for d in raw["documents"]:
        for ex in d.get("passages", []):
            assert len(ex["text"]) <= 125
