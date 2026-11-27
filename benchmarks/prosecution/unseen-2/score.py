"""Score the claim parser once on unseen set 2 (RULE.md). Counted by script; also writes the
side-by-side text for the 5 items drawn for the AI reading.

    .venv/bin/python benchmarks/prosecution/unseen-2/score.py
"""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "src"))

from patentflow.prosecution.fetch import xml_from_archive  # noqa: E402
from patentflow.prosecution.parse import parse_wrapper_xml  # noqa: E402

SEED = 20261127
# Status words of 37 CFR 1.121(c). Matching is on whole phrases after lower-casing, so
# "Currently Amended" and "Previously Presented" count and "Amendedd" does not.
STATUS_PHRASES = (
    "currently amended",
    "previously presented",
    "original",
    "canceled",
    "cancelled",
    "withdrawn",
    "new",
    "not entered",
)
NOTE = " as amended by this paper."


def local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def status_ok(text: str) -> bool:
    """True when the status text is made only of USPTO status words (and joining marks)."""
    rest = re.sub(r"[()\[\]\-,;:./]", " ", text.lower())
    for p in sorted(STATUS_PHRASES, key=len, reverse=True):
        rest = rest.replace(p, " ")
    return bool(text.strip()) and not rest.strip()


def numbers(raw: str) -> list[int]:
    """'5' -> [5]; '5-7' or '5 - 7' -> [5, 6, 7]; anything else -> [] (counted as unreadable)."""
    m = re.fullmatch(r"\s*(\d+)\s*\.?\s*(?:(?:-|–|to|through)\s*(\d+)\s*\.?)?\s*", raw)
    if not m:
        return []
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    return list(range(a, b + 1)) if b >= a else []


def markup(el: ET.Element, mode: str = "keep"):
    """The claim text with its marks, written independently of parse.py: [+inserted+] [-deleted-]."""
    out = [(mode, el.text or "")]
    for ch in el:
        name = local(ch.tag)
        out += markup(ch, {"Ins": "ins", "Del": "del"}.get(name, mode))
        out.append((mode, ch.tail or ""))
    return out


def render(pieces) -> str:
    s = ""
    for mode, t in pieces:
        if mode == "ins":
            s += f"[+{t}+]"
        elif mode == "del":
            s += f"[-{t}-]"
        else:
            s += t
    return clean(s.replace("+][+", "").replace("-][-", ""))


