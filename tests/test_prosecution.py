"""Prosecution history: file-wrapper download, XML parsing and the end-to-end run.

No network and no real model: USPTO is an httpx.MockTransport and the model is MockLLM.
The XML below copies the element structure of live ST.96 file-wrapper documents.
"""

import io
import json
import tarfile

import httpx
import pytest

from patentflow.llm.mock import MockLLM
from patentflow.llm.prompts import ExtractOutput, ProsecutionOutput
from patentflow.prosecution.fetch import FileWrapperClient, xml_from_archive
from patentflow.prosecution.parse import parse_wrapper_xml
from patentflow.prosecution.run import run_prosecution
from patentflow.providers.http import ProviderError
from patentflow.reports.render import to_html, to_markdown
from patentflow.schemas import RunStatus, SupportStatus

NS = (
    'xmlns:uspat="urn:us:gov:doc:uspto:patent" xmlns:uscom="urn:us:gov:doc:uspto:common" '
    'xmlns:com="http://www.wipo.int/standards/XMLSchema/ST96/Common" '
    'xmlns:pat="http://www.wipo.int/standards/XMLSchema/ST96/Patent"'
)
OFFICE_ACTION = f"""<?xml version="1.0"?><uspat:OutgoingDocument {NS}>
<uspat:DocumentMetadata><uscom:DocumentCode>CTNF</uscom:DocumentCode></uspat:DocumentMetadata>
<uscom:FormParagraph><uscom:FormParagraphNumber>07-21-aia</uscom:FormParagraphNumber>
<uscom:P><uscom:OL><uscom:LI>Claim<uscom:DataField><uscom:GeneralText>s 1-3 are</uscom:GeneralText>
</uscom:DataField> rejected under 35 U.S.C. 103 as being unpatentable over Smith (US 9,111,222)
 in view of Jones (US 2020/0012345).</uscom:LI></uscom:OL></uscom:P></uscom:FormParagraph>
<uscom:P>Smith discloses depositing a ZrO<com:Sub>2</com:Sub> layer at 250 °C by atomic layer
 deposition.</uscom:P>
<uscom:P>Claims 4-6 are allowable over the prior art of record.</uscom:P>
<uscom:BoundaryDataBag><uscom:BoundaryData>ignore me please, I am layout data</uscom:BoundaryData>
</uscom:BoundaryDataBag></uspat:OutgoingDocument>""".encode()
REMARKS = f"""<?xml version="1.0"?><uspat:IncomingDocument {NS}>
<uscom:Heading>REMARKS</uscom:Heading>
<uscom:P>The Of<uscom:OCRConfidenceData>fi</uscom:OCRConfidenceData>ce Action rejected claims 1-3
 as obvious over Smith in view of</uscom:P>
<uscom:P>Jones. Applicant has amended claim 1 to recite a deposition temperature below 150 °C.</uscom:P>
</uspat:IncomingDocument>""".encode()
CLAIMS = f"""<?xml version="1.0"?><uspat:ClaimsDocument {NS}><uspat:Claims>
<uspat:Claim><pat:ClaimNumber>1</pat:ClaimNumber><uspat:ClaimText>1. (Currently Amended) A method
 comprising depositing a ZrO<com:Sub>2</com:Sub> layer <com:Del>at 250 °C</com:Del><com:Ins>at a
 temperature below 150 °C</com:Ins>.</uspat:ClaimText>
<uspat:ClaimStatusCategory>Currently amended</uspat:ClaimStatusCategory></uspat:Claim>
<uspat:Claim><pat:ClaimNumber>2</pat:ClaimNumber><uspat:ClaimText>2. (Original) The method of
 <uspat:ClaimReference>claim 1</uspat:ClaimReference>, wherein the layer is 5 nm thick.</uspat:ClaimText>
<uspat:ClaimStatusCategory>Original</uspat:ClaimStatusCategory></uspat:Claim>
<uspat:Claim><pat:ClaimNumber>3</pat:ClaimNumber><uspat:ClaimText>3. (Canceled)</uspat:ClaimText>
<uspat:ClaimStatusCategory>Canceled</uspat:ClaimStatusCategory></uspat:Claim>
</uspat:Claims></uspat:ClaimsDocument>""".encode()


def tar_of(xml: bytes, name: str = "17000001/ABC/doc.xml") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(name)
        info.size = len(xml)
        tar.addfile(info, io.BytesIO(xml))
    return buf.getvalue()


def test_archive_reader_accepts_tar_and_plain_xml_and_rejects_junk():
    assert xml_from_archive(tar_of(OFFICE_ACTION)) == OFFICE_ACTION
    assert xml_from_archive(CLAIMS) == CLAIMS
    with pytest.raises(ProviderError):
        xml_from_archive(b'"Please use redirect URL to download: https://example.org/x"')


