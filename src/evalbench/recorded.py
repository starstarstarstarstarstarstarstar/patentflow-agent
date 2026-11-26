"""`evalbench run --tier recorded`: full runs of a system that needs a language model.

A recorded run cannot be repeated bit for bit on another machine: it depends on a model, its
quantisation, the hardware and the day. So instead of promising "the same output anywhere",
this tier writes down everything needed to know WHICH run a number came from:

- one manifest per repeat (code commit, dataset version and checksums, model name and
  quantisation, temperature, verifier version, prompt hash, hardware, start and end time);
- the repeats side by side, never averaged away: mean AND range;
- latency and token counts as measured (None = not measured, which is not zero);
- cost in two separate lines: what an API charged, and what the computing cost. A model on
  the owner's own machine has an API charge of $0 and a computing cost nobody measured.

A recorded result goes stale: once the dataset has moved on (a new version, a different
corpus, edited questions) the old numbers describe a benchmark that no longer exists.
`stale_reasons` says so, and `evalbench validate` and the HTML report both print it.

The mock model can drive all of this. A mock run is marked `is_result: false` and no report
shows its scores: it proves the plumbing works, nothing else.
"""

from __future__ import annotations

import json
import platform
import subprocess
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from evalbench.adapters.base import Adapter, AdapterError
from evalbench.io import MANIFEST_NAME, DatasetError, load_manifest, sha256_file
from evalbench.labelling import QUESTIONS_FILE
from evalbench.matching import fact_recall, match_question, reported_claims
from evalbench.pools import CORPUS_FILE
from evalbench.runner import RunError, git_state, load_dataset

RECORDED_SCHEMA = "evalbench.recorded/1"
PRICES_SCHEMA = "evalbench.prices/1"
DEFAULT_REPEATS = 3
NOT_MEASURED = "not measured"

MOCK_WARNING = (
    "Mock model: this run tests the plumbing only. Nothing in it is a result, and no report "
    "shows its scores."
)
MATCHER_NOTE = (
    "Required-fact recall comes from a rule-based matcher that the expert has not audited yet. "
    "It is not a lower bound and not an upper bound until that audit is done."
)
COST_NOTE = (
    "API charges and computing cost are two different things. A local model has API charges "
    "of $0; its computing cost (electricity, hardware wear) was not measured, which is not $0."
)

# How a frozen question says that no expert read it before the freeze. The words are in the
# question's own `notes`, so the count below is read from the pinned file, not remembered.
UNREVIEWED_MARKER = "without item-by-item expert review"
UNREVIEWED_NOTE = (
    "AI-written, unreviewed questions: {n} of {of} questions were written by an AI and frozen "
    "without item-by-item expert review. Required-fact recall on them is not an expert figure."
)

# The price table that ships with the package holds NO model: no price is invented here.
# A run on a paid API needs `--prices FILE` with the prices the operator was actually charged.
EMPTY_PRICES: dict = {
    "schema": PRICES_SCHEMA,
    "currency": "USD",
    "as_of": None,
    "source": "built-in empty table: no API price is assumed",
    "models": {},
}


# ---------------------------------------------------------------------------------------
# What identifies the dataset a run was made on
# ---------------------------------------------------------------------------------------


def dataset_identity(folder: Path | str) -> dict[str, str | None]:
    """Name, version and the checksums a recorded run depends on, read from the manifest."""
    folder = Path(folder)
    manifest = load_manifest(folder)
    corpus = manifest.files.get(CORPUS_FILE)
    questions = manifest.files.get(QUESTIONS_FILE)
    return {
        "name": manifest.name,
        "version": manifest.version,
        "guide_version": manifest.guide_version,
        "manifest_sha256": sha256_file(folder / MANIFEST_NAME),
        "corpus_sha256": corpus.sha256 if corpus else None,
        "questions_sha256": questions.sha256 if questions else None,
    }


