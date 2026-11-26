"""What has to stand beside an expert score before anyone may read it.

An expert score answers "how often does the system agree with the labeller?". It says nothing
about whether the labeller was right, or whether the system catches faults nobody had to label.
Three things answer that, and the report prints them next to every expert figure:

(a) Constructed controls. Some items were written on purpose: half are clean, half carry one
    planted fault. Which half an item is in is known BY CONSTRUCTION, so the system can be
    scored on them without any human label.
(b) The labeller attention check. The same planted faults also went past the labeller. How many
    did the labeller catch? And how many labels follow an answer the labeller asked an AI for?
(c) One sentence of limits.

Which item is clean, which carries a planted fault and which label was AI-led cannot be worked
out from the dataset: somebody has to write it down. That is the small tracked "facts" file
(`docs/evalbench/label-log-facts.json`, taken from `docs/evalbench/LABEL-LOG.md`). It holds
LISTS OF ITEM IDS and one sentence, never a count. Every count is worked out here from the
items, the system's verdicts and the label file, so a count can never go stale on its own.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from evalbench.labelling import is_recheck
from evalbench.labels import LabelFileError, expert_only, resolve
from evalbench.schema import SupportItem, SupportLabel, SupportLabelRecord

FACTS_SCHEMA = "evalbench.label_facts/1"
DEFAULT_FACTS_FILE = Path("docs/evalbench/label-log-facts.json")
PASS = SupportLabel.supported.value

BY_CONSTRUCTION = (
    "by construction: the fault was planted when the item was written; no human label is used"
)


class LabelFacts(BaseModel):
    """The facts file. Unknown fields are errors, so a typo cannot hide a list."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    schema_name: Literal["evalbench.label_facts/1"] = Field(alias="schema")
    dataset_name: str
    dataset_version: str
    source: str  # the document these lists were taken from
    written: str  # the date the lists were written down
    # Constructed items, split by how they were written.
    clean_items: tuple[str, ...]
    planted_fault_items: tuple[str, ...]
    # Optional: the KIND of fault each planted item carries ("number", "negation", ...). When
    # given it must name every planted item and no other, and the result then also counts the
    # controls kind by kind. A dataset whose faults were written by hand may leave it out.
    planted_fault_kinds: dict[str, str] = Field(default_factory=dict)
    # The attention check uses only planted faults the labeller met ALONE (no AI consulted).
    # "read only": the statement differs from the quote and only reading finds it.
    # "announced": the labelling page itself says something is wrong (no passage at the address).
    attention_read_only_items: tuple[str, ...]
    attention_announced_items: tuple[str, ...]
    # Planted-fault items met alone that are left out of the check, each with the reason.
    attention_not_counted: dict[str, str] = Field(default_factory=dict)
    # Items whose label follows an answer the labeller asked an AI for.
    ai_led_items: tuple[str, ...]
    limits: str = Field(min_length=20)  # one sentence, printed beside the score


def not_recorded(reason: str) -> dict:
    """The block for a result that has nothing to put beside its expert score."""
    return {"status": "not recorded", "reason": reason}


def load_facts(path: Path | str) -> LabelFacts:
    """Read the facts file, or raise ValueError with one sentence saying what is wrong."""
    try:
        return LabelFacts.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"{path}: cannot be read ({e})") from e
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise ValueError(f"{path}: {where}: {first['msg']}") from e


def _labels(records: Sequence[SupportLabelRecord]) -> dict[str, str]:
    """item id -> the label a score may use (verified or adjudicated by the expert)."""
    return {
        target[1]: str(r.value)
        for target, r in expert_only(resolve(records)).items()
        if r.value is not None
    }


def _caught(item_ids: Sequence[str], labels: Mapping[str, str]) -> list[str]:
    """A planted fault is caught when the label is anything other than "supported"."""
    return [i for i in item_ids if labels[i] != PASS]


def by_fault_kind(kinds: Mapping[str, str], predicted: Mapping[str, str]) -> dict:
    """Planted faults counted kind by kind: how many, how many rejected, which got through.

    `verdicts` holds the system's own words for the items of that kind. "Rejected" means any
    verdict other than "supported", the same rule as the total above it.
    """
    out: dict[str, dict] = {}
    for kind in sorted(set(kinds.values())):
        ids = sorted(i for i, k in kinds.items() if k == kind)
        verdicts: dict[str, int] = {}
        for item_id in ids:
            verdicts[predicted[item_id]] = verdicts.get(predicted[item_id], 0) + 1
        out[kind] = {
            "total": len(ids),
            "rejected": sum(predicted[i] != PASS for i in ids),
            "passed": [i for i in ids if predicted[i] == PASS],
            "verdicts": dict(sorted(verdicts.items())),
        }
    return out


