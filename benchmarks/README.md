# Benchmarks

The script and the raw output behind every figure in the docs. Each folder is one experiment, kept
as it ran so its numbers can be re-derived. The `Qxx.json` files are the 16 research questions in
`queries.json`, one file per question per run.

| Folder or file | What it measured | Status |
|---|---|---|
| `gate_v2/v8_on_owner_labels.py` | **The headline:** checkers v7 and v8 on the owner's 150 gate labels | current |
| `retrieval_round3/` | Latest full run: 11 more weeks indexed, 16 questions | current |
| `ai_labeler/` | Can an AI grader stand in for the expert? (rejected, kappa 0.27) | done |
| `minicheck/` | Open-source checker MiniCheck (7B and T5) on the same 150 labels: 8.0% wrong-pass, releases all 6 known-wrong | done |
| `second_opinion/` | An LLM second opinion on released facts (stopped 0 of 6 wrong) | done |
| `verifier_v7/`, `verifier_v6/`, `real_faults/`, `sentence_check/` | Earlier checker versions, each on a sample fixed before scoring | done |
| `evalbench/` | Harness scripts; `frozen/` holds every old checker version byte for byte | current |
| `papers/` | The checker on open-access scientific papers with planted faults | done |
| `judge_growth/` | The LLM support judge on 200 constructed items | done |
| `retrieval_round2/` | 1 week of filings against 11: did a bigger index help? | done |
| `prooflayer/`, `cloud/`, `artsearch/` | Engine, web-service and search tours and ablations | done |
| `prosecution/`, `prosecution_*.py` | The examination-record reader on unseen applications | done |
| `run_benchmark.py`, `rescore.py`, `results/`, `audit/`, `VERIFIER-V*.md` | The first benchmark round and its audit | done, kept where they are because older docs and the checker's own comments point to them |

`gate_v2/draw.py` would draw a fresh labelled sample. It was never run: there is no labeller
(see `ai_labeler/`).