def test_office_action_passages_keep_examiner_wording_and_skip_layout_data():
    texts = [
        p.text for p in parse_wrapper_xml(OFFICE_ACTION, "APP1-CTNF-2025-01-02", "office_action")
    ]
    assert texts[0] == (
        "Claims 1-3 are rejected under 35 U.S.C. 103 as being unpatentable over Smith "
        "(US 9,111,222) in view of Jones (US 2020/0012345)."
    )
    assert "ZrO2 layer at 250 °C" in texts[1]  # subscript joins its base
    assert not any("layout data" in t or "07-21" in t for t in texts)


def test_scanned_remarks_are_joined_so_a_sentence_is_one_passage():
    (p,) = parse_wrapper_xml(REMARKS, "APP1-REM-2025-03-04", "remarks")
    assert p.section == "applicant_remarks"
    assert "The Office Action rejected claims 1-3 as obvious over Smith in view of Jones." in p.text


def test_claims_keep_independent_and_changed_claims_and_show_the_amendment():
    ps = {
        p.passage_id.split(":")[-1]: p.text for p in parse_wrapper_xml(CLAIMS, "APP1-CLM", "claims")
    }
    assert set(ps) == {"claim1", "claim3"}  # unchanged dependent claim 2 is dropped
    body, _, note = ps["claim1"].partition(" [Claim 1 as amended by this paper. ")
    assert "at a temperature below 150 °C" in body and "at 250 °C" not in body
    assert note == "Added: at a temperature below 150 °C. Deleted: at 250 °C]"
    assert '"' not in note  # nothing a model would have to escape inside a JSON string


# Live shape: letter-level insert marks wrapped in OCR elements, and nested claim elements.
FRAGMENTED = f"""<?xml version="1.0"?><uspat:ClaimsDocument {NS}><uspat:Claims>
<uspat:Claim><pat:ClaimNumber>1</pat:ClaimNumber><uspat:ClaimText>1. (Currently Amended) A showerhead comprising:<uspat:ClaimText>a plurality of plenums, <com:Ins>each of the </com:Ins><uscom:OCRConfidenceData><com:Ins>p</com:Ins></uscom:OCRConfidenceData><com:Ins>lurality of </com:Ins><uscom:OCRConfidenceData><com:Ins>p</com:Ins></uscom:OCRConfidenceData><com:Ins>lenums having uniform dimensions throughout, </com:Ins>the plenums being disjoint; and</uspat:ClaimText><uspat:ClaimText>a plurality of through holes.</uspat:ClaimText></uspat:ClaimText>
<uspat:ClaimStatusCategory>Currently amended</uspat:ClaimStatusCategory></uspat:Claim>
<uspat:Claim><pat:ClaimNumber>15</pat:ClaimNumber><uspat:ClaimText>15. (New) The showerhead of
 <uspat:ClaimReference>claim 1</uspat:ClaimReference>, made of aluminium.</uspat:ClaimText>
<uspat:ClaimStatusCategory>New</uspat:ClaimStatusCategory></uspat:Claim>
</uspat:Claims></uspat:ClaimsDocument>""".encode()


def test_letter_level_insert_marks_are_joined_into_the_wording_that_was_added():
    ps = {
        p.passage_id.split(":")[-1]: p.text
        for p in parse_wrapper_xml(FRAGMENTED, "APP1-CLM", "claims")
    }
    assert ps["claim1"] == (
        "1. (Currently Amended) A showerhead comprising: a plurality of plenums, each of the "
        "plurality of plenums having uniform dimensions throughout, the plenums being disjoint; "
        "and a plurality of through holes. [Claim 1 as amended by this paper. Added: "
        "each of the plurality of plenums having uniform dimensions throughout]"
    )  # nested claim elements appear once, in order
    assert ps["claim15"].endswith("[Claim 15 is a new claim added by this paper]")


