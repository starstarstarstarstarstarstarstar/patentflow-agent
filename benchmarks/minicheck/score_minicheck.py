"""Score MiniCheck next to checker v7 and v8 on the owner's gate-1 labels (no new labels).

    PYTHONPATH=src .venv/bin/python benchmarks/minicheck/score_minicheck.py

Same arithmetic as gate 1 (`evalbench.gate.score`, GATE-V1 section 5): M_s comes from running each
checker on the whole 1,144-fact test pool, r_s and U_s from the 125 usable owner labels. v7 and v8
are recomputed here and must reproduce the README rows, or the script stops.

A MiniCheck fact is "released" when its support probability is >= the threshold. Two thresholds per
model: 0.5 (MiniCheck's default) and the strictest one whose weighted true-fact release reaches
v8's; the second is TUNED ON THE TEST LABELS and is reported as such. The scores were made by
`run_minicheck.py` (its own venv); this file never reads `rules.py` except through the frozen and
live checkers `evalbench` already uses, and writes nothing under `datasets/`.
"""

from __future__ import annotations

import json
from pathlib import Path

from evalbench.adapters.gate_checkers import checkers_v2
from evalbench.gate import load_and_check, load_pool, score

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "benchmarks" / "minicheck"
DATASET = ROOT / "datasets" / "patent-gate-v1"
MODELS = {
    "Bespoke-MiniCheck-7B": HERE / "scores_bespoke-7b.jsonl",
    "MiniCheck-Flan-T5-Large": HERE / "scores_flan-t5-large.jsonl",
}
EXPECTED = {"v7": (0.060, 0.129, 0.953), "v8": (0.000, 0.043, 0.953)}  # README table


def load_probs(path: Path) -> dict[str, float]:
    return {r["item_id"]: r["prob"] for r in map(json.loads, path.read_text().splitlines())}


def by_threshold(probs: dict[str, float], t: float):
    return lambda item: probs[item.item_id] >= t


def summary(r: dict) -> dict:
    u = r["unweighted"]
    return {
        "wrong_pass": r["wrong_pass_rate"],
        "upper": r["wrong_pass_upper"],
        "true_release": r["true_release"]["rate"],
        "released": u["released"],
        "wrong_released": u["wrong_released"],
        "correct": u["correct"],
        "correct_released": u["correct_released"],
        "correct_held_back": u["correct"] - u["correct_released"],
        "pool_released": {s: p["M"] for s, p in r["per_stratum"].items()},
        "verdict": r["verdict"],
    }


def main() -> None:
    checked = load_and_check(DATASET, is_ancestor=lambda _: True)
    pool = load_pool()
    base = score(checked, checkers_v2(), pool)
    rows = {n: summary(r) for n, r in base.items()}
    for n, (w, u, t) in EXPECTED.items():
        got = (round(rows[n]["wrong_pass"], 3), round(rows[n]["upper"], 3))
        got += (round(rows[n]["true_release"], 3),)
        if got != (w, u, t):
            raise SystemExit(f"sanity check failed: {n} gives {got}, README says {(w, u, t)}")
    v8_release = rows["v8"]["true_release"]

    kept = [i for i in checked["items"] if i not in checked["ai_led"]]
    v7 = checkers_v2()["v7"]
    known_wrong = sorted(
        i for i in kept if checked["labels"][i] != "supported" and v7(checked["items"][i])
    )
    assert len(known_wrong) == 6, known_wrong

    out = {"sanity": "v7 and v8 rows reproduce the README", "rows": {}, "known_wrong": {}}
    out["rows"] = {n: {"threshold": None, "tuned_on_test": False, **rows[n]} for n in rows}
    for model, path in MODELS.items():
        probs = load_probs(path)
        missing = [i for _, it in pool for i in [it.item_id] if i not in probs]
        if missing:
            raise SystemExit(f"{model}: {len(missing)} pool facts have no score")
        r05 = summary(score(checked, {"m": by_threshold(probs, 0.5)}, pool)["m"])
        out["rows"][f"{model} @0.5"] = {"threshold": 0.5, "tuned_on_test": False, **r05}

        # strictest threshold (over the observed probabilities) still reaching v8's true release
        best = None
        for t in sorted({probs[i] for i in kept}, reverse=True):
            r = summary(score(checked, {"m": by_threshold(probs, t)}, pool)["m"])
            if r["true_release"] is not None and r["true_release"] >= v8_release - 1e-12:
                best = (t, r)
                break
        if best:
            t, r = best
            out["rows"][f"{model} @{t:.4f} (tuned on test)"] = {
                "threshold": t,
                "tuned_on_test": True,
                **r,
            }
        out["known_wrong"][model] = {
            i: {"prob": round(probs[i], 4), "released_at_0.5": probs[i] >= 0.5} for i in known_wrong
        }
    meta = {}
    for model, path in MODELS.items():
        m = path.with_suffix(".meta.json")
        meta[model] = json.loads(m.read_text()) if m.is_file() else None
    out["runs"] = meta
    (HERE / "results.json").write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")

    def pct(x):
        return "n/a" if x is None else f"{100 * x:.1f}%"

    print(
        f"{'checker':52} {'wrong-pass':>10} {'upper':>7} {'true rel':>8}  released(wrong)  "
        f"correct held back  pool released A/B"
    )
    for n, r in out["rows"].items():
        print(
            f"{n:52} {pct(r['wrong_pass']):>10} {pct(r['upper']):>7} {pct(r['true_release']):>8}  "
            f"{r['released']:>4} ({r['wrong_released']})        {r['correct_held_back']:>3} of "
            f"{r['correct']}        {r['pool_released']['A']}/{r['pool_released']['B']}"
        )
    for model, kw in out["known_wrong"].items():
        n = sum(v["released_at_0.5"] for v in kw.values())
        print(f"{model}: releases {n} of the 6 known-wrong facts at 0.5:", kw)


if __name__ == "__main__":
    main()
