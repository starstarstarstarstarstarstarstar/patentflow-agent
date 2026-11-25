"""The dataset schema, the label-resolution rules and the file handling."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from evalbench.io import (
    DatasetError,
    append_jsonl,
    read_jsonl,
    sha256_file,
    verify_manifest,
)
from evalbench.labels import (
    LabelFileError,
    LabelStatus,
    expert_only,
    resolve,
    retest_pairs,
)
from evalbench.schema import (
    DatasetManifest,
    QuestionItem,
    RelevanceLabelRecord,
    SupportItem,
    SupportLabelRecord,
)

T0 = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)

SUPPORT_ITEM = {
    "item_id": "S0001",
    "doc_id": "US20240063389A1",
    "passage_id": "US20240063389A1:004",
    "family_id": "US20240063389A1",
    "statement": "Calcination temperature: 700° C. to 1,000° C.",
    "quote": "the calcination may be conducted at 700° C. to 1,000° C.",
    "passage_text": "In some embodiments, the calcination may be conducted at 700° C. to 1,000° C.",
    "origin": {
        "kind": "constructed",
        "source": "eval/verification_set.jsonl#E005",
        "produced_by": "ai-authored test case",
    },
}

QUESTION_ITEM = {
    "item_id": "Q001",
    "question": "What calcination temperatures are disclosed for hard carbon anode materials?",
    "corpus_id": "patent-chem-v1",
    "required_facts": [
        {
            "fact_id": "Q001-F01",
            "statement": "Hard carbon is calcined at 700 to 1,000 °C.",
            "evidence": [
                {
                    "doc_id": "US20240063389A1",
                    "passage_id": "US20240063389A1:004",
                    "quote": "the calcination may be conducted at 700° C. to 1,000° C.",
                }
            ],
            "key_terms": ["calcination"],
            "key_values": ["700 °C", "1,000 °C"],
        }
    ],
}


def support(record_id, label, *, item="S0001", kind="expert", label_pass="first", **extra):
    base = {
        "record_id": record_id,
        "labeler_id": "expert-1" if kind == "expert" else "ai-provisional",
        "labeler_kind": kind,
        "label_pass": label_pass,
        "guide_version": "1.0",
        "created_at": T0,
        "item_id": item,
        "label": label,
    }
    if kind == "expert" and label != "supported":
        base["reason"] = "wrong_number"
    return SupportLabelRecord.model_validate({**base, **extra})


def relevance(record_id, grade, *, question="Q001", doc="D1", label_pass="first"):
    return RelevanceLabelRecord(
        record_id=record_id,
        labeler_id="expert-1",
        labeler_kind="expert",
        label_pass=label_pass,
        guide_version="1.0",
        created_at=T0,
        question_id=question,
        doc_id=doc,
        grade=grade,
    )


# ---------------------------------------------------------------- items


def test_items_round_trip_through_json():
    item = SupportItem.model_validate(SUPPORT_ITEM)
    assert SupportItem.model_validate_json(item.model_dump_json()) == item
    q = QuestionItem.model_validate(QUESTION_ITEM)
    assert QuestionItem.model_validate_json(q.model_dump_json()) == q
    assert q.required_facts[0].evidence[0].passage_id == "US20240063389A1:004"


def test_items_hold_no_label_field():
    # Blindness by construction: there is nowhere in an item to put a verdict.
    for name in SupportItem.model_fields:
        assert "label" not in name and "gold" not in name and "verdict" not in name
    with pytest.raises(ValidationError):
        SupportItem.model_validate({**SUPPORT_ITEM, "gold": "supported"})


def test_a_misspelt_field_is_an_error_not_a_default():
    wrong = dict(SUPPORT_ITEM)
    wrong["passage_txt"] = wrong.pop("passage_text")
    with pytest.raises(ValidationError):
        SupportItem.model_validate(wrong)


def test_an_item_may_cite_an_address_where_nothing_exists():
    item = SupportItem.model_validate({**SUPPORT_ITEM, "passage_text": None})
    assert item.passage_text is None


def test_a_required_fact_needs_evidence_and_unique_ids():
    no_evidence = json.loads(json.dumps(QUESTION_ITEM))
    no_evidence["required_facts"][0]["evidence"] = []
    with pytest.raises(ValidationError):
        QuestionItem.model_validate(no_evidence)

    repeated = json.loads(json.dumps(QUESTION_ITEM))
    repeated["required_facts"].append(repeated["required_facts"][0])
    with pytest.raises(ValidationError, match="repeats a fact_id"):
        QuestionItem.model_validate(repeated)


# ---------------------------------------------------------------- label records


def test_an_expert_non_supported_label_needs_a_reason():
    with pytest.raises(ValidationError, match="needs an error reason"):
        support("r1", "partial", reason=None)
    assert support("r1", "partial", reason="background_art").reason.value == "background_art"


def test_a_supported_label_must_not_carry_a_reason():
    with pytest.raises(ValidationError, match="must not carry"):
        support("r1", "supported", reason="negation")


def test_reason_other_needs_a_note():
    with pytest.raises(ValidationError, match="needs a note"):
        support("r1", "unsupported", reason="other")
    assert support("r1", "unsupported", reason="other", note="statement is about a different claim")


def test_a_provisional_ai_label_needs_no_reason():
    assert support("r1", "unsupported", kind="ai").reason is None


def test_timestamps_must_carry_a_time_zone():
    with pytest.raises(ValidationError):
        support("r1", "supported", created_at=datetime(2026, 12, 1, 15, 0))


def test_relevance_grades_are_zero_one_two():
    assert relevance("r1", 2).grade == 2
    with pytest.raises(ValidationError):
        relevance("r2", 3)


# ---------------------------------------------------------------- resolving labels


def one(records, target=("support", "S0001")):
    return resolve(records)[target]


def test_a_first_pass_alone_is_expert_verified():
    r = one([support("r1", "supported")])
    assert (r.status, r.value) == (LabelStatus.expert_verified, "supported")


def test_an_expert_label_replaces_the_provisional_ai_one():
    r = one([support("ai1", "supported", kind="ai"), support("r1", "unsupported")])
    assert (r.status, r.value) == (LabelStatus.expert_verified, "unsupported")


def test_an_ai_label_alone_is_provisional_and_never_expert():
    resolved = resolve([support("ai1", "supported", kind="ai")])
    assert one([support("ai1", "supported", kind="ai")]).status is LabelStatus.provisional_ai
    assert expert_only(resolved) == {}


def test_an_agreeing_retest_keeps_the_label():
    r = one([support("r1", "partial"), support("r2", "partial", label_pass="retest")])
    assert (r.status, r.value) == (LabelStatus.expert_verified, "partial")


def test_a_disagreeing_retest_leaves_no_usable_label_until_adjudicated():
    records = [support("r1", "partial"), support("r2", "unsupported", label_pass="retest")]
    disputed = one(records)
    assert (disputed.status, disputed.value) == (LabelStatus.expert_disputed, None)
    assert expert_only(resolve(records)) == {}  # kept out of headline scores

    records.append(
        support("r3", "unsupported", label_pass="adjudication", note="quote is about HC")
    )
    settled = one(records)
    assert (settled.status, settled.value) == (LabelStatus.expert_adjudicated, "unsupported")
    # the original pair is still there for the consistency report
    assert retest_pairs(resolve(records)) == [("partial", "unsupported")]


def test_a_correction_supersedes_but_does_not_erase():
    records = [support("r1", "supported"), support("r2", "partial", supersedes="r1")]
    r = one(records)
    assert (r.value, r.deciding.record_id) == ("partial", "r2")
    assert [x.record_id for x in records] == ["r1", "r2"]  # both lines still on file


def test_two_live_first_pass_labels_for_one_item_is_an_error():
    with pytest.raises(LabelFileError, match="2 live first-pass expert records"):
        resolve([support("r1", "supported"), support("r2", "partial")])


def test_contradictory_label_files_are_rejected():
    with pytest.raises(LabelFileError, match="more than once"):
        resolve([support("r1", "supported"), support("r1", "supported", item="S0002")])
    with pytest.raises(LabelFileError, match="not in the file"):
        resolve([support("r2", "partial", supersedes="r1")])
    with pytest.raises(LabelFileError, match="differ in item"):
        resolve(
            [support("r1", "supported"), support("r2", "partial", item="S0002", supersedes="r1")]
        )
    with pytest.raises(LabelFileError, match="no first-pass label"):
        resolve([support("r1", "supported", label_pass="retest")])


def test_relevance_labels_resolve_per_question_and_document():
    records = [
        relevance("r1", 2, doc="D1"),
        relevance("r2", 0, doc="D2"),
        relevance("r3", 1, doc="D1", label_pass="retest"),
    ]
    resolved = resolve(records)
    assert resolved[("relevance", "Q001", "D2")].value == 0
    assert resolved[("relevance", "Q001", "D1")].status is LabelStatus.expert_disputed
    assert retest_pairs(resolved) == [(2, 1)]


# ---------------------------------------------------------------- files


def test_append_adds_a_line_and_leaves_earlier_bytes_alone(tmp_path):
    path = tmp_path / "labels" / "support.jsonl"
    append_jsonl(path, support("r1", "supported"))
    before = path.read_bytes()
    append_jsonl(path, support("r2", "partial", item="S0002", created_at=T0 + timedelta(minutes=1)))
    after = path.read_bytes()
    assert after.startswith(before) and after.count(b"\n") == 2
    back = read_jsonl(path, SupportLabelRecord)
    assert [r.record_id for r in back] == ["r1", "r2"]
    assert back[0] == support("r1", "supported")


def test_a_bad_line_is_reported_with_its_file_and_line_number(tmp_path):
    path = tmp_path / "support_items.jsonl"
    good = json.dumps(SUPPORT_ITEM)
    bad = json.dumps({**SUPPORT_ITEM, "statement": ""})
    path.write_text(good + "\n\n" + bad + "\n", encoding="utf-8")
    with pytest.raises(DatasetError, match=r"support_items\.jsonl:3: statement"):
        read_jsonl(path, SupportItem)


def test_manifest_checksums_catch_a_changed_or_missing_file(tmp_path):
    items = tmp_path / "support_items.jsonl"
    items.write_text(json.dumps(SUPPORT_ITEM) + "\n", encoding="utf-8")
    manifest = DatasetManifest(
        name="demo",
        version="0.1.0",
        guide_version="1.0",
        files={
            "support_items.jsonl": {"sha256": sha256_file(items), "records": 1},
            "questions.jsonl": {"sha256": "0" * 64},
        },
    )
    (tmp_path / "dataset.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    assert verify_manifest(tmp_path) == ["questions.jsonl: listed in the manifest but missing"]

    items.write_text(json.dumps({**SUPPORT_ITEM, "statement": "edited"}) + "\n", encoding="utf-8")
    assert "support_items.jsonl: contents differ from the manifest checksum" in verify_manifest(
        tmp_path
    )
