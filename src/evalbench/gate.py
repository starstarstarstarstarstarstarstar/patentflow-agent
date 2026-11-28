"""Gates 1 and 2: score the fact checker once against the owner's blind labels.

The rules are `docs/evalbench/GATE-V1.md` and `GATE-V2.md`, each committed before its sample was
drawn. This module only carries them out; nothing here may loosen them. The lock file says which
gate it is (`gate_version`, absent = 1), which checker is scored and which rules file it locked.

    evalbench gate                                     # gate 1: versions 5, 6, 7 (7 from its frozen copy)
    evalbench gate --dataset datasets/patent-gate-v2   # gate 2: versions 7 and 8; verdict on 8

Refuses (and scores nothing) when:
- the lock file has no rules hash, or the locked rules file has another hash (gate 1: the frozen
  copy of version 7, byte-identical to the file it locked; gate 2: `src/prooflayer/verify/rules.py`);
- the commit of the rule (`rule_commit`) is not an ancestor of HEAD;
- the item file's hash differs from the lock, or the test pool differs from the locked sizes;
- a label record is an AI label, or names an item outside the 150;
- an item of the 150 has no usable expert label (none yet, or first and retest disagree).

Labels whose item is listed in `labels/ai_led.json` (the owner asked an AI before answering) are
left out of every figure and counted separately (GATE-V1 section 2, GATE-V2 section 1).

Every scoring is appended to `gate_ledger.jsonl`. Attempt 1 is THE result; later attempts are
printed with their number and never replace it (section 7).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.labels import LabelStatus, resolve
from evalbench.metrics import wilson_interval
from evalbench.schema import LabelerKind, SupportItem, SupportLabelRecord

LIMIT = 0.02
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GATE_DATASET = ROOT / "datasets" / "patent-gate-v1"
RULES_FILE = ROOT / "src" / "prooflayer" / "verify" / "rules.py"
FROZEN_V7 = ROOT / "benchmarks" / "evalbench" / "frozen" / "rules_v7.py"
TEST_POOL = ROOT / "benchmarks" / "verifier_v7" / "test_pool.jsonl"
LIMITS_V2 = (
    "One labeller (the owner), 150 facts of 16 materials and chemistry questions over applications "
    "published February to April 2025; no second expert, so no agreement figure exists; summary "
    "sentences, retrieval and relevance are not measured by this gate."
)
LIMITS = (
    "One labeller (the owner), 150 facts of 2024 materials and chemistry applications, split by "
    "document; no second expert, so no agreement figure exists; summary sentences, retrieval and "
    "relevance are not measured by this gate."
)


class GateRefused(ValueError):
    """The gate will not score. The message says why, in one sentence."""


# ------------------------------------------------------------------------------- arithmetic


@dataclass(frozen=True)
class Labelled:
    """One labelled sample fact, as one checker saw it."""

    stratum: str
    released: bool  # the checker's verdict is `supported`
    correct: bool  # the owner's label is `supported`


def _upper(k: int, n: int) -> float | None:
    w = wilson_interval(k, n)
    return None if w is None else w[1]


def weighted(
    released_in_pool: Mapping[str, int], pool_sizes: Mapping[str, int], sample: Sequence[Labelled]
) -> dict:
    """GATE-V1 section 5, for one checker.

    `released_in_pool[s]` = M_s (test-pool facts of stratum s the checker releases);
    `pool_sizes[s]` = test-pool facts of stratum s.
    """
    strata = sorted(pool_sizes)
    per: dict[str, dict] = {}
    for s in strata:
        items = [x for x in sample if x.stratum == s]
        rel = [x for x in items if x.released]
        wrong = sum(not x.correct for x in rel)
        correct = [x for x in items if x.correct]
        t = sum(x.released for x in correct)
        per[s] = {
            "M": released_in_pool.get(s, 0),
            "labelled": len(items),
            "released": len(rel),
            "wrong_released": wrong,
            "r": wrong / len(rel) if rel else None,
            "U": _upper(wrong, len(rel)),
            "correct": len(correct),
            "correct_released": t,
            "release": t / len(correct) if correct else None,
            "release_interval": wilson_interval(t, len(correct)),
        }

    m_total = sum(p["M"] for p in per.values())
    used = [p for p in per.values() if p["M"] > 0]
    if m_total == 0 or any(p["r"] is None for p in used):
        rate = upper = None  # a stratum the checker releases from has no released sample fact
    else:
        rate = sum(p["M"] * p["r"] for p in used) / m_total
        upper = sum(p["M"] * p["U"] for p in used) / m_total

    w = {
        s: pool_sizes[s] * (per[s]["correct"] / per[s]["labelled"]) if per[s]["labelled"] else 0.0
        for s in strata
    }
    wsum = sum(w[s] for s in strata if per[s]["release"] is not None)
    if wsum:
        release = (
            sum(w[s] * per[s]["release"] for s in strata if per[s]["release"] is not None) / wsum
        )
        lo = (
            sum(
                w[s] * per[s]["release_interval"][0]
                for s in strata
                if per[s]["release"] is not None
            )
            / wsum
        )
        hi = (
            sum(
                w[s] * per[s]["release_interval"][1]
                for s in strata
                if per[s]["release"] is not None
            )
            / wsum
        )
        release_block = {"rate": release, "interval": (lo, hi)}
    else:
        release_block = {"rate": None, "interval": None}

    released = [x for x in sample if x.released]
    return {
        "per_stratum": per,
        "wrong_pass_rate": rate,
        "wrong_pass_upper": upper,
        "true_release": release_block,
        "unweighted": {
            "released": len(released),
            "wrong_released": sum(not x.correct for x in released),
            "correct": sum(x.correct for x in sample),
            "correct_released": sum(x.correct and x.released for x in sample),
        },
        "verdict": verdict(rate, upper),
    }


def verdict(rate: float | None, upper: float | None) -> str:
    """GATE-V1 section 6."""
    if rate is None or upper is None:
        return "NO VERDICT (a stratum the checker releases from has no released labelled fact)"
    if rate > LIMIT:
        return "FAIL"
    if upper >= LIMIT:
        return "PASS (PROVISIONAL)"
    return "PASS"


# ------------------------------------------------------------------------------- refusals


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_is_ancestor(commit: str, repo: Path = ROOT) -> bool:
    r = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", commit, "HEAD"], capture_output=True
    )
    return r.returncode == 0


def git_head(repo: Path = ROOT) -> str:
    r = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    )
    return r.stdout.strip() or "unknown"


def gate_version(lock: Mapping) -> int:
    return int(lock.get("gate_version", 1))


def scored_name(lock: Mapping) -> str:
    """The checker the verdict is on: `v7` for gate 1, the lock's `scored` for later gates."""
    return lock.get("scored", "v7")


