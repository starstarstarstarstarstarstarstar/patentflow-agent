"""The summary-sentence check on the 16 runs of benchmark rerun 2, and planted faults.

    .venv/bin/python benchmarks/sentence_check/controls.py [--list]

Part 1 (real sentences, no labels): how many stored summary sentences the check would withhold, by
reason. Withheld is not wrong: nobody has labelled these sentences.
Part 2 (constructed): each sentence the check passes gets ONE planted fault of each kind it can carry
(a number changed, a unit exchanged, a negation added, a name's letters reordered). Every one must be withheld.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
RESULTS = ROOT / "benchmarks" / "retrieval_round2" / "results_rerun2"
UNIT_SWAP = [
    ("°C", "K"),
    ("nm", "μm"),
    ("wt%", "mol%"),
    ("MPa", "GPa"),
    ("mAh/g", "mAh/cm2"),
    ("hours", "minutes"),
]


def plants(text: str) -> dict[str, str]:
    out = {}
    m = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])", text)
    if m:
        n = m.group(1)
        new = str(int(n) + 7) if n.isdigit() else n + "9"
        out["number"] = text[: m.start(1)] + new + text[m.end(1) :]
    for a, b in UNIT_SWAP:
        if a in text:
            out["unit"] = text.replace(a, b, 1)
            break
    m = re.search(r"\b(is|are|was|were|can be)\b", text)
    if m and not re.search(r"\b(not|no|without)\b", text):
        out["negation"] = text[: m.end()] + " not" + text[m.end() :]
    m = re.search(r"\b([A-Za-z]*[A-Z][A-Za-z]*[A-Z][A-Za-z]*)\b", text)
    if m and len(m.group(1)) >= 3:
        w = m.group(1)
        new = w[0] + w[1:][::-1]  # letters after the first reversed: PVDF -> PFDV
        if new.casefold() != w.casefold():
            out["name"] = text[: m.start(1)] + new + text[m.end(1) :]
    return out


def main() -> None:
    from patentflow.cli import _service
    from prooflayer.verify.rules import numbers
    from prooflayer.verify.sentences import check_sentence

    store = _service().store
    total, withheld, reasons = 0, 0, Counter()
    planted, caught, unit_pairs, number_miss = Counter(), Counter(), Counter(), Counter()
    listing = []

    def count_ok(n: str, text: str) -> bool:
        return n.isdigit() and int(n) <= 100 and f"{n} publication" in text

    for i in range(1, 17):
        run = store.get(json.loads((RESULTS / f"Q{i:02d}.json").read_text())["run_id"])
        facts = {f.fact_id: f for f in run.facts}
        for t in run.synthesis.themes if run.synthesis else []:
            for s in t.summary:
                cited = [facts[x] for x in s.fact_ids if x in facts]
                quotes = [f.quote for f in cited]
                # The caller vouches for the publication numbers and fact ids it cites.
                names = {f.publication_number for f in cited} | set(s.fact_ids)
                r = check_sentence(s.text, quotes, allowed_names=names, number_ok=count_ok)
                total += 1
                if not r.passed:
                    withheld += 1
                    reasons.update(x.split(":")[0] for x in r.reasons)
                    listing.append((f"Q{i:02d}", s.text, r.reasons))
                    continue
                for kind, bad in plants(s.text).items():
                    planted[kind] += 1
                    hit = not check_sentence(
                        bad, quotes, allowed_names=names, number_ok=count_ok
                    ).passed
                    caught[kind] += hit
                    if kind == "number" and not hit:
                        new = [n for n in numbers(bad) if n not in numbers(s.text)]
                        q_nums = set(numbers("\n".join(quotes)))
                        number_miss[
                            "new number already in a cited quote"
                            if new and all(n in q_nums for n in new)
                            else "new number also elsewhere in the sentence"
                            if not new
                            else "other"
                        ] += 1
                    if kind == "unit":
                        pair = next(f"{a}->{b}" for a, b in UNIT_SWAP if a in s.text)
                        unit_pairs[pair, hit] += 1
    print(
        f"real summary sentences {total}; withheld {withheld} ({withheld / max(total, 1):.0%}); passed {total - withheld}"
    )
    for k, n in reasons.most_common():
        print(f"  {k}: {n}")
    print("planted faults withheld (one per kind per passing sentence):")
    for k in ("number", "unit", "negation", "name"):
        print(f"  {k:9} {caught[k]} of {planted[k]}")
    print("  number misses: " + (", ".join(f"{k} {v}" for k, v in number_miss.items()) or "none"))
    print(
        "  unit swaps, caught / planted: "
        + ", ".join(
            f"{p} {unit_pairs[p, True]}/{unit_pairs[p, True] + unit_pairs[p, False]}"
            for p in dict.fromkeys(k for k, _ in unit_pairs)
        )
    )
    if "--list" in sys.argv:
        for q, text, rs in listing:
            print(q, "|", text, "|", "; ".join(rs))


if __name__ == "__main__":
    main()
