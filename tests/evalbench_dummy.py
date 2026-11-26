"""A dummy system and a tiny dataset, for testing the harness with NO patent code.

Nothing in this file imports the application. `DummyAdapter` is a complete adapter in about
forty lines: if the harness runs with it, the harness does not depend on PatentFlow.

The tiny dataset is small enough to score by hand. Every expected number in
`tests/test_evalbench_runner.py` and `tests/test_evalbench_pools.py` is worked out from the
tables in this docstring.

Corpus (4 documents)
    D1 "Zeolite membrane"   p1 "A zeolite membrane is calcined at 500° C. for 2 hours."
                            p2 "The zeolite membrane separates water from ethanol."
    D2 "Polymer membrane"   p1 "A polymer membrane is dried at 90° C. for 5 minutes."
    D3 "Zeolite catalyst"   p1 "A zeolite catalyst is calcined at 600° C."
    D4 "Copper electrode"   p1 "A copper electrode is plated at 25° C."

Dummy retrievers (a word = letters only, 4 or more of them, lower case)
    word_overlap  score = how many different question words occur in the document (title and
                  passages); best score first, ties by doc id; documents scoring 0 are left out
    reverse_id    the same documents, sorted by doc id from last to first

    q1 "Which zeolite membrane calcination conditions are given?"
         D1 has zeolite + membrane = 2, D2 has membrane = 1, D3 has zeolite = 1, D4 = 0
         word_overlap: D1 D2 D3        reverse_id: D3 D2 D1
    q2 "Which electrode or catalyst temperature is disclosed?"
         D3 has catalyst = 1, D4 has electrode = 1
         word_overlap: D3 D4           reverse_id: D4 D3

Dummy support judge
    no passage text -> invalid_citation; quote inside the passage -> supported; else unsupported

Support items, the dummy's verdict, and the made-up labels used ONLY in the temp copy
    id  origin         dummy verdict     expert label      AI label
    s1  constructed    supported         supported         supported
    s2  constructed    supported         partial           -
    s3  system_output  supported         supported         -
    s4  constructed    unsupported       invalid_citation  -
    s5  system_output  invalid_citation  invalid_citation  -
    s6  system_output  supported         -                 unsupported
    s7  system_output  supported         -                 -
"""

from __future__ import annotations

import gzip
import json
import re
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from evalbench.adapters.base import Adapter, AdapterError, RankedDocs, SupportVerdict
from evalbench.io import append_jsonl, file_entry, save_manifest
from evalbench.schema import (
    CorpusDocument,
    CorpusPassage,
    DatasetManifest,
    Evidence,
    Origin,
    QuestionItem,
    RelevanceLabelRecord,
    RequiredFact,
    SupportItem,
    SupportLabel,
    SupportLabelRecord,
)

_WORD = re.compile(r"[a-z]{4,}")


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


class DummyAdapter(Adapter):
    name = "dummy"

    def __init__(self) -> None:
        self._docs: dict[str, set[str]] = {}

    def prepare(self, corpus: Sequence[CorpusDocument]) -> None:
        self._docs = {
            d.doc_id: _words(d.title + " " + " ".join(p.text for p in d.passages)) for d in corpus
        }

    def retrievers(self) -> tuple[str, ...]:
        return ("word_overlap", "reverse_id")

    def retrievers_not_built(self) -> dict[str, str]:
        return {"crystal_ball": "not built: this is a test double"}

    def retrieve(self, question: QuestionItem, retriever: str, k: int) -> RankedDocs:
        wanted = _words(question.question)
        scores = {d: len(wanted & words) for d, words in self._docs.items()}
        hits = [d for d, s in scores.items() if s > 0]
        if retriever == "word_overlap":
            ranked = sorted(hits, key=lambda d: (-scores[d], d))
        elif retriever == "reverse_id":
            ranked = sorted(hits, reverse=True)
        else:
            raise AdapterError(f"no retriever '{retriever}'")
        return RankedDocs(
            question_id=question.item_id, retriever=retriever, doc_ids=tuple(ranked[:k])
        )

    def judge_support(self, item: SupportItem) -> SupportVerdict:
        if item.passage_text is None:
            label = SupportLabel.invalid_citation
        elif item.quote in item.passage_text:
            label = SupportLabel.supported
        else:
            label = SupportLabel.unsupported
        return SupportVerdict(item_id=item.item_id, label=label)