class FakeUspto:
    """api.uspto.gov answers the document list and redirects each download to a signed link."""

    def __init__(self, fail_first: int = 0):
        self.seen: list[tuple[str, str, bool]] = []
        self.fail_first = fail_first
        self.blobs = {"OA1": tar_of(OFFICE_ACTION), "REM1": tar_of(REMARKS), "CLM1": tar_of(CLAIMS)}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        self.seen.append((host, path, "x-api-key" in request.headers))
        if self.fail_first:
            self.fail_first -= 1
            return httpx.Response(429, json={"message": "Rate limit exceeded."})
        if host == "signed.example.net":
            return httpx.Response(200, content=self.blobs[path.rsplit("/", 1)[-1]])
        if path.endswith("/documents"):

            def entry(doc_id, code, day, direction, xml=True):
                opts = [{"mimeTypeIdentifier": "PDF", "downloadUrl": "https://api.uspto.gov/pdf"}]
                if xml:
                    opts.append(
                        {
                            "mimeTypeIdentifier": "XML",
                            "downloadUrl": f"https://api.uspto.gov/api/v1/download/{doc_id}",
                        }
                    )
                return {
                    "documentIdentifier": doc_id,
                    "documentCode": code,
                    "documentCodeDescriptionText": code,
                    "officialDate": f"{day}T08:00:00.000-0400",
                    "directionCategory": direction,
                    "downloadOptionBag": opts,
                }

            return httpx.Response(
                200,
                json={
                    "documentBag": [
                        entry("NOA1", "NOA", "2025-05-01", "OUTGOING", xml=False),
                        entry("CLM1", "CLM", "2025-03-04", "INCOMING"),
                        entry("REM1", "REM", "2025-03-04", "INCOMING"),
                        entry("OA1", "CTNF", "2025-01-02", "OUTGOING"),
                        entry("FEE1", "WFEE", "2025-01-01", "INTERNAL"),
                    ]
                },
            )
        if path.endswith("/meta-data"):
            meta = {"inventionTitle": "ZIRCONIA FILM", "firstApplicantName": "Acme Corp"}
            return httpx.Response(
                200, json={"patentFileWrapperDataBag": [{"applicationMetaData": meta}]}
            )
        if "/download/" in path:
            target = f"https://signed.example.net/get/{path.rsplit('/', 1)[-1]}"
            return httpx.Response(302, headers={"location": target}, text="use redirect URL")
        return httpx.Response(404)


def client_for(tmp_path, uspto, **kw):
    return FileWrapperClient(
        base_url="https://api.uspto.gov/api/v1",
        api_key="test-key",
        cache_dir=tmp_path / "fw",
        requests_per_minute=100000,
        transport=httpx.MockTransport(uspto),
        sleep=lambda s: None,
        **kw,
    )


def test_download_follows_the_redirect_without_leaking_the_key_and_caches(tmp_path):
    uspto = FakeUspto()
    c = client_for(tmp_path, uspto)
    docs = c.prosecution_documents("17/000,001")
    assert [d.code for d in docs] == ["CTNF", "CLM", "REM", "NOA"]  # oldest first, fees ignored
    assert docs[0].xml == OFFICE_ACTION and docs[-1].xml is None
    for host, _, had_key in uspto.seen:
        assert had_key == (host == "api.uspto.gov")  # the signed host never sees the key
    n = len(uspto.seen)
    assert client_for(tmp_path, uspto).prosecution_documents("17000001")[0].xml == OFFICE_ACTION
    assert len(uspto.seen) == n  # second read came from the disk cache


def test_rate_limit_is_retried_and_other_hosts_are_refused(tmp_path):
    uspto = FakeUspto(fail_first=2)
    c = client_for(tmp_path, uspto)
    assert len(c.list_documents("17000001")) == 5
    with pytest.raises(ProviderError, match="non-USPTO"):
        c._get("https://evil.example.org/api/v1/patent/applications/1/documents")
    with pytest.raises(ValueError):
        c.clean_number("../../etc/passwd")


def test_prosecution_run_end_to_end_offline(service, tmp_path):
    run = run_prosecution(
        service.settings,
        service.store,
        MockLLM(),
        "17000001",
        client=client_for(tmp_path, FakeUspto()),
    )
    assert run.status == RunStatus.awaiting_review, run.error
    assert run.kind == "prosecution" and run.application_number == "17000001"
    assert [d.publication_number for d in run.documents] == [
        "APP17000001-CTNF-2025-01-02",
        "APP17000001-CLM-2025-03-04",
        "APP17000001-REM-2025-03-04",
        "APP17000001-NOA-2025-05-01",
    ]
    assert any("PDF only" in w for w in run.warnings)
    cats = {f.category.value for f in run.facts}
    assert {"rejection", "allowance", "amendment"} <= cats
    assert all(v.status == SupportStatus.supported for v in run.verifications.values())
    themes = {t.theme for t in run.synthesis.themes}
    assert "Rejections and their grounds" in themes
    stored = service.store.get(run.run_id)
    assert stored.kind == "prosecution" and len(stored.facts) == len(run.facts)
    md = to_markdown(run)
    assert md.startswith("# Prosecution history: US application 17000001")
    assert "Claims 4-6 are allowable over the prior art of record." in md
    assert "| APP17000001-NOA-2025-05-01 |" in md and "PDF only, not read" in md
    assert "Technical comparison" not in md and "File-wrapper documents read" in to_html(run)
    assert service.execute(run.run_id).status == RunStatus.awaiting_review  # resumable by id


def test_each_run_kind_offers_the_model_only_its_own_categories():
    tech = json.dumps(ExtractOutput.model_json_schema())
    pros = json.dumps(ProsecutionOutput.model_json_schema())
    assert "rejection" not in tech and "composition" in tech
    assert "rejection" in pros and "composition" not in pros