def locked_rules_file(lock: Mapping) -> Path:
    """Gate 1 locked version 7; since version 8 it lives in its frozen copy (same bytes)."""
    return FROZEN_V7 if gate_version(lock) == 1 else RULES_FILE


def locked_hash(lock: Mapping) -> str | None:
    return lock.get("rules_sha256") if gate_version(lock) >= 2 else lock.get("rules_v7_sha256")


def pool_sizes_of(lock: Mapping) -> dict:
    return lock["test_pool_sizes"] if gate_version(lock) >= 2 else lock["test_pool_sizes_v6"]


def load_and_check(
    dataset: Path,
    *,
    rules_file: Path | None = None,
    is_ancestor: Callable[[str], bool] = git_is_ancestor,
) -> dict:
    """Every refusal of the module docstring. Returns what scoring needs."""
    lock_path = dataset / "sampling" / "gate_lock.json"
    lock = json.loads(lock_path.read_text())
    name = scored_name(lock)
    rules_file = rules_file or locked_rules_file(lock)
    if not locked_hash(lock):
        raise GateRefused(f"the lock file has no {name} rules hash: lock the checker first")
    if sha256_file(rules_file) != locked_hash(lock):
        raise GateRefused(f"{rules_file.name} is not the locked {name} file (hash differs)")
    if not is_ancestor(lock["rule_commit"]):
        raise GateRefused(f"the rule's commit {lock['rule_commit']} is not an ancestor of HEAD")
    items_text = (dataset / "support_items.jsonl").read_text()
    if hashlib.sha256(items_text.encode("utf-8")).hexdigest() != lock["items_sha256"]:
        raise GateRefused("support_items.jsonl differs from the locked sample")
    items = {i.item_id: i for i in read_jsonl(dataset / "support_items.jsonl", SupportItem)}
    if sorted(items) != sorted(lock["item_ids"]):
        raise GateRefused(f"the items are not the locked {len(lock['item_ids'])}")
    strata = json.loads((dataset / "sampling" / "gate_strata.json").read_text())

    labels_path = dataset / "labels" / "support.jsonl"
    if not labels_path.is_file():
        raise GateRefused("no label file yet: nothing to score")
    records = read_jsonl(labels_path, SupportLabelRecord)
    ai = [r.record_id for r in records if r.labeler_kind is LabelerKind.ai]
    if ai:
        raise GateRefused(f"{len(ai)} AI label record(s) in the label file; AI labels never count")
    outside = sorted({r.item_id for r in records} - set(items))
    if outside:
        raise GateRefused(f"labels for items outside the locked 150: {', '.join(outside[:5])}")
    resolved = {t[1]: r for t, r in resolve(records).items()}
    disputed = sorted(i for i, r in resolved.items() if r.status is LabelStatus.expert_disputed)
    if disputed:
        raise GateRefused(
            f"{len(disputed)} item(s) disputed (first and retest differ), adjudicate "
            f"first: {', '.join(disputed[:5])}"
        )
    missing = sorted(set(items) - set(resolved))
    if missing:
        raise GateRefused(f"{len(missing)} of {len(items)} items have no expert label yet")

    ai_led_path = dataset / "labels" / "ai_led.json"
    ai_led = set(json.loads(ai_led_path.read_text())) if ai_led_path.is_file() else set()
    return {
        "lock": lock,
        "items": items,
        "strata": strata,
        "labels": {i: str(r.value) for i, r in resolved.items()},
        "ai_led": ai_led,
        "corrections": sum(r.supersedes is not None for r in records),
        "labels_sha256": sha256_file(labels_path),
    }


