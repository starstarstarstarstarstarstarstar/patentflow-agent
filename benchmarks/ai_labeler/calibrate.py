"""GATE-V3 calibration: the AI labeller (claude -p --model opus) against the owner's 222 labels.

    .venv/bin/python benchmarks/ai_labeler/calibrate.py          # label (resumes), then score once
Writes benchmarks/ai_labeler/calibration_labels.jsonl (raw AI answers) and calibration.json (THE result;
a later scoring is appended to calibration_attempts.jsonl and never replaces it).
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))
OUT = HERE / "calibration_labels.jsonl"
RESULT = HERE / "calibration.json"
SETS = ["datasets/patent-chem-v1", "datasets/patent-gate-v1"]
MODEL = "opus"
BATCH = 10


def _v7_ai_label():
    spec = importlib.util.spec_from_file_location(
        "ai_label_v7", ROOT / "benchmarks/verifier_v7/ai_label.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def owner_labels(ds: Path) -> dict[str, str]:
    recs = [
        json.loads(x) for x in (ds / "labels/support.jsonl").read_text().splitlines() if x.strip()
    ]
    recs = [r for r in recs if r["labeler_kind"] == "expert"]
    gone = {r["supersedes"] for r in recs if r.get("supersedes")}
    final = {}
    for r in recs:
        if r["record_id"] not in gone:
            final[r["item_id"]] = r["label"]
    return final


def calibration_items() -> list[dict]:
    led = set(
        json.loads((ROOT / "docs/evalbench/label-log-facts.json").read_text())["ai_led_items"]
    )
    out = []
    for rel in SETS:
        ds = ROOT / rel
        labels = owner_labels(ds)
        for line in (ds / "support_items.jsonl").read_text().splitlines():
            it = json.loads(line)
            if it["item_id"] in labels and it["item_id"] not in led:
                it["_owner"] = labels[it["item_id"]]
                it["_set"] = rel
                out.append(it)
    return out


def ask(batch, guide, mod):
    # ai_label.ask with the model fixed by GATE-V3 (opus); same prompt and parsing.
    orig = subprocess.run

    def run(cmd, **kw):
        cmd = [MODEL if (i > 0 and cmd[i - 1] == "--model") else c for i, c in enumerate(cmd)]
        return orig(cmd, **kw)

    mod.subprocess.run = run
    rows = mod.ask(batch, guide)
    for r in rows:
        r["labeler_id"] = f"claude-{MODEL} (claude CLI)"
    return rows


def label(items):
    mod = _v7_ai_label()
    guide = (ROOT / "datasets/patent-gate-v1/GUIDE.md").read_text()
    done = set()
    if OUT.is_file():
        done = {json.loads(x)["item_id"] for x in OUT.read_text().splitlines() if x.strip()}
    todo = [i for i in items if i["item_id"] not in done]
    batches = [todo[i : i + BATCH] for i in range(0, len(todo), BATCH)]
    print(f"items {len(items)}; done {len(done)}; batches {len(batches)}", flush=True)

    def safe(b):
        try:
            return ask(b, guide, mod)
        except Exception as e:  # reported, not retried by hand (GATE-V3 section 1)
            print(f"BATCH FAILED {b[0]['item_id']}: {e}", flush=True)
            return []

    with ThreadPoolExecutor(4) as pool:
        for rows in pool.map(safe, batches):
            with OUT.open("a") as fh:
                for x in rows:
                    fh.write(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n")
            print(f"+{len(rows)}", flush=True)


def wilson(k, n):
    from evalbench.metrics import wilson_interval

    return [k, n, *wilson_interval(k, n)] if n else [k, n, None, None]


def kappa(pairs):
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    pa = sum(a for a, _ in pairs) / n
    pb = sum(b for _, b in pairs) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return (po - pe) / (1 - pe) if pe < 1 else None


def score(items):
    from checker_versions import frozen, judge

    from evalbench.schema import SupportItem

    ai = {}
    for x in OUT.read_text().splitlines():
        if x.strip():
            r = json.loads(x)
            ai.setdefault(r["item_id"], r["label"])  # first answer kept
    v7 = frozen(7)
    rows = []
    for it in items:
        if it["item_id"] not in ai:
            continue
        clean = {k: v for k, v in it.items() if not k.startswith("_")}
        rel = judge(v7, SupportItem.model_validate(clean)).status.value == "supported"
        rows.append((it["_owner"] != "supported", ai[it["item_id"]] != "supported", rel))
    pairs = [(o, a) for o, a, _ in rows]
    wrong = [a for o, a, _ in rows if o]
    hard_wrong = [a for o, a, r in rows if o and r]
    hard_right = [not a for o, a, r in rows if not o and r]
    k = kappa(pairs)
    sens = wilson(sum(wrong), len(wrong))
    hw = wilson(sum(hard_wrong), len(hard_wrong))
    hr = wilson(sum(hard_right), len(hard_right))
    bar = {
        "kappa>=0.70": k is not None and k >= 0.70,
        "sensitivity>=0.85": bool(sens[1]) and sens[0] / sens[1] >= 0.85,
        "hard wrong>=2/3": bool(hw[1]) and hw[0] / hw[1] >= 2 / 3,
        "hard correct>=0.90": bool(hr[1]) and hr[0] / hr[1] >= 0.90,
    }
    return {
        "rule": "docs/evalbench/GATE-V3.md",
        "labeller": f"claude -p --model {MODEL}",
        "calibration_items": len(items),
        "labelled": len(rows),
        "missing": len(items) - len(rows),
        "kappa": k,
        "agreement": sum(a == b for a, b in pairs) / len(pairs),
        "sensitivity [k,n,lo,hi]": sens,
        "specificity [k,n,lo,hi]": wilson(
            sum(not a for o, a, _ in rows if not o), sum(not o for o, _, _ in rows)
        ),
        "hard wrong caught [k,n,lo,hi]": hw,
        "hard correct passed [k,n,lo,hi]": hr,
        "bar": bar,
        "verdict": "LABELLER ACCEPTED" if all(bar.values()) else "LABELLER REJECTED",
    }


def main():
    items = calibration_items()
    label(items)
    res = score(items)
    print(json.dumps(res, indent=1))
    if RESULT.is_file():
        with (HERE / "calibration_attempts.jsonl").open("a") as fh:
            fh.write(json.dumps(res) + "\n")
        print("attempt logged; calibration.json (attempt 1) unchanged")
    else:
        RESULT.write_text(json.dumps(res, indent=1) + "\n")


if __name__ == "__main__":
    main()