def identity_of(dataset_block: Mapping) -> dict[str, str | None]:
    """The same identity, taken from the `dataset` block of either kind of result file.

    A recorded result stores the checksums directly. A reproducible result stores every
    pinned file's checksum under `files`, so the two it needs are looked up there.
    """
    files = dataset_block.get("files") or {}
    return {
        "name": dataset_block.get("name"),
        "version": dataset_block.get("version"),
        "guide_version": dataset_block.get("guide_version"),
        "manifest_sha256": dataset_block.get("manifest_sha256"),
        "corpus_sha256": dataset_block.get("corpus_sha256", files.get(CORPUS_FILE)),
        "questions_sha256": dataset_block.get("questions_sha256", files.get(QUESTIONS_FILE)),
    }


def compare_identity(then: Mapping, now: Mapping) -> dict:
    """Is a result recorded on `then` still about the dataset `now`?

    STALE when the dataset name, its version, the corpus or the questions differ: any of
    those changes what was asked or what could be found. A manifest that changed for another
    reason (say, a pool was added) is reported as a note, not as stale.
    """
    reasons: list[str] = []
    if then.get("name") != now.get("name"):
        reasons.append(
            f"recorded on dataset '{then.get('name')}', the current one is '{now.get('name')}'"
        )
    if then.get("version") != now.get("version"):
        reasons.append(f"dataset version was {then.get('version')}, it is now {now.get('version')}")
    for key, what in (("corpus_sha256", "corpus"), ("questions_sha256", "frozen questions")):
        if then.get(key) != now.get(key):
            reasons.append(f"the {what} checksum differs from the one this run was made on")
    notes: list[str] = []
    if not reasons and then.get("manifest_sha256") != now.get("manifest_sha256"):
        notes.append(
            "the dataset manifest has changed since this run; version, corpus and questions "
            "are the same"
        )
    return {"stale": bool(reasons), "reasons": reasons, "notes": notes}


def stale_reasons(result: Mapping, folder: Path | str) -> list[str]:
    """Why a recorded result no longer describes the dataset in `folder`. Empty = current."""
    return compare_identity(identity_of(result["dataset"]), dataset_identity(folder))["reasons"]


