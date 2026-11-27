"""Build `datasets/real-faults-v0/`: citation faults a real model made, and matched correct ones.

Every statement, quote and passage here was written by a model (qwen/qwen3.5-9b) in one of the
16 stored landscape benchmark runs, and copied without a change. Nothing is planted or generated.
What differs between the three sources is only HOW we know whether an item is a fault:

- `expert`   the expert's label on a system-output support item of patent-chem-v1.
- `script`   a fact a script can prove: the quote is not in the cited passage, or a number in the
             statement is in no form in the passage. Proven absence, not a reader's judgment.
- `ai_reading` Claude (an AI) read a seeded sample blind to the checker. Kept in its own file,
               never mixed with the expert labels, never called accuracy.

Run it from the repository root (needs the private run database and exclusion file, so only the
dataset's author can; no model, no network, a few seconds):

    .venv/bin/python benchmarks/real_faults/build.py build   # expert.jsonl, script.jsonl, frame
    .venv/bin/python benchmarks/real_faults/build.py draw    # the blind sample to be read
    .venv/bin/python benchmarks/real_faults/build.py join    # readings -> ai_reading.jsonl

It sits outside the `evalbench` package because it imports PatentFlow, which the package must not.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import re
import sys
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))

OUT = ROOT / "datasets" / "real-faults-v0"
SUPPORT_DIR = ROOT / "datasets" / "patent-chem-v1"
# Not in the repository: the documents the support draw left out for privacy. Same rule here.
EXCLUDED = Path.home() / ".config" / "patentflow" / "evalbench_support_excluded.json"
# The 4 system-output labels made after the labeller asked an AI (docs/evalbench/LABEL-LOG.md 1).
AI_LED = frozenset({"sys-1ce75a6200ef", "sys-484dc4041dea", "sys-7435bac96441", "sys-3ad01ac67860"})
SEED = "real-faults-v0/ai-reading/1"  # benchmarks/real_faults/AI-READING-RULE.md
PER_STRATUM = 30
FAULT_LABELS = {"partial", "unsupported", "invalid_citation"}
READING_KINDS = {
    "quote_not_in_passage",
    "quote_spliced",
    "number_or_unit_not_carried",
    "entity_not_carried",
    "overclaim",
    "wrong_attribute",
    "not_a_fact",
}

# ------------------------------------------------------------------ the script's two proofs

_DASHES = dict.fromkeys(map(ord, "−‐‑‒–—―"), "-")


def squash(text: str) -> str:
    """Text with every difference that cannot change meaning taken out.

    NFKC folds look-alike characters, casefold drops case, dashes become one dash, and ALL
    whitespace goes (patent XML writes "H 2 O 2" where a model writes "H2O2"). This is more
    lenient than the checker, on purpose: when a quote is still not found after this, its
    absence is a fact, not a matter of how strict a rule is.
    """
    text = unicodedata.normalize("NFKC", text).casefold().translate(_DASHES)
    return re.sub(r"\s+", "", text)


def quote_fault(quote: str, passage: str) -> str | None:
    """`quote_spliced`, `quote_not_in_passage`, or None when the quote is in the passage."""
    q, p = squash(quote), squash(passage)
    if q in p:
        return None
    # An ellipsis, or a cut at one word boundary whose two halves are both there: the model
    # joined pieces that are not next to each other in the source.
    pieces = [squash(x) for x in re.split(r"\.\.\.|…", quote) if squash(x)]
    if len(pieces) > 1 and all(x in p for x in pieces):
        return "quote_spliced"
    words = quote.split()
    for cut in range(1, len(words)):
        left, right = squash(" ".join(words[:cut])), squash(" ".join(words[cut:]))
        if len(left) >= 8 and len(right) >= 8 and left in p and right in p:
            return "quote_spliced"
    return "quote_not_in_passage"


_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _forms(token: str) -> set[str]:
    """Every way a number token may be read: "1,200" is 1200, "1,2" in a chemical name is 1 and 2."""
    whole = token.replace(",", "")
    forms = {token, whole}
    # "0.50" and "0.5" are the same value. A token that is not a number cannot be normalised.
    with contextlib.suppress(InvalidOperation):
        forms.add(str(Decimal(whole).normalize()))
    return forms


def numbers_missing(statement: str, passage: str) -> list[str]:
    """Numbers the statement gives that the passage gives in no form."""
    in_passage: set[str] = set()
    for token in _NUMBER.findall(unicodedata.normalize("NFKC", passage)):
        in_passage |= _forms(token)
        for part in token.split(","):
            in_passage |= _forms(part)
    missing = []
    for token in _NUMBER.findall(unicodedata.normalize("NFKC", statement)):
        if _forms(token) & in_passage:
            continue
        if "," in token and all(_forms(part) & in_passage for part in token.split(",")):
            continue
        missing.append(token)
    return missing


def punctuation_only(quote: str, passage: str) -> bool:
    """True when the quote IS in the passage once punctuation is also taken out.

    Then the script's proof is only about a bracket, comma or full stop, not about words: a
    reader would not call it a different quote. Marked, not dropped, so the count stays honest.
    """

    def bare(text: str) -> str:
        return "".join(ch for ch in squash(text) if ch.isalnum())

    return bare(quote) in bare(passage)


def script_fault(statement: str, quote: str, passage: str) -> tuple[str, str] | None:
    """(fault kind, one-line reason) when a script can prove a fault, else None."""
    kind = quote_fault(quote, passage)
    if kind == "quote_spliced":
        return kind, "the quote's parts are in the passage, but not next to each other"
    if kind == "quote_not_in_passage":
        return kind, "the quote is not in the cited passage, even ignoring case, spaces and dashes"
    missing = numbers_missing(statement, passage)
    if missing:
        return "number_not_in_passage", "number(s) in no form in the passage: " + ", ".join(missing)
    return None


# ------------------------------------------------------------------------------- the frame


def load_frame() -> list:
    """Every distinct fact of the 16 stored runs as a SupportItem, minus excluded documents."""
    import draw_support_items as dsi

    runs = dsi.read_runs(ROOT / "benchmarks" / "results", ROOT / "var" / "patentflow.sqlite3")
    frame = dsi.build_frame(runs)
    if not EXCLUDED.is_file():
        raise SystemExit("the build needs the private support exclusion file (see the docstring)")
    excluded = set(json.loads(EXCLUDED.read_text(encoding="utf-8")))
    items = [i for i in frame.items.values() if i.doc_id not in excluded]
    return items


def checkers():
    """(version 5 frozen, rules on disk). Both judge an item the way the benchmark does."""
    import compare_verifier as cv
    from checker_versions import frozen

    return frozen(5), cv.live_checker(cv.new_source())


def verdicts(item, v5, disk) -> dict:
    from checker_versions import judge

    return {
        "v5": judge(v5, item).status.value,
        f"v{disk.VERIFIER_VERSION}": judge(disk, item).status.value,
    }


def h(kind: str, item_id: str) -> str:
    return hashlib.sha256(f"{SEED}:{kind}:{item_id}".encode()).hexdigest()


def row(item, **extra) -> dict:
    """The item's own fields, copied, plus what this dataset knows about it."""
    base = {
        "item_id": item.item_id,
        "doc_id": item.doc_id,
        "passage_id": item.passage_id,
        "statement": item.statement,
        "quote": item.quote,
        "passage_text": item.passage_text,
        "produced_by": item.origin.produced_by,
        "origin": item.origin.source,
        "origin_note": item.origin.note,
    }
    base.update(extra)
    return base


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8",
    )