# ---------------------------------------------------------------------------------------
# The tiny dataset
# ---------------------------------------------------------------------------------------

P = {
    "D1:p1": "A zeolite membrane is calcined at 500° C. for 2 hours.",
    "D1:p2": "The zeolite membrane separates water from ethanol.",
    "D2:p1": "A polymer membrane is dried at 90° C. for 5 minutes.",
    "D3:p1": "A zeolite catalyst is calcined at 600° C.",
    "D4:p1": "A copper electrode is plated at 25° C.",
}
TITLES = {
    "D1": "Zeolite membrane",
    "D2": "Polymer membrane",
    "D3": "Zeolite catalyst",
    "D4": "Copper electrode",
}
WHEN = datetime(2026, 1, 1, tzinfo=UTC)


def copy_without_expert_labels(dataset: Path, target: Path) -> Path:
    """A copy of a dataset folder as it stood before anyone labelled it.

    Tests that check the "awaiting expert labels" state must not depend on whether the real
    dataset has been labelled yet: they run on this copy. `labels/` holds expert records only
    and is not listed in the manifest, so the copy still validates.
    """
    shutil.copytree(dataset, target, ignore=shutil.ignore_patterns("labels"))
    return target


def tiny_corpus() -> list[CorpusDocument]:
    return [
        CorpusDocument(
            doc_id=doc_id,
            title=title,
            passages=tuple(
                CorpusPassage(passage_id=pid, section="description", text=text)
                for pid, text in P.items()
                if pid.startswith(doc_id + ":")
            ),
        )
        for doc_id, title in TITLES.items()
    ]


def _item(
    item_id: str, kind: str, passage_id: str, quote: str, statement: str, text=""
) -> SupportItem:
    doc_id = passage_id.split(":")[0]
    return SupportItem(
        item_id=item_id,
        doc_id=doc_id,
        passage_id=passage_id,
        family_id=doc_id,
        statement=statement,
        quote=quote,
        passage_text=P[passage_id] if text == "" else text,
        origin=Origin(kind=kind, source=f"test#{item_id}", produced_by="test"),
    )


def tiny_items() -> list[SupportItem]:
    return [
        _item(
            "s1", "constructed", "D1:p1", "calcined at 500° C. for 2 hours", "Calcined at 500 °C."
        ),
        _item("s2", "constructed", "D2:p1", "dried at 90° C.", "All polymer membranes are dried."),
        _item("s3", "system_output", "D3:p1", "calcined at 600° C.", "Calcined at 600 °C."),
        _item("s4", "constructed", "D4:p1", "plated at 35° C.", "Plated at 35 °C."),
        _item("s5", "system_output", "D4:p1", "plated at 25° C.", "Plated at 25 °C.", text=None),
        _item(
            "s6", "system_output", "D1:p2", "separates water from ethanol", "Separates methanol."
        ),
        _item("s7", "system_output", "D2:p1", "for 5 minutes", "Dried for 5 minutes."),
    ]


