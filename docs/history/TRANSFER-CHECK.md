# PatentFlow Agent: transfer and test check

Run: 2026-11-17 (local time). All results below are from commands run in this session.

## 1. Bundle
- Source: Google Drive file `patentflow-agent.bundle` (id `1RyCf_ElGeLMF9GH6qTm_-euac0ZNZRVw`), downloaded with the Drive tool.
- Saved as `~/.cache/patentflow-transfer/pf.bundle`, **134041 bytes**.
- sha256 `0fabb0a2597ceef9ea407e75f362fcc4c43576a52cc9c971c7c7625b142f360c`: **matches** the expected value.
- `git bundle verify` (run in a throwaway empty repo, since verify needs one): **"is okay"**. It has 2 refs (`refs/heads/main`, `HEAD`) at `558a5c7515deadd35f1b619db18fc12b104b0e73`, a complete history and sha1 hashes.

## 2. Copy
- Before copying, the folder held only `docs/history/ENV-CHECK.md`, `docs/history/BULK-CHECK.md`, and empty `data/raw` and `data/samples`.
- Cloned to `~/.cache/patentflow-transfer/repo`, then copied with `rsync -a --ignore-existing`. The repo has no files with those names, so both notes are unchanged.
- `git remote remove origin`: done, 0 remotes left.
- Top commit: **`558a5c7` docs/history/PROGRESS.md: first full build results**.
- `git status`: only `?? docs/history/BULK-CHECK.md` and `?? docs/history/ENV-CHECK.md` (untracked, not committed).
- Nothing was added or committed to the outer `~/Projects` repo.
- `~/.cache/patentflow-transfer` was **deleted** after the clone succeeded.

## 3. Install and tests
- `python3 -m venv .venv`, `pip install -U pip` (now pip 26.3) and `pip install -e ".[dev]"`: exit 0. The only noise was a setuptools deprecation warning about the `license` field in pyproject.
- **pytest: `48 passed, 1 warning in 2.39s`** (exit 0). The warning is a StarletteDeprecationWarning about `httpx` in `starlette.testclient`.
- **ruff check src tests ui: `All checks passed!`** (exit 0).

## 4. `patentflow eval` (exit 0)
The block is the program's output as printed. The "gold" labels of these 40 items were written
by an AI, so its figures are pending expert verification.
They are provisional: a change detector, not validated performance.
```
Verification set: 40 items {'supported': 20, 'partial': 4, 'unsupported': 13, 'invalid_citation': 3}
  citation precision (report gate): 0.909  recall: 1.000  F1: 0.952  (tp=20 fp=2 fn=0)
  invalid-citation detection: precision 1.000, recall 1.000
  4-class accuracy: 0.925
  miss E032: gold unsupported, got partial
  miss E036: gold partial, got supported
  miss E037: gold partial, got supported
End-to-end offline run: awaiting_review; 22/22 report facts have verbatim quotes in the cited passage (rate 1.000)
```

## 5. `patentflow run "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?" --out var/reports` (exit 0)
- Run `run_12d50f4e5029`, status **awaiting_review** (a draft until someone runs `patentflow review`).
- **documents: 8, facts: 22, verification: {'supported': 22}, model calls: 14, steps: 5.**
- Methodology in the report: provider `offline`, `offline_fixture: True`, model **`mock / deterministic-rules-v1`**. So the default config used the bundled fixture corpus and the mock model. No live patent search ran and LM Studio got no chat calls.
- 9 warnings were printed: offline fixture corpus, excerpts capped at 125 characters, excerpts not checked against USPTO XML, some documents metadata-only, one machine translation, not a complete landscape, and two documents whose text never mentions sodium (US10957902B2, US20240063389A1).
- Wrote 5 files to `var/reports/`: `patentflow_run_12d50f4e5029.{md,html,json,csv}` and `_documents.csv`.

## 6. `patentflow models` (exit 0, read-only GET `/v1/models`)
LM Studio answered with 28 model ids (these are downloaded models, not loaded ones):
```
dirty-muse-writer-v01-uncensored-nsfw
gemma-4-26b-a4b-it-qat-uncensored-heretic-udmerge
laguna-s-2.1-uncensored-apex
qwen3.5-9b-the-defiant-fable-uncensored-heretic-neo-imatrix-max-mtp
deepseek-v4-flash-0731-abliterated-ds4-quality128
mistralai-magistral-small-2507-heretic-uncensored
openai-gpt-oss-20b-abliterated-uncensored-neo-imatrix
qwen/qwen3.6-27b
gemma-4-e4b-uncensored-hauhaucs-aggressive
qwen3.5-9b-claude-4.6-opus-uncensored-distilled
qwen3.5-9b-uncensored-hauhaucs-aggressive
text-embedding-nomic-embed-text-v1.5
qwen/qwen3.5-9b
qwen3-vl-8b-thinking-unredacted-max
zai-org/glm-4.7-flash
mistralai/ministral-3-14b-reasoning
zai-org/glm-4.6v-flash
qwen/qwen3-4b-2507
irixxed-magcap-12b-slerp
deepseek/deepseek-r1-0528-qwen3-8b
qwen/qwen3-4b-thinking-2507
impish_magic_24b-i1
irixxed-magcap-12b-slerp-i1
fimbulvetr-11b-v2
mistralai/magistral-small-2509
thudm_glm-4-32b-0414@q3_k_s
thudm_glm-4-32b-0414@q4_1
thudm_glm-4-32b-0414@q4_k_s
```
- After all the commands, `lms ps` still printed "No models are currently loaded."

## Not done (as instructed)
No LM Studio model loaded, no USPTO data downloaded, no API keys set, no `.env` created, nothing pushed, no remote added.