def expert_rows() -> list[dict]:
    from evalbench.io import read_jsonl
    from evalbench.labels import expert_only, resolve
    from evalbench.schema import SupportItem, SupportLabelRecord

    items = {i.item_id: i for i in read_jsonl(SUPPORT_DIR / "support_items.jsonl", SupportItem)}
    records = read_jsonl(SUPPORT_DIR / "labels" / "support.jsonl", SupportLabelRecord)
    out = []
    for (_, item_id), resolved in sorted(expert_only(resolve(records)).items()):
        item = items[item_id]
        if item.origin.kind != "system_output":
            continue  # constructed items were written by a person on purpose: not real mistakes
        label = str(resolved.value)
        reason = resolved.deciding.reason if resolved.deciding else None
        out.append(
            row(
                item,
                source="expert",
                truth="fault" if label in FAULT_LABELS else "correct",
                fault_kind=label if label in FAULT_LABELS else None,
                expert_label=label,
                reason=str(reason.value if hasattr(reason, "value") else reason)
                if reason
                else None,
                ai_led=item_id in AI_LED,
            )
        )
    return out


def cmd_build() -> None:
    items = load_frame()
    expert = expert_rows()
    expert_ids = {r["item_id"] for r in expert}
    script = []
    for item in items:
        if item.item_id in expert_ids:
            continue
        found = script_fault(item.statement, item.quote, item.passage_text or "")
        if found:
            script.append(
                row(
                    item,
                    source="script",
                    truth="fault",
                    fault_kind=found[0],
                    reason=found[1],
                    punctuation_only=punctuation_only(item.quote, item.passage_text or ""),
                )
            )
    write_jsonl(OUT / "expert.jsonl", expert)
    write_jsonl(OUT / "script.jsonl", script)
    # The frame is the list the draw is made from: ids and stratum only, no text.
    v5, disk = checkers()
    script_ids = {r["item_id"] for r in script}
    strata = {}
    for item in items:
        if item.item_id in expert_ids or item.item_id in script_ids:
            continue
        v = verdicts(item, v5, disk)
        strata[item.item_id] = "accepted" if set(v.values()) == {"supported"} else "held"
    (OUT / "sampling").mkdir(exist_ok=True)
    (OUT / "sampling" / "ai_reading_frame.json").write_text(
        json.dumps(
            {"seed": SEED, "frame_items": len(items), "strata": dict(sorted(strata.items()))},
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"frame {len(items)}; expert {len(expert)}; script {len(script)}; drawable {len(strata)}")


def cmd_draw() -> None:
    frame = json.loads((OUT / "sampling" / "ai_reading_frame.json").read_text(encoding="utf-8"))
    by_stratum: dict[str, list[str]] = {}
    for item_id, s in frame["strata"].items():
        by_stratum.setdefault(s, []).append(item_id)
    chosen = []
    for s in ("held", "accepted"):
        chosen += sorted(by_stratum[s], key=lambda i: h("draw", i))[:PER_STRATUM]
    chosen.sort(key=lambda i: h("order", i))
    items = {i.item_id: i for i in load_frame()}
    # What the reader sees: no verdict, no stratum.
    write_jsonl(
        OUT / "sampling" / "ai_reading_sample.jsonl",
        [
            {
                "n": n,
                "item_id": i,
                "statement": items[i].statement,
                "quote": items[i].quote,
                "passage_text": items[i].passage_text,
            }
            for n, i in enumerate(chosen, 1)
        ],
    )
    print(
        f"drew {len(chosen)}: " + ", ".join(f"{s} {len(v)}" for s, v in sorted(by_stratum.items()))
    )


def cmd_join() -> None:
    readings = [
        json.loads(x)
        for x in (OUT / "sampling" / "ai_readings.jsonl").read_text(encoding="utf-8").splitlines()
        if x.strip()
    ]
    sample = [
        json.loads(x)
        for x in (OUT / "sampling" / "ai_reading_sample.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    if sorted(r["item_id"] for r in readings) != sorted(s["item_id"] for s in sample):
        raise SystemExit("every sampled item needs exactly one reading, and nothing else")
    frame = json.loads((OUT / "sampling" / "ai_reading_frame.json").read_text(encoding="utf-8"))
    items = {i.item_id: i for i in load_frame()}
    out = []
    for r in sorted(readings, key=lambda r: h("order", r["item_id"])):
        if r["reading"] not in {"correct", "fault"} or (
            r["reading"] == "fault" and r["kind"] not in READING_KINDS
        ):
            raise SystemExit(f"{r['item_id']}: bad reading {r}")
        out.append(
            row(
                items[r["item_id"]],
                source="ai_reading",
                reader="Claude (AI)",
                truth=r["reading"],
                fault_kind=r.get("kind") if r["reading"] == "fault" else None,
                reason=r["reason"],
                stratum=frame["strata"][r["item_id"]],
            )
        )
    write_jsonl(OUT / "ai_reading.jsonl", out)
    print(f"joined {len(out)} readings")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["build", "draw", "join"])
    args = ap.parse_args(argv)
    {"build": cmd_build, "draw": cmd_draw, "join": cmd_join}[args.command]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
