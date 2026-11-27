"""The counted-by-script checks of benchmarks/prosecution/unseen-2/score.py on a made-up claim set,
so a figure in unseen-2/RESULTS.md is not produced by a scorer that was never seen to work."""

import importlib.util
import io
import json
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "u2score", ROOT / "benchmarks/prosecution/unseen-2/score.py"
)
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)

NS = 'xmlns:uspat="urn:us:gov:doc:uspto:patent" xmlns:pat="http://www.wipo.int/standards/XMLSchema/ST96/Patent"'
XML = f"""<uspat:ClaimsDocument {NS}><uspat:Claims>
<uspat:Claim><pat:ClaimNumber>1</pat:ClaimNumber><uspat:ClaimStatusCategory>(Currently Amended)</uspat:ClaimStatusCategory>
<uspat:ClaimText>A device comprising a <uspat:Ins>red </uspat:Ins><uspat:Del>blue </uspat:Del>lamp.</uspat:ClaimText></uspat:Claim>
<uspat:Claim><pat:ClaimNumber>2</pat:ClaimNumber><uspat:ClaimStatusCategory>(Original)</uspat:ClaimStatusCategory>
<uspat:ClaimText>The device of <uspat:ClaimReference>claim 1</uspat:ClaimReference>, wherein it glows.</uspat:ClaimText></uspat:Claim>
<uspat:Claim><pat:ClaimNumber>4</pat:ClaimNumber><uspat:ClaimStatusCategory>(Amended)</uspat:ClaimStatusCategory>
<uspat:ClaimText>A method of making a lamp by hand.</uspat:ClaimText></uspat:Claim>
</uspat:Claims></uspat:ClaimsDocument>"""


def _write(tmp_path: Path) -> dict:
    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode="w") as tar:
        info = tarfile.TarInfo("c.xml")
        info.size = len(XML.encode())
        tar.addfile(info, io.BytesIO(XML.encode()))
    d = tmp_path / "var/cache/file_wrapper/99999999"
    d.mkdir(parents=True)
    (d / "DOC1.CLM.tar").write_bytes(blob.getvalue())
    return {"application": "99999999", "area": "X", "amendment_document": "DOC1"}


def test_status_words_and_numbers():
    assert score.status_ok("(Currently Amended)")
    assert score.status_ok("Withdrawn - Currently Amended")
    assert not score.status_ok("Amendedd")
    assert not score.status_ok("")
    assert score.numbers("5-7") == [5, 6, 7]
    assert score.numbers("12.") == [12]
    assert score.numbers("claim x") == []


def test_score_one_counts_each_kind(tmp_path, monkeypatch):
    monkeypatch.setattr(score, "ROOT", tmp_path)
    r = score.score_one(_write(tmp_path))
    assert r["parsed"] and r["claims_in_xml"] == 3
    assert r["with_markup"] == 1 and r["noted"] == 1
    # "(Amended)" alone is not a 37 CFR 1.121 status phrase, so it is not counted as found.
    assert r["status_found"] == 2
    kinds = {k for k, _ in r["problems"]}
    assert "claim numbers not continuous" in kinds  # 3 is missing
    assert "status amended but no markup" in kinds  # claim 4
    assert "markup but no amendment note" not in kinds
    assert r["claims"][1]["kept"] is False  # unchanged dependent claim is dropped by the parser
    assert "[+red +]" in r["claims"][0]["markup"] and "[-blue -]" in r["claims"][0]["markup"]
    json.dumps(r)
