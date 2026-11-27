"""CPC scope of the art-search index (a fixed set of inorganic chemistry and separation classes).

A document is in scope when ANY of its CPC codes (inventive or additional) falls in:
  C01B (incl. C01B 3 hydrogen, C01B 32 carbon, C01B 39 zeolites), C01G, C02F, C25B,
  B01D 61, 67, 69, 71 (membranes),
  B01J 20, 21, 23, 29, 35, 37 (sorbents, catalysts, zeolites).
"""

from __future__ import annotations

import re

WHOLE_SUBCLASSES = frozenset({"C01B", "C01G", "C02F", "C25B"})
MAIN_GROUPS = {
    "B01D": frozenset({61, 67, 69, 71}),
    "B01J": frozenset({20, 21, 23, 29, 35, 37}),
}

SCOPE_TEXT = "C01B, C01G, C02F, C25B, B01D 61/67/69/71, B01J 20/21/23/29/35/37 (any CPC, inventive or additional)"

_CPC = re.compile(r"^\s*([A-H])\s*(\d{2})\s*([A-Z])\s*(\d{1,4})\s*(?:/\s*(\d+))?")


def split_cpc(code: str) -> tuple[str, int | None] | None:
    """'C01B32/184' -> ('C01B', 32); 'C02F' -> ('C02F', None)."""
    m = _CPC.match(code.upper())
    if m:
        return m.group(1) + m.group(2) + m.group(3), int(m.group(4))
    m = re.match(r"^\s*([A-H])\s*(\d{2})\s*([A-Z])\s*$", code.upper())
    if m:
        return m.group(1) + m.group(2) + m.group(3), None
    return None


def in_scope(code: str) -> bool:
    parts = split_cpc(code)
    if not parts:
        return False
    sub, group = parts
    if sub in WHOLE_SUBCLASSES:
        return True
    groups = MAIN_GROUPS.get(sub)
    return bool(groups) and group in groups


def any_in_scope(codes: list[str]) -> bool:
    return any(in_scope(c) for c in codes)


# Byte-level prefilter run on the raw XML before parsing. It also matches IPC codes (same element
# names), so it is deliberately loose; the exact check runs on the parsed CPC list.
_RAW_CODE = re.compile(
    rb"<section>([A-H])</section>\s*<class>(\d\d)</class>\s*<subclass>([A-Z])</subclass>"
    rb"\s*<main-group>\s*(\d+)\s*</main-group>"
)


def raw_maybe_in_scope(raw: bytes) -> bool:
    for m in _RAW_CODE.finditer(raw):
        sub = (m.group(1) + m.group(2) + m.group(3)).decode()
        if sub in WHOLE_SUBCLASSES:
            return True
        groups = MAIN_GROUPS.get(sub)
        if groups and int(m.group(4)) in groups:
            return True
    return False


def cpc_matches_filter(codes: list[str], prefix: str) -> bool:
    """`--cpc C02F` or `--cpc B01D69` or `--cpc C01B32/18`: prefix match ignoring spaces."""
    want = re.sub(r"\s+", "", prefix.upper())
    return any(re.sub(r"\s+", "", c.upper()).startswith(want) for c in codes)