def tiny_questions(notes: str = "Reviewed.") -> list[QuestionItem]:
    return [
        QuestionItem(
            item_id="q1",
            question="Which zeolite membrane calcination conditions are given?",
            corpus_id="tiny",
            notes=notes,
            required_facts=(
                RequiredFact(
                    fact_id="f1",
                    statement="The zeolite membrane is calcined at 500 °C for 2 hours.",
                    evidence=(
                        Evidence(
                            doc_id="D1", passage_id="D1:p1", quote="calcined at 500° C. for 2 hours"
                        ),
                    ),
                    key_terms=("calcined",),
                    key_values=("500° C.", "2 hours"),
                ),
            ),
        ),
        QuestionItem(
            item_id="q2",
            question="Which electrode or catalyst temperature is disclosed?",
            corpus_id="tiny",
            notes=notes,
            required_facts=(
                RequiredFact(
                    fact_id="f1",
                    statement="The zeolite catalyst is calcined at 600 °C.",
                    evidence=(
                        Evidence(
                            doc_id="D3",
                            passage_id="D3:p1",
                            quote="A zeolite catalyst is calcined at 600° C.",
                        ),
                    ),
                    key_terms=("zeolite catalyst",),
                    key_values=("600° C.",),
                ),
            ),
        ),
    ]


def _dump(records) -> str:
    return "".join(
        json.dumps(r.model_dump(mode="json"), ensure_ascii=False) + "\n" for r in records
    )


def support_label(
    record_id: str,
    item_id: str,
    label: str,
    reason: str | None = None,
    *,
    kind: str = "expert",
    label_pass: str = "first",
    guide: str = "1.0",
) -> SupportLabelRecord:
    return SupportLabelRecord(
        record_id=record_id,
        labeler_id="test-labeller",
        labeler_kind=kind,
        label_pass=label_pass,
        guide_version=guide,
        created_at=WHEN,
        item_id=item_id,
        label=label,
        reason=reason,
    )


def relevance_label(
    record_id: str, question_id: str, doc_id: str, grade: int
) -> RelevanceLabelRecord:
    return RelevanceLabelRecord(
        record_id=record_id,
        labeler_id="test-labeller",
        labeler_kind="expert",
        label_pass="first",
        guide_version="1.0",
        created_at=WHEN,
        question_id=question_id,
        doc_id=doc_id,
        grade=grade,
    )


AI_LABELS = [("ai1", "s1", "supported"), ("ai6", "s6", "unsupported")]
EXPERT_LABELS = [
    ("e1", "s1", "supported", None),
    ("e2", "s2", "partial", "over_generalised"),
    ("e3", "s3", "supported", None),
    ("e4", "s4", "invalid_citation", "quote_not_in_passage"),
    ("e5", "s5", "invalid_citation", "quote_not_in_passage"),
]
RELEVANCE_LABELS = [
    ("r1", "q1", "D1", 2),
    ("r2", "q1", "D2", 0),
    ("r3", "q1", "D3", 2),
    ("r4", "q2", "D3", 1),
]


