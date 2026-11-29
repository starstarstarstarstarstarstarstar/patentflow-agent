# PatentFlow

**Patent research where every fact a language model reports must carry a quote that code finds in the source, and where the checking itself is measured against an expert's labels.**

You ask a technical question ("What anode materials are disclosed for sodium-ion batteries?").
PatentFlow searches USPTO full text, has a local model pull out facts, checks each fact against
the exact passage it cites, and writes a cited report that stays a draft until a person approves it.
It gives no legal opinions.

![Evidence inspector: the quoted words marked inside the page they came from, with the checks that passed](docs/cloud/img/web-evidence-kept.png)

## The result

The hard part is not getting a model to write facts; it is knowing which ones to trust. A patent
examiner (the owner) labelled 222 model-written facts by hand. On the 150 of those drawn for the
final test:

| Fact checker | Wrong facts it let through | Worst case (95% upper bound) | True facts it let through |
|---|---|---|---|
| version 7 | 6 of 112 (6.0%) | 12.9% | 95.3% |
| **version 8 (current)** | **0 of 106 (0.0%)** | **4.3%** | **95.3%** |

The target was under 2%. Version 8 meets it on the point estimate; the upper bound is still above
2%, so the pass is marked provisional. **Caveat:** version 8's new rule was written after seeing
those 6 errors. On earlier labels it had not seen, it held back 1 wrong fact and 5 true ones.

Latest full run (16 research questions, 11 weeks of USPTO filings, a 9B model on one GPU): 2,858
facts extracted, 2,693 with the quote found word for word in the cited passage, 2,429 released
into reports, and 154 flagged as unsupported.

## How it works

```
question -> plan -> search (keyword + vector over USPTO full text) -> extract facts with quotes
         -> verify (rules: quote present, numbers, units, names, negation, added words)
         -> report (md / html / csv / json) -> human review -> approved report
```

- **The model never writes a patent number, title or quote source.** Those come only from USPTO data.
- **The checker is code, not a model.** It is versioned. Each old version is kept byte for byte, so
  any past score can be reproduced. A score is computed once, under a rule committed before the labels were read.
- **Human review is the last gate.** An edited fact is checked against its quote again.

Diagrams: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## What did not work (kept on purpose)

- **An AI grader in place of the expert:** Claude Opus scored against the 222 labels agreed poorly
  (kappa 0.27, caught 15 of 35 wrong facts) and was rejected. So the checker has no figure on new data.
- **An LLM second opinion on released facts** stopped 0 of the 6 wrong ones. Dropped.
- **A faster answer pipeline** found 9 of 50 required facts against the main pipeline's 15.
- **Search quality** is measured only by patent class (144 of 160 documents on class). Nobody has
  judged whether the reports are complete.

Every known weakness: [docs/LIMITATIONS.md](docs/LIMITATIONS.md). Why each choice was made:
[docs/DECISIONS.md](docs/DECISIONS.md).

## Try it (no key, no model, about a minute)

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/patentflow run "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?" --out var/reports
.venv/bin/pytest -q          # 1,423 tests; 191 need PostgreSQL and skip without it
```

The demo uses 10 real public documents bundled in the repo and a scripted stand-in for the model.
A real run needs LM Studio with `qwen/qwen3.5-9b` and the weekly USPTO files
([docs/patentflow/README.md](docs/patentflow/README.md)).

## What is in the repository

| Part | What it does | Page |
|---|---|---|
| `src/patentflow` | The research pipeline, USPTO full-text index, examination-record reader, CLI | [docs/patentflow/README.md](docs/patentflow/README.md) |
| `src/prooflayer` | The engine underneath: PDF ingest, search, generation, the fact checker | [docs/prooflayer/README.md](docs/prooflayer/README.md) |
| `src/evalbench` | Labelled datasets, the scoring harness, the one-shot gate | [docs/evalbench/README.md](docs/evalbench/README.md) |
| `src/prooflayer_cloud`, `cloud/web` | The engine as a web service: accounts, job queue, evidence inspector (React), tracing, containers, CI | [docs/cloud/README.md](docs/cloud/README.md) |
| `benchmarks/` | The script and raw output behind every number above | [benchmarks/README.md](benchmarks/README.md) |

Built with an AI coding agent under the owner's direction; the labels, the rulings on what counts
as correct and the domain calls are the owner's. Nothing is deployed.

## Data and licence

Public USPTO publications and open-access papers only. The labels are one person's judgments,
made in a personal capacity; they are not determinations of any patent office. Code: MIT
([LICENSE](LICENSE)). PyMuPDF, a dependency, is AGPL or paid ([docs/DECISIONS.md](docs/DECISIONS.md), entry 9).