def score_one(app: dict) -> dict:
    n = app["application"]
    doc_id = "".join(c for c in app["amendment_document"] if c.isalnum())
    path = ROOT / "var/cache/file_wrapper" / n / f"{doc_id}.CLM.tar"
    r = {"application": n, "area": app["area"], "problems": []}
    try:
        xml = xml_from_archive(path.read_bytes())
        root = ET.fromstring(xml)
        passages = parse_wrapper_xml(xml, f"APP{n}-CLM", "claims")
        r["parsed"] = True
    except Exception as e:
        r.update(parsed=False, error=f"{type(e).__name__}: {e}")
        return r
    by_key = {p.passage_id.split(":claim", 1)[1]: p.text for p in passages}
    claims = [c for c in root.iter() if local(c.tag) == "Claim"]
    r["claims_in_xml"] = len(claims)
    r["passages"] = len(passages)
    seen: list[int] = []
    rows = []
    for c in claims:
        num_el = [d for d in c.iter() if local(d.tag) == "ClaimNumber"]
        raw_num = clean("".join(num_el[0].itertext())) if num_el else ""
        nums = numbers(raw_num)
        if not nums:
            r["problems"].append(("claim number unreadable", raw_num or "(none)"))
        seen += nums
        status = clean(
            " ".join(
                "".join(s.itertext()) for s in c.iter() if local(s.tag) == "ClaimStatusCategory"
            )
        )
        texts = [t for t in c if local(t.tag) == "ClaimText"]
        pieces = [p for t in texts for p in markup(t)]
        ins = [clean(t) for m, t in pieces if m == "ins" and clean(t)]
        dele = [clean(t) for m, t in pieces if m == "del" and clean(t)]
        text = by_key.get(raw_num)
        row = {
            "number": raw_num,
            "status": status,
            "status_ok": status_ok(status),
            "ins": len(ins),
            "del": len(dele),
            "kept": text is not None,
            "depends": any(local(d.tag) == "ClaimReference" for t in texts for d in t.iter()),
            "markup": render(pieces),
            "parsed": text,
        }
        if not row["status_ok"]:
            r["problems"].append(("status words not found", f"claim {raw_num}: {status!r}"))
        if (ins or dele) and not (text and NOTE in text):
            r["problems"].append(("markup but no amendment note", f"claim {raw_num}"))
        if "amended" in status.lower() and not (ins or dele):
            r["problems"].append(("status amended but no markup", f"claim {raw_num}: {status!r}"))
        if text and NOTE in text:
            note = text.split(NOTE, 1)[1].lower()
            missing = [w for w in ins + dele if w.strip(" ,;:.").lower() not in note]
            if missing:
                r["problems"].append(
                    ("marked piece missing from note", f"claim {raw_num}: {missing[0]!r}")
                )
        rows.append(row)
    r["claims"] = rows
    r["status_found"] = sum(x["status_ok"] for x in rows)
    r["with_markup"] = sum(1 for x in rows if x["ins"] or x["del"])
    r["noted"] = sum(1 for x in rows if x["parsed"] and NOTE in x["parsed"])
    r["max_number"] = max(seen) if seen else 0
    dup = sorted({x for x in seen if seen.count(x) > 1})
    gaps = sorted(set(range(1, r["max_number"] + 1)) - set(seen))
    r["continuous"] = bool(seen) and not dup and not gaps
    if dup or gaps:
        r["problems"].append(
            ("claim numbers not continuous", f"repeats {dup[:5]}, gaps {gaps[:5]}")
        )
    return r


def main() -> int:
    apps = json.loads((HERE / "applications.json").read_text())
    results = [score_one(a) for a in apps]
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results/scores.json").write_text(
        json.dumps(results, indent=1, ensure_ascii=False) + "\n"
    )
    scored = [r["application"] for r in results if r.get("parsed")]
    drawn = sorted(random.Random(SEED).sample(scored, 5))
    (HERE / "results/reading_draw.json").write_text(
        json.dumps({"seed": SEED, "drawn": drawn}) + "\n"
    )
    for r in results:
        if r["application"] not in drawn:
            continue
        lines = []
        for c in r["claims"]:
            lines += [
                f"## claim {c['number']} | status {c['status']!r} | ins {c['ins']} del {c['del']}",
                "XML  : " + c["markup"],
                "PARSE: " + (c["parsed"] or "(no passage)"),
                "",
            ]
        (HERE / f"results/reading_{r['application']}.txt").write_text("\n".join(lines))
    total = lambda k: sum(r.get(k, 0) for r in results)  # noqa: E731
    print(
        f"applications {len(results)}; parsed without error {sum(bool(r.get('parsed')) for r in results)}"
    )
    print(
        f"claims in xml {total('claims_in_xml')}; passages kept {total('passages')}; "
        f"status words found {total('status_found')}; claims with markup {total('with_markup')}; "
        f"amendment notes {total('noted')}; numbers continuous {sum(bool(r.get('continuous')) for r in results)}"
    )
    kinds: dict[str, list] = {}
    for r in results:
        for k, ex in r["problems"]:
            kinds.setdefault(k, []).append((r["application"], ex))
    for k, v in kinds.items():
        print(f"{k}: {len(v)} in {len({a for a, _ in v})} applications; e.g. {v[0]}")
    for r in results:
        print(
            r["application"],
            r["area"],
            r.get("claims_in_xml"),
            r.get("passages"),
            r.get("status_found"),
            r.get("with_markup"),
            r.get("noted"),
            r.get("continuous"),
            len(r["problems"]),
        )
    print("drawn for reading:", drawn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
