"""The development half and the held-out half for the support judge, version 2.

WHY A SPLIT. Version 1 of the judge was never tuned on a benchmark item, so all 72 labelled
items were test items. Version 2 IS shaped on real disagreements. A prompt that is shaped on
some items and then scored on the same items shows nothing: it has seen the answers. So the
labelled items are cut in two BEFORE anybody looks at a held-out item. The judge is shaped on
the development half. The held-out half is scored once, when the judge is frozen.

THE RULE, in words (`RULE` below is the same text, and it goes into the split file):

1. Only documents that hold at least one expert-labelled item are split.
2. A document whose labelled items are system outputs: development when it is one of the
   seven documents of `sampling/dev_docs_1.json` (the checker was designed on them, so they
   count as seen), held out otherwise.
3. The documents whose labelled items are constructed: sort their ids as plain text, go
   through them in that order, and give each document to the half that holds fewer
   constructed items at that moment. A tie goes to the held-out half.

WHY THIS RULE. It reads a document id, the kind of an item and how many labelled items a
document has. It reads no statement, no quote, no passage, no label and no judge answer, and
it needs no random number, so it gives the same halves on every machine. Step 3 balances by
count because the constructed items sit very unevenly in their documents (one document holds
13 of the 40): taking every second document would have given 27 against 13.

The split is by DOCUMENT, never by item (`docs/evalbench/SPEC.md`, decision 7). Two items
from one document share its vocabulary and its odd spellings; one in each half would let the
judge learn the held-out half through the back door.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

SPLIT_FILE = "sampling/judge_split_2.json"
SPLIT_SCHEMA = "judge-split/1"
DEVELOPMENT = "development"
HELD_OUT = "held_out"

RULE = (
    "Only documents that hold at least one expert-labelled support item are split. "
    "(1) A document whose labelled items are system outputs is development when it is named "
    "in sampling/dev_docs_1.json and held out otherwise. "
    "(2) The documents whose labelled items are constructed are sorted by document id as "
    "plain text and taken in that order; each goes to the half that holds fewer constructed "
    "items at that moment, and a tie goes to the held-out half. "
    "Nothing about a statement, a quote, a passage, a label or a judge answer is read. The "
    "split is by document: every item of a development document is development data, every "
    "item of a held-out document is held out. An item of a document that is in neither list "
    "has no expert label and is treated as held out: it is not read while the judge is shaped."
)
WHY = (
    "Version 2 of the support judge is shaped on the development half only and scored once "
    "on the held-out half. This file was committed before any held-out item was examined."
)


@dataclass(frozen=True)
class LabelledItem:
    """The three things the rule may know about a labelled item. No text, no label."""

    item_id: str
    doc_id: str
    kind: str  # "constructed" or "system_output"


def split_documents(
    labelled: Sequence[LabelledItem], earlier_dev_docs: Sequence[str]
) -> tuple[list[str], list[str]]:
    """(development document ids, held-out document ids), each sorted. See the rule above."""
    kinds_of: dict[str, set[str]] = {}
    count_of: dict[str, int] = {}
    for item in labelled:
        kinds_of.setdefault(item.doc_id, set()).add(item.kind)
        count_of[item.doc_id] = count_of.get(item.doc_id, 0) + 1
    mixed = sorted(d for d, kinds in kinds_of.items() if len(kinds) > 1)
    if mixed:
        # The rule has no answer for such a document, so it must not guess one.
        raise ValueError(f"documents hold both constructed items and system outputs: {mixed}")

    seen_before = set(earlier_dev_docs)
    dev: list[str] = []
    held: list[str] = []
    constructed_in = {DEVELOPMENT: 0, HELD_OUT: 0}
    # `sorted` on text: the order depends on the ids alone, never on the order of the file.
    for doc_id in sorted(kinds_of):
        if kinds_of[doc_id] == {"constructed"}:
            # Strictly fewer on the development side is the only way a document goes there;
            # equal counts are a tie, and a tie goes to the held-out half.
            side = (
                DEVELOPMENT if constructed_in[DEVELOPMENT] < constructed_in[HELD_OUT] else HELD_OUT
            )
            constructed_in[side] += count_of[doc_id]
        else:
            side = DEVELOPMENT if doc_id in seen_before else HELD_OUT
        (dev if side == DEVELOPMENT else held).append(doc_id)
    return dev, held


@dataclass(frozen=True)
class JudgeSplit:
    """The split as read from the file. `side_of_doc` answers for any document id."""

    dev_doc_ids: frozenset[str]
    held_out_doc_ids: frozenset[str]

    def side_of_doc(self, doc_id: str) -> str:
        # Anything that is not named as development is held out. That is the safe default:
        # an unknown document can never slip into the half the judge is shaped on.
        return DEVELOPMENT if doc_id in self.dev_doc_ids else HELD_OUT

    def halves(self, doc_of_item: Mapping[str, str]) -> tuple[list[str], list[str]]:
        """(development item ids, held-out item ids) for the items given, each sorted."""
        dev = sorted(i for i, d in doc_of_item.items() if self.side_of_doc(d) == DEVELOPMENT)
        held = sorted(i for i, d in doc_of_item.items() if self.side_of_doc(d) == HELD_OUT)
        return dev, held


def load_split(dataset: Path | str) -> JudgeSplit:
    """Read `sampling/judge_split_2.json`. Raises ValueError when it is not a usable split."""
    path = Path(dataset) / SPLIT_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"{SPLIT_FILE}: cannot be read: {e}") from e
    if data.get("schema") != SPLIT_SCHEMA:
        raise ValueError(f"{SPLIT_FILE}: schema is {data.get('schema')!r}, not {SPLIT_SCHEMA!r}")
    dev = frozenset(data.get("dev_doc_ids") or ())
    held = frozenset(data.get("held_out_doc_ids") or ())
    both = sorted(dev & held)
    if both:
        raise ValueError(f"{SPLIT_FILE}: documents on both sides: {both}")
    if not dev or not held:
        raise ValueError(f"{SPLIT_FILE}: one half is empty")
    return JudgeSplit(dev, held)