# ------------------------------------------------------------------------------- scoring


def default_checkers(lock: Mapping | None = None) -> dict[str, Callable[[SupportItem], bool]]:
    """Gate 1: versions 5, 6 and 7 from frozen copies. Gate 2: frozen 7 and the live rules (8)."""
    from evalbench.adapters.gate_checkers import checkers, checkers_v2  # noqa: PLC0415

    return checkers_v2() if lock is not None and gate_version(lock) >= 2 else checkers()


def pool_path(lock: Mapping) -> Path:
    return ROOT / lock["test_pool"] if gate_version(lock) >= 2 else TEST_POOL


def load_pool(path: Path = TEST_POOL) -> list[tuple[str, SupportItem]]:
    out = []
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            stratum = row.pop("stratum")
            out.append((stratum, SupportItem.model_validate(row)))
    return out


def score(
    checked: dict,
    checkers: Mapping[str, Callable[[SupportItem], bool]],
    pool: Sequence[tuple[str, SupportItem]],
) -> dict:
    sizes = pool_sizes_of(checked["lock"])
    have = {s: sum(1 for st, _ in pool if st == s) for s in sizes}
    if have != sizes:
        raise GateRefused(f"the test pool has {have}, the lock says {sizes}")
    kept = [i for i in checked["items"] if i not in checked["ai_led"]]
    out = {}
    for name, released in checkers.items():
        m = {s: 0 for s in sizes}
        for s, item in pool:
            m[s] += released(item)
        sample = [
            Labelled(
                checked["strata"][i],
                released(checked["items"][i]),
                checked["labels"][i] == "supported",
            )
            for i in kept
        ]
        out[name] = weighted(m, sizes, sample)
    return out