def load_result(path: Path | str) -> dict:
    """Read a result file of either tier. A file that is not one is an error, not a guess."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise DatasetError(f"{path}: cannot be read as a result file ({e})") from e
    if not isinstance(data, dict) or data.get("tier") not in ("reproducible", "recorded"):
        raise DatasetError(f"{path}: not an evalbench result (no 'tier' of a known kind)")
    return data


# ---------------------------------------------------------------------------------------
# Hardware, cost, and small statistics
# ---------------------------------------------------------------------------------------


def _first_line(path: str, prefix: str) -> str | None:
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(prefix):
                return line.split(":", 1)[1].strip()
    except OSError:
        return None
    return None


def hardware() -> dict[str, str | int | float | None]:
    """The machine a run was made on. No host name and no user name: neither affects a
    result, and both would identify a person."""
    try:
        done = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        gpu = done.stdout.strip().replace("\n", "; ") if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        gpu = None  # no GPU tool on this machine: unknown, which is what None says
    ram_kb = _first_line("/proc/meminfo", "MemTotal")
    return {
        "system": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "cpu": _first_line("/proc/cpuinfo", "model name"),
        "ram_gb": round(int(ram_kb.split()[0]) / 1024 / 1024, 1) if ram_kb else None,
        "gpu": gpu or None,
        "python": platform.python_version(),
    }


def load_prices(path: Path | str | None) -> dict:
    if path is None:
        return dict(EMPTY_PRICES)
    try:
        table = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise RunError(f"price table {path}: cannot be read ({e})") from e
    if table.get("schema") != PRICES_SCHEMA or not isinstance(table.get("models"), dict):
        raise RunError(f"price table {path}: needs schema '{PRICES_SCHEMA}' and a 'models' table")
    return table


def cost_of(
    prices: Mapping,
    model: str,
    runs_locally: bool | None,
    prompt_tokens: int | None,
    completion_tokens: int | None,
) -> dict:
    """API charges and computing cost of one repeat, as two separate statements.

    Hand example for an API model priced at $2.00 per million prompt tokens and $6.00 per
    million completion tokens: 1,000 prompt + 500 completion tokens
    = 1000 * 2 / 1e6 + 500 * 6 / 1e6 = 0.002 + 0.003 = $0.005.
    """
    if runs_locally:
        return {
            "api_charges_usd": 0.0,
            "api_charges_basis": "local model: no API is called, so nothing is charged",
            "computing_cost_usd": None,
            "computing_cost": NOT_MEASURED,
        }
    out = {
        "api_charges_usd": None,
        "computing_cost_usd": None,
        "computing_cost": "paid through the API charge; not known separately",
    }
    if runs_locally is None:
        return {
            **out,
            "api_charges_basis": "unknown: the adapter does not say where the model runs",
        }
    price = prices.get("models", {}).get(model)
    if price is None:
        return {**out, "api_charges_basis": f"unknown: no price for '{model}' in the price table"}
    if prompt_tokens is None or completion_tokens is None:
        return {**out, "api_charges_basis": "unknown: token counts were not measured"}
    usd = (
        prompt_tokens * price["prompt_per_million"]
        + completion_tokens * price["completion_per_million"]
    ) / 1_000_000
    return {
        **out,
        "api_charges_usd": round(usd, 6),
        "api_charges_basis": f"price table as of {prices.get('as_of')}: {prices.get('source')}",
    }


def spread(values: Sequence[float | int | None]) -> dict:
    """Mean and range over the repeats, with every single value kept.

    If any repeat has no value, the mean and range are None: an average over "the repeats
    that happened to measure it" would look like an average over all of them.
    """
    measured = [v for v in values if v is not None]
    complete = bool(values) and len(measured) == len(values)
    return {
        "values": list(values),
        "measured": len(measured),
        "mean": sum(measured) / len(measured) if complete else None,
        "min": min(measured) if complete else None,
        "max": max(measured) if complete else None,
    }


def _sum_or_none(values: Sequence[int | None]) -> int | None:
    return None if any(v is None for v in values) or not values else sum(values)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------------------

REQUIRED_MODEL_FACTS = ("model", "temperature", "is_result")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def run_recorded(
    folder: Path | str,
    adapter: Adapter,
    *,
    repeats: int = DEFAULT_REPEATS,
    quantisation: str | None = None,
    prices: Mapping | None = None,
    now: Callable[[], str] = _now,
    questions: Sequence[str] | None = None,
    on_question: Callable[[int, dict], None] | None = None,
    on_repeat: Callable[[dict], None] | None = None,
) -> dict:
    """Run every frozen question `repeats` times and keep each repeat apart.

    `questions` = item ids to run instead of all of them (a smoke test of one question). The
    result then says it is a subset, and no report shows it as the benchmark figure.
    `on_question(repeat, entry)` is called after every question and `on_repeat(result)` after
    every repeat with a full result file of the repeats done so far. A real run takes hours;
    with these two, a process that dies has already said how far it got and has already
    handed over every finished repeat.
    """
    if repeats < 1:
        raise RunError("a recorded run needs at least one repeat")
    loaded = load_dataset(folder)
    if loaded.problems:
        raise RunError(
            "the dataset does not validate; fix this first:\n  " + "\n  ".join(loaded.problems)
        )
    if loaded.questions_state != "frozen" or not loaded.questions:
        # Running a model on draft questions would let the drafts be tuned to what it finds.
        raise RunError(
            "no question has been frozen: the recorded tier runs only on frozen questions "
            f"({loaded.drafts} drafts are waiting for the owner)"
        )
    chosen = list(loaded.questions)
    if questions is not None:
        known = {q.item_id for q in loaded.questions}
        unknown = [q for q in questions if q not in known]
        if unknown or not questions:
            raise RunError(
                "--questions takes ids of frozen questions; not frozen in this dataset: "
                + (", ".join(unknown) or "(none given)")
            )
        # Dataset order, not the order typed: two runs of the same subset are then alike.
        chosen = [q for q in loaded.questions if q.item_id in set(questions)]
    unreviewed = sum(1 for q in loaded.questions if UNREVIEWED_MARKER in q.notes)
    scope = {
        "questions_in_dataset": len(loaded.questions),
        "questions_run": [q.item_id for q in chosen],
        "all_questions": len(chosen) == len(loaded.questions),
        "questions_unreviewed": unreviewed,
        "questions_note": (
            UNREVIEWED_NOTE.format(n=unreviewed, of=len(loaded.questions)) if unreviewed else None
        ),
    }
    facts = adapter.model_facts()
    missing = [key for key in REQUIRED_MODEL_FACTS if key not in facts]
    if missing:
        raise RunError(
            f"adapter '{adapter.name}' does not state {', '.join(missing)} in model_facts(): "
            "a recorded run without a manifest is not a record"
        )
    is_result = bool(facts["is_result"])
    if is_result and not quantisation:
        # The quantisation changes a model's answers and no API reports it, so the operator
        # has to state it. Asked for BEFORE the first model call, not after an hour of running.
        raise RunError("state the model's quantisation with --quantisation (for example Q4_K_M)")
    prices = dict(prices) if prices is not None else dict(EMPTY_PRICES)
    identity = dataset_identity(folder)
    machine = hardware()
    code = git_state()
    adapter.prepare(loaded.corpus)

    done_repeats: list[dict] = []

    def assemble() -> dict:
        """A full result file of the repeats done so far."""

        def over(key: str, inner: str | None = None) -> dict:
            values = []
            for r in done_repeats:
                value = r["totals"][key]
                values.append(value[inner] if inner and value is not None else value)
            return spread(values)

        # Every stage any repeat timed, in the order first seen. A repeat without that stage
        # (it had a failed question) gives None, and `spread` then gives no mean.
        stage_names: list[str] = []
        for r in done_repeats:
            for q in r["per_question"]:
                stage_names += [s for s in q.get("stage_latency_s", {}) if s not in stage_names]
        stages = {
            name: spread([(r["totals"]["stage_latency_s"] or {}).get(name) for r in done_repeats])
            for name in stage_names
        }
        result = {
            "schema": RECORDED_SCHEMA,
            "tier": "recorded",
            "created_at": now(),
            "is_result": is_result,
            "warning": None if is_result else MOCK_WARNING,
            "dataset": identity,
            "repeats_requested": repeats,
            # False while repeats are still to come: the file is written after each one.
            "complete": len(done_repeats) == repeats,
            "scope": scope,
            "summary": {
                "required_fact_recall": over("required_fact_recall", "recall"),
                "latency_s": over("latency_s"),
                "stage_latency_s": stages,
                "prompt_tokens": over("prompt_tokens"),
                "completion_tokens": over("completion_tokens"),
                "claims_reported": over("claims_reported"),
                "api_charges_usd": over("cost", "api_charges_usd"),
                "computing_cost": done_repeats[0]["totals"]["cost"]["computing_cost"],
            },
            "notes": {"matcher": MATCHER_NOTE, "cost": COST_NOTE},
            "prices": {k: prices.get(k) for k in ("schema", "currency", "as_of", "source")},
            "repeats": done_repeats,
        }
        # Same last step as the reproducible tier: what the caller holds is what the file holds.
        return json.loads(json.dumps(result, allow_nan=False))

    result: dict = {}
    for number in range(1, repeats + 1):
        started_at, clock_start = now(), time.perf_counter()
        per_question, all_matches = [], []
        for question in chosen:
            try:
                run = adapter.run_question(question)
            except Exception as e:  # noqa: BLE001  (see the comment below)
                # One failed question does not end the repeat; it is recorded as failed and
                # its numbers stay None, so the totals of this repeat become None too.
                # An AdapterError is the adapter saying "I could not". Anything else is a bug
                # nobody foresaw. Both are caught: hours of finished questions are not thrown
                # away for one of them. The unforeseen kind is named as such in the result and
                # its traceback goes to the log, so it is recorded, not hidden.
                error = str(e)
                if not isinstance(e, AdapterError):
                    error = f"unexpected {type(e).__name__}: {e}"
                    traceback.print_exc()
                entry = {"question_id": question.item_id, "status": "failed", "error": error}
                per_question.append(entry)
                if on_question:
                    on_question(number, entry)
                continue
            matches = match_question(question, reported_claims(run.claims))
            all_matches.extend(matches)
            per_question.append(
                {
                    "question_id": question.item_id,
                    "status": str(run.details.get("status") or "completed"),
                    "error": run.details.get("error"),
                    "model": run.model,
                    "latency_s": round(run.latency_s, 3),
                    "stage_latency_s": {k: round(v, 3) for k, v in run.stage_latency_s.items()},
                    "prompt_tokens": run.prompt_tokens,
                    "completion_tokens": run.completion_tokens,
                    "claims": len(run.claims),
                    "claims_reported": len(reported_claims(run.claims)),
                    "retrieved_documents": len(run.retrieved_doc_ids),
                    # What the adapter said about this question in its own words (for example
                    # how many claims failed checking, how many model calls). Copied as it is.
                    "details": dict(run.details),
                    "required_facts": asdict(fact_recall(matches)),
                    "fact_matches": [
                        {
                            "fact_id": m.fact_id,
                            "matchable": m.matchable,
                            "matched": m.matched,
                            "near_misses": len(m.near_misses),
                        }
                        for m in matches
                    ],
                }
            )
            if on_question:
                on_question(number, per_question[-1])
        failed = [q["question_id"] for q in per_question if q["status"] == "failed"]
        # Seconds per stage, added over the questions of this repeat. Same rule as the total
        # latency: with a failed question the sum would cover only part of the repeat.
        stage_totals: dict[str, float] | None = None
        if not failed:
            stage_totals = {}
            for q in per_question:
                for stage, seconds in q["stage_latency_s"].items():
                    stage_totals[stage] = round(stage_totals.get(stage, 0.0) + seconds, 3)
        prompt = _sum_or_none([q.get("prompt_tokens") for q in per_question])
        completion = _sum_or_none([q.get("completion_tokens") for q in per_question])
        latency = [q.get("latency_s") for q in per_question]
        totals = {
            "questions": len(per_question),
            "questions_failed": failed,
            "latency_s": round(sum(latency), 3) if None not in latency else None,
            "stage_latency_s": stage_totals,
            "wall_clock_s": round(time.perf_counter() - clock_start, 3),
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "claims_reported": _sum_or_none([q.get("claims_reported") for q in per_question]),
            # A repeat with a failed question has no recall: part of it was never answered.
            "required_fact_recall": None if failed else asdict(fact_recall(all_matches)),
            "cost": cost_of(
                prices, str(facts["model"]), facts.get("runs_locally"), prompt, completion
            ),
        }
        done_repeats.append(
            {
                "manifest": {
                    "repeat": number,
                    "of": repeats,
                    **code,
                    "dataset": identity,
                    "adapter": adapter.describe(),
                    "settings": adapter.run_settings(),
                    "model": {
                        "name": facts["model"],
                        "quantisation": quantisation or "not applicable (mock model)",
                        "temperature": facts["temperature"],
                        "backend": facts.get("backend"),
                        "runs_locally": facts.get("runs_locally"),
                    },
                    "verifier_version": facts.get("verifier_version"),
                    "prompt_hash": facts.get("prompt_hash"),
                    "hardware": machine,
                    "started_at": started_at,
                    "finished_at": now(),
                    "is_result": is_result,
                },
                "totals": totals,
                "per_question": per_question,
            }
        )
        # Inside the loop on purpose: each finished repeat is handed out at once, so the
        # caller can put it on the disk before the next repeat starts.
        result = assemble()
        if on_repeat:
            on_repeat(result)
    return result
