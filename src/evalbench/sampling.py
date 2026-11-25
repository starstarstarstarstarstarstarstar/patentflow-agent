"""Seeded sampling that can be redone by hand, on any machine, in any language.

Why not `random.sample`? A random-number generator gives the same numbers only for the same
library and version. A hash does not have that problem: sha256 of a given text is the same
everywhere, for ever. So every "random" choice here is made by sorting ids by a hash of
(seed, purpose, id) and taking them from the top. To audit one choice, hash one line of text:

    printf 'my-seed:draw:item-7' | sha256sum

Two more things follow from sorting by hash instead of rolling dice:

- Adding or removing one candidate never reshuffles the others. If an item must be dropped
  later, every other item keeps its place and the next one in hash order moves up.
- The seed is plain text in a file, not a hidden state.

Nothing here knows about patents: ids are just strings.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence


def hash_key(seed: str, purpose: str, item_id: str) -> str:
    """The sort key of one id. `purpose` keeps two uses of one seed from giving the same order."""
    return hashlib.sha256(f"{seed}:{purpose}:{item_id}".encode()).hexdigest()


def hash_order(ids: Iterable[str], seed: str, purpose: str) -> list[str]:
    """The ids, sorted by their hash. Ties cannot happen for distinct ids, but sort by id too."""
    return sorted(ids, key=lambda i: (hash_key(seed, purpose, i), i))


def stratified_draw(
    frame: Mapping[str, Iterable[str]], allocation: Mapping[str, int], seed: str
) -> dict[str, list[str]]:
    """Take `allocation[stratum]` ids from each stratum of `frame`, in hash order.

    A stratum is a group the population was split into before drawing (here: what the verifier
    said about a fact). Drawing a fixed number from each group, instead of from the whole pile,
    is what lets a rare group be over-sampled; the counts are kept so that results can later be
    weighted back to the real proportions.

    When a stratum holds fewer ids than asked for, all of them are taken: nothing is invented
    to fill the gap, and the caller can see the shortfall in the lengths of the result.
    """
    if set(frame) != set(allocation):
        raise ValueError("the frame and the allocation must name the same strata")
    seen: set[str] = set()
    out: dict[str, list[str]] = {}
    for stratum in frame:
        ids = list(frame[stratum])
        if len(ids) != len(set(ids)) or seen & set(ids):
            raise ValueError(f"an id appears twice in the frame (stratum {stratum!r})")
        seen.update(ids)
        if allocation[stratum] < 0:
            raise ValueError(f"cannot draw a negative number from {stratum!r}")
        out[stratum] = hash_order(ids, seed, "draw")[: allocation[stratum]]
    return out


def blocked_order(
    drawn: Mapping[str, Sequence[str]], per_block: Mapping[str, int], seed: str
) -> list[str]:
    """One fixed labelling order in which every block holds the same mix of strata.

    The ids of each stratum are dealt out in the order they were drawn: the first
    `per_block[stratum]` go to block 0, the next to block 1, and so on. Inside a block the ids
    are sorted by hash, so a position inside a block says nothing about the stratum.

    Why blocks: labelling may stop after any block (the first batch is one block). Each block is
    a small copy of the whole draw, so whatever has been labelled so far is still a properly
    stratified sample, with a known count per stratum.
    """
    if set(drawn) != set(per_block):
        raise ValueError("the draw and the block recipe must name the same strata")
    blocks: dict[int, list[str]] = {}
    for stratum, ids in drawn.items():
        size = per_block[stratum]
        if size < 1:
            raise ValueError(f"a block needs at least one item of {stratum!r}")
        for position, item_id in enumerate(ids):
            # // is whole-number division: positions 0..size-1 give 0, the next `size` give 1.
            blocks.setdefault(position // size, []).append(item_id)
    order: list[str] = []
    for block_no in sorted(blocks):
        order.extend(hash_order(blocks[block_no], seed, "order"))
    return order