def append_ledger(dataset: Path, entry: dict) -> int:
    """Append one scoring; return its attempt number (1 = THE result)."""
    path = dataset / "gate_ledger.jsonl"
    n = sum(1 for line in path.read_text().splitlines() if line.strip()) if path.is_file() else 0
    entry = {"attempt": n + 1, **entry}
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True, default=list) + "\n")
    return n + 1


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


def held_back_by_new_rule(checked: dict) -> dict | None:
    """Gate 2 only: what the new rule stopped, unweighted (GATE-V2 section 5)."""
    if gate_version(checked["lock"]) < 2:
        return None
    x = [i for i in checked["items"] if checked["strata"][i] == "X" and i not in checked["ai_led"]]
    wrong = sum(checked["labels"][i] != "supported" for i in x)
    return {"labelled": len(x), "wrong": wrong, "correct": len(x) - wrong}


def render(result: dict, attempt: int, checked: dict) -> str:
    lock = checked["lock"]
    name = scored_name(lock)
    lines = [
        f"Gate version {gate_version(lock)} ({lock['rule']}, rule commit {lock['rule_commit']})",
        f"Attempt {attempt}"
        + (
            " - THE result"
            if attempt == 1
            else " - attempt 1 stays THE result; this one does not replace it"
        ),
        f"Labels: {len(checked['items']) - len(checked['ai_led'] & set(checked['items']))} scored, "
        f"{len(checked['ai_led'] & set(checked['items']))} AI-led left out, "
        f"{checked['corrections']} correction(s) in the label file",
        "",
        f"{'':4} {'wrong-pass':>11} {'upper 95%':>10} {'released (wrong)':>17} "
        f"{'true-fact release':>18}  verdict",
    ]
    for name, r in result.items():
        u = r["unweighted"]
        tr = r["true_release"]
        lines.append(
            f"{name:4} {_pct(r['wrong_pass_rate']):>11} {_pct(r['wrong_pass_upper']):>10} "
            f"{u['released']:>8} ({u['wrong_released']:>3})    "
            f"{_pct(tr['rate']):>7} of {u['correct']:>3} correct  {r['verdict']}"
        )
    x = held_back_by_new_rule(checked)
    if x is not None:
        lines += [
            "",
            f"Stratum X (version 7 releases, version 8 holds back): {x['labelled']} labelled, "
            f"{x['wrong']} wrong, {x['correct']} correct",
        ]
    scored = result.get(name)
    if scored:
        lines += [
            "",
            f"VERDICT (version {name.removeprefix('v')}, the scored checker): {scored['verdict']}, "
            f"wrong-pass {_pct(scored['wrong_pass_rate'])}, upper bound "
            f"{_pct(scored['wrong_pass_upper'])}, limit {_pct(LIMIT)}",
        ]
    gv = gate_version(lock)
    lines += [
        "",
        f"Weighted by stratum size in the test pool (GATE-V{gv} section 5); counts unweighted.",
        f"Limits: {LIMITS if gv == 1 else LIMITS_V2}",
    ]
    return "\n".join(lines)


def run_gate(
    dataset: Path = DEFAULT_GATE_DATASET,
    *,
    checkers=None,
    pool=None,
    rules_file: Path | None = None,
    is_ancestor=git_is_ancestor,
    head: str | None = None,
) -> tuple[str, dict, int]:
    checked = load_and_check(dataset, rules_file=rules_file, is_ancestor=is_ancestor)
    lock = checked["lock"]
    result = score(
        checked,
        checkers or default_checkers(lock),
        pool if pool is not None else load_pool(pool_path(lock)),
    )
    attempt = append_ledger(
        dataset,
        {
            "scored_at": datetime.now(UTC).isoformat(),
            "head": head or git_head(),
            "labels_sha256": checked["labels_sha256"],
            "ai_led": sorted(checked["ai_led"]),
            "result": result,
        },
    )
    return render(result, attempt, checked), result, attempt
