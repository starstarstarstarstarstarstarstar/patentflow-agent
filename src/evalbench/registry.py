"""The run registry: one line per run, so two runs can be found again and compared.

    var/evalbench/runs/index.jsonl

Every `evalbench run` appends one JSON line: the run's id, its tier, the dataset version, the
adapter, the configuration, the model facts, the git commit and where the result file is.
The result file stays the evidence. The registry is only the list of what exists: it copies
no score, so it can never disagree with a result about a number.

Why a text file and not an experiment server (MLflow and the like): `docs/DECISIONS.md`.

Three rules a reader should know:

- The file is append-only. A recorded run writes its result after every repeat and registers
  each time under the SAME id; when the file is read, the last line of an id wins. So a run
  that died in repeat 3 is in the registry with `complete: false`.
- An id is made from what the run WAS (tier, time, dataset, adapter, configuration, commit),
  never from what it scored. The same run registered twice keeps one id.
- An entry also holds the sha256 of the result file as it was when registered. If the file
  is later edited or replaced, `find` says so instead of comparing something else quietly.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from evalbench.io import sha256_file
from evalbench.runner import RunError

REGISTRY_SCHEMA = "evalbench.registry/1"
DEFAULT_INDEX = Path("var/evalbench/runs/index.jsonl")
# Tests (and anyone who wants a second registry) point this somewhere else. Without it a test
# that calls `evalbench run` would add made-up runs to the real list.
INDEX_ENV = "EVALBENCH_RUNS_INDEX"
ID_PREFIX = {"reproducible": "rep", "recorded": "rec"}
NO_MODEL = "no model: the reproducible tier calls none"


def default_index() -> Path:
    return Path(os.environ.get(INDEX_ENV) or DEFAULT_INDEX)


def _short_hash(parts: Mapping) -> str:
    text = json.dumps(parts, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:6]


def describe_run(result: Mapping) -> dict:
    """What a run WAS, read from its result: the part of a registry entry that needs no file.

    The two tiers keep these facts in different places (a recorded result has one manifest per
    repeat; a reproducible result has one `code` and one `adapter` block), so this function is
    the one place that knows both layouts.
    """
    tier = result["tier"]
    ds = result["dataset"]
    dataset = {
        "name": ds.get("name"),
        "version": ds.get("version"),
        "manifest_sha256": ds.get("manifest_sha256"),
    }
    if tier == "recorded":
        # Every repeat carries its own manifest. The first one names the run; if a later repeat
        # ran on other code, that is visible in the result file, not here.
        manifest = result["repeats"][0]["manifest"] if result.get("repeats") else {}
        adapter = dict(manifest.get("adapter") or {})
        scope = result.get("scope") or {}
        config = {
            **{k: v for k, v in adapter.items() if k != "name"},
            **(manifest.get("settings") or {}),
            "prompt_hash": manifest.get("prompt_hash"),
            "repeats_requested": result.get("repeats_requested"),
            "all_questions": scope.get("all_questions"),
            "questions_run": len(scope.get("questions_run") or []) or None,
        }
        model = manifest.get("model")
        commit, dirty = manifest.get("git_commit"), manifest.get("git_dirty")
        complete = bool(result.get("complete"))
        repeats = len(result.get("repeats") or [])
        is_result = bool(result.get("is_result"))
        # When the run BEGAN: the start of its first repeat. `created_at` will not do for a
        # recorded run: the result is written again after every repeat, with a new
        # `created_at` each time, and the id must stay the same from repeat 1 to repeat 3.
        started = manifest.get("started_at") or result["created_at"]
    else:
        adapter = dict(result.get("adapter") or {})
        config = {
            **{k: v for k, v in adapter.items() if k != "name"},
            "k": (result.get("retrieval") or {}).get("k"),
        }
        model = None
        code = result.get("code") or {}
        commit, dirty = code.get("git_commit"), code.get("git_dirty")
        complete, repeats, is_result = True, None, True
        started = result["created_at"]  # written once, a few seconds after the start
    described = {
        "tier": tier,
        "started_at": started,
        "dataset": dataset,
        "adapter": adapter.get("name"),
        "config": config,
        "model": model,
        "model_note": None if model else NO_MODEL,
        "git_commit": commit,
        "git_dirty": dirty,
    }
    stamp = "".join(c for c in started[:19] if c.isdigit() or c == "T")
    return {
        "id": f"{ID_PREFIX.get(tier, 'run')}-{stamp}Z-{_short_hash(described)}",
        **described,
        # These may change while a recorded run goes on, so they are not part of the id.
        "created_at": result["created_at"],
        "complete": complete,
        "repeats": repeats,
        "is_result": is_result,
    }


def entry_for(result: Mapping, result_path: Path | str) -> dict:
    """The registry line of one result file."""
    path = Path(result_path)
    return {
        "schema": REGISTRY_SCHEMA,
        **describe_run(result),
        "result_path": str(path),
        "result_sha256": sha256_file(path),
        "registered_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def register(
    result: Mapping,
    result_path: Path | str,
    index: Path | str | None = None,
    *,
    keep_copy: bool = True,
) -> dict:
    """Append the run to the registry. Returns the entry written.

    `keep_copy` (the default) first copies the result file to `<id>.json` beside the index and
    registers THAT copy. Why: `evalbench run` writes to the same default path every time, so
    the second run would overwrite the file the first entry points at, and the registry would
    list runs whose results no longer exist.
    """
    index = Path(index) if index else default_index()
    index.parent.mkdir(parents=True, exist_ok=True)
    if keep_copy:
        copy = index.parent / f"{describe_run(result)['id']}.json"
        copy.write_bytes(Path(result_path).read_bytes())
        result_path = copy
    entry = entry_for(result, result_path)
    # "a" = append: an earlier line is never rewritten, so a crash here cannot damage the list.
    with open(index, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
    return entry


def read_index(index: Path | str | None = None) -> list[dict]:
    """Every run in the registry, oldest first. The last line of an id is the one kept."""
    index = Path(index) if index else default_index()
    if not index.is_file():
        return []
    by_id: dict[str, dict] = {}
    for n, line in enumerate(index.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as e:
            raise RunError(
                f"{index} line {n} is not JSON ({e.msg}): the registry was edited"
            ) from e
        if entry.get("schema") != REGISTRY_SCHEMA or "id" not in entry:
            raise RunError(f"{index} line {n} is not a registry entry ({REGISTRY_SCHEMA})")
        by_id[entry["id"]] = entry  # a dict keeps the place of the FIRST line of that id
    return list(by_id.values())


def _load(path: Path) -> dict:
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict) or result.get("tier") not in ID_PREFIX:
        raise RunError(f"{path} is not an EvalBench result (no known `tier`)")
    return result


def find(ref: str, index: Path | str | None = None) -> tuple[dict, dict]:
    """A run named on the command line -> (registry entry, result).

    `ref` is a run id, the unambiguous start of one, or the path of a result file. A path
    works for a file that was never registered: its entry is then built on the spot, with
    `registered: false`, so an old result can still be compared.
    """
    as_path = Path(ref)
    if as_path.is_file():
        result = _load(as_path)
        return {**entry_for(result, as_path), "registered": False}, result
    entries = read_index(index)
    hits = [e for e in entries if e["id"] == ref] or [e for e in entries if e["id"].startswith(ref)]
    where = Path(index) if index else default_index()
    if not hits:
        raise RunError(f"no run '{ref}' in {where} and no file of that name; see `evalbench runs`")
    if len(hits) > 1:
        raise RunError(f"'{ref}' fits {len(hits)} runs: " + ", ".join(e["id"] for e in hits))
    entry = hits[0]
    path = Path(entry["result_path"])
    if not path.is_file():
        raise RunError(f"run {entry['id']}: its result file {path} is gone")
    if sha256_file(path) != entry["result_sha256"]:
        # Refuse, do not guess: the figures in that file are not the run that was registered.
        raise RunError(
            f"run {entry['id']}: {path} changed after it was registered (another run wrote to "
            "the same path, or it was edited). Give each run its own --out, or pass the file "
            "path instead of the id to compare what is in the file now."
        )
    return {**entry, "registered": True}, _load(path)


def telling_apart(entries: list[dict]) -> list[dict]:
    """For a list of runs: per run, the settings whose value is not the same in all runs OF
    ITS TIER.

    A list that prints every setting of every run is unreadable, and one that prints none
    shows two runs with different checkers as the same line. So only what differs is shown.
    Runs are held against runs of the same tier, because the two tiers have different
    settings; and a setting a run does not have gets no line.
    """
    out = []
    for entry in entries:
        peers = [e.get("config") or {} for e in entries if e.get("tier") == entry.get("tier")]
        mine = entry.get("config") or {}
        out.append(
            {
                key: value
                for key, value in sorted(mine.items())
                if value is not None
                and len({json.dumps(peer.get(key), sort_keys=True) for peer in peers}) > 1
            }
        )
    return out