def beside_the_score(
    facts_path: Path | str | None,
    *,
    dataset_name: str,
    dataset_version: str,
    items: Sequence[SupportItem],
    predicted: Mapping[str, str],
    expert_records: Sequence[SupportLabelRecord],
) -> dict:
    """The block the report prints next to the expert score, or the reason there is none.

    Never raises for a missing or wrong facts file: the run still writes its result, and the
    report then withholds the expert figures and prints the reason instead.
    """
    if facts_path is None:
        return not_recorded("no label facts file was given to this run")
    if not Path(facts_path).is_file():
        return not_recorded(f"the label facts file {facts_path} does not exist")
    try:
        facts = load_facts(facts_path)
    except ValueError as e:
        return not_recorded(str(e))
    if (facts.dataset_name, facts.dataset_version) != (dataset_name, dataset_version):
        return not_recorded(
            f"the label facts file is about {facts.dataset_name} {facts.dataset_version}, "
            f"this run is about {dataset_name} {dataset_version}"
        )
    if not predicted:
        return not_recorded("the system gave no support verdicts in this run")

    constructed = {i.item_id for i in items if i.origin.kind == "constructed"}
    clean, planted = set(facts.clean_items), set(facts.planted_fault_items)
    if clean & planted:
        return not_recorded("the label facts file lists an item as both clean and planted fault")
    if clean | planted != constructed:
        return not_recorded(
            "the label facts file does not split exactly the constructed items of this dataset "
            f"({len(clean | planted)} listed, {len(constructed)} constructed)"
        )
    kinds = dict(facts.planted_fault_kinds)
    if kinds and set(kinds) != planted:
        return not_recorded(
            "the label facts file gives a fault kind for "
            f"{len(kinds)} items but lists {len(planted)} planted faults; a table by fault kind "
            "would leave items out or count items that carry no fault"
        )
    listed = (
        set(facts.attention_read_only_items)
        | set(facts.attention_announced_items)
        | set(facts.attention_not_counted)
    )
    if not listed <= planted:
        return not_recorded("the attention check lists an item that is not a planted fault")
    known = {i.item_id for i in items}
    if not set(facts.ai_led_items) <= known:
        return not_recorded("the label facts file names an AI-led item that is not in the dataset")

    try:
        final = _labels(expert_records)
        # The first pass alone: the same file with every second-look ("recheck") record left
        # out. A recheck record replaces an earlier one, so without it the earlier one counts.
        first = _labels([r for r in expert_records if not is_recheck(r)])
    except LabelFileError as e:
        return not_recorded(f"the label file cannot be read as one label per item ({e})")

    ai_led = set(facts.ai_led_items)

    def met_alone(ids: Sequence[str]) -> list[str]:
        # Only items that have a label, and whose label was not led by an AI, say anything
        # about the labeller's own attention.
        return [i for i in ids if i in final and i in first and i not in ai_led]

    read_only = met_alone(facts.attention_read_only_items)
    announced = met_alone(facts.attention_announced_items)
    caught_final = _caught(read_only, final)
    controls: dict = {
        "measured_against": BY_CONSTRUCTION,
        "clean_total": len(clean),
        "clean_passed": sum(predicted[i] == PASS for i in clean),
        "planted_total": len(planted),
        "planted_rejected": sum(predicted[i] != PASS for i in planted),
        "planted_passed": sorted(i for i in planted if predicted[i] == PASS),
    }
    if kinds:
        # Only when the facts file names the kinds: a result for a dataset without them keeps
        # exactly the block it always had, so old result files and new ones compare cleanly.
        controls["clean_failed"] = sorted(i for i in clean if predicted[i] != PASS)
        controls["by_fault_kind"] = by_fault_kind(kinds, predicted)
    return {
        "status": "recorded",
        "reason": None,
        "source": facts.source,
        "written": facts.written,
        "constructed_controls": controls,
        "attention_check": {
            "measured_against": (
                "by construction: planted faults the labeller met alone, without asking an AI"
            ),
            "read_only_total": len(read_only),
            "read_only_caught_first_pass": len(_caught(read_only, first)),
            "read_only_caught_final": len(caught_final),
            # These labels say "supported" on an item that carries a fault by construction:
            # they are wrong labels, and they are still in the key the scores use.
            "known_wrong_labels": sorted(set(read_only) - set(caught_final)),
            "announced_total": len(announced),
            "announced_caught_final": len(_caught(announced, final)),
            "not_counted": dict(facts.attention_not_counted),
        },
        "ai_led_labels": {
            "count": sum(i in final for i in ai_led),
            "of_labelled_items": len(final),
        },
        "limits": facts.limits,
    }