def build_tiny_dataset(folder: Path, *, notes: str = "Reviewed.") -> Path:
    """Write the tiny dataset: corpus, items, AI labels and DRAFT questions. No expert label."""
    (folder / "drafts").mkdir(parents=True)
    (folder / "provisional").mkdir()
    with gzip.open(folder / "corpus.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(_dump(tiny_corpus()))
    (folder / "support_items.jsonl").write_text(_dump(tiny_items()), encoding="utf-8")
    (folder / "provisional" / "support_ai_labels.jsonl").write_text(
        _dump(
            support_label(rid, item, label, kind="ai", guide="none")
            for rid, item, label in AI_LABELS
        ),
        encoding="utf-8",
    )
    (folder / "drafts" / "questions.jsonl").write_text(
        _dump(tiny_questions(notes)), encoding="utf-8"
    )
    pinned = ["corpus.jsonl.gz", "support_items.jsonl", "provisional/support_ai_labels.jsonl"]
    save_manifest(
        folder,
        DatasetManifest(
            name="tiny",
            version="0.1.0",
            guide_version="1.0",
            files={rel: file_entry(folder / rel) for rel in pinned},
        ),
    )
    return folder


def add_expert_labels(folder: Path) -> None:
    """Made-up expert labels, for the temp copy only. Never point this at a real dataset."""
    for rid, item, label, reason in EXPERT_LABELS:
        append_jsonl(folder / "labels" / "support.jsonl", support_label(rid, item, label, reason))


def add_relevance_labels(folder: Path) -> None:
    for rid, qid, doc, grade in RELEVANCE_LABELS:
        append_jsonl(folder / "labels" / "relevance.jsonl", relevance_label(rid, qid, doc, grade))


def tiny_label_facts(folder: Path, **changes) -> Path:
    """A label facts file for the tiny dataset, written beside it. Returns its path.

    By construction (made up for the tests): s1 is clean, s2 and s4 carry a planted fault.
    s2 is found only by reading, s4 is announced by the page. The label of s3 is "AI-led".

    HAND-WORKED from the table at the top of this file:
        clean passed by the dummy            s1 supported                      = 1 of 1
        planted faults rejected by the dummy s2 supported (passed), s4 unsupported = 1 of 2
        read-only faults the labeller caught s2 labelled partial               = 1 of 1
        announced faults caught              s4 labelled invalid_citation      = 1 of 1
        AI-led labels                        s3, of the 5 labelled items       = 1 of 5
    """
    facts = {
        "schema": "evalbench.label_facts/1",
        "dataset_name": "tiny",
        "dataset_version": "0.1.0",
        "source": "tests/evalbench_dummy.py",
        "written": "2026-01-01",
        "clean_items": ["s1"],
        "planted_fault_items": ["s2", "s4"],
        "attention_read_only_items": ["s2"],
        "attention_announced_items": ["s4"],
        "attention_not_counted": {},
        "ai_led_items": ["s3"],
        "limits": "Made-up labels on a seven-item dataset: these figures test the code only.",
    }
    facts.update(changes)
    path = folder.parent / f"{folder.name}-label-facts.json"
    path.write_text(json.dumps(facts, indent=2), encoding="utf-8")
    return path


# AI grades for the tiny pools, made up for the tests and deliberately DIFFERENT from the
# expert's (RELEVANCE_LABELS says q1: D1=2, D2=0, D3=2), so a test can tell which grades a
# figure was computed from.
#   word_overlap q1 top 2 = D1 D2: by the expert 1 of 2 known = 0.5; by the AI 2 of 2 = 1.0.
RELEVANCE_JUDGE_GRADES = {("q1", "D1"): 2, ("q1", "D2"): 2, ("q1", "D3"): 0}
RELEVANCE_JUDGE_FILE = "provisional/relevance_judge_labels.jsonl"


def add_relevance_judge_labels(folder: Path, *, kind: str = "ai", extra=(), skip=()) -> None:
    """Write AI relevance grades for every pooled pair of the tiny dataset and pin the file.

    A pair not named in `RELEVANCE_JUDGE_GRADES` gets grade 2 when the document is D4 and
    grade 1 otherwise. `extra` adds (question id, document id, grade) records as they are.
    """
    from evalbench.pools import frozen_questions, load_pool, pin_files
    from evalbench.schema import LabelerKind

    pairs = [
        (q.item_id, e.doc_id)
        for q in frozen_questions(folder)
        for e in load_pool(folder, q.item_id)
    ]
    rows = [
        (qid, doc, RELEVANCE_JUDGE_GRADES.get((qid, doc), 2 if doc == "D4" else 1))
        for qid, doc in sorted(pairs)
        if (qid, doc) not in set(skip)  # `skip` leaves pooled pairs without a grade
    ]
    for qid, doc, grade in [*rows, *extra]:
        record = relevance_label(f"rj-{qid}-{doc}", qid, doc, grade).model_copy(
            update={"labeler_kind": LabelerKind(kind), "labeler_id": "relevance-judge-test"}
        )
        append_jsonl(folder / RELEVANCE_JUDGE_FILE, record)
    pin_files(folder, [RELEVANCE_JUDGE_FILE])
