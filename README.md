# EvalBench, ProofLayer and ProofLayer Cloud

Three projects in one repository, built on a patent-research tool (PatentFlow) that was here
first. Together they are one line of work: **make a language model's statements about documents
checkable, and measure honestly how well the checking works.**

| Project | What it is | What it shows | Start here |
|---|---|---|---|
| **EvalBench** | A frozen, partly expert-labelled dataset and a small harness that scores a system against it | Evaluation that says what every figure was measured against, and prints nothing where nothing was measured | [docs/evalbench/README.md](docs/evalbench/README.md) |
| **ProofLayer** | A document engine: PDF in, chunks with page positions, keyword and vector search, answers whose every claim carries a quote that code checked | Retrieval-augmented generation where the model proposes and code decides, with each change measured through EvalBench, losses included | [docs/prooflayer/README.md](docs/prooflayer/README.md) |
| **ProofLayer Cloud** | The engine as a web service: accounts, uploads, a job queue, an evidence inspector, tracing, containers, CI | The production parts around a model: ownership checks, retries, a circuit breaker, cost and latency records, tests at three levels | [docs/cloud/README.md](docs/cloud/README.md) |
| PatentFlow | The first application on the engine: patent landscape research and prosecution history | A real pipeline with a human review gate, and the audit that led to the three projects above | [docs/patentflow/README.md](docs/patentflow/README.md) |

How the parts fit, with diagrams: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
Every known weakness in one place: [docs/LIMITATIONS.md](docs/LIMITATIONS.md).
What was built, step by step, and what was checked at the end: [docs/history/BUILD-REPORT.md](docs/history/BUILD-REPORT.md).
Why each choice was made (33 entries): [docs/DECISIONS.md](docs/DECISIONS.md).

> **Read this before quoting a number from this repository.** Almost all of it was written by an
> AI coding agent under the owner's direction, and most of it was reviewed by an AI only. The one
> human-labelled figure rests on 72 labels from one labeller with known faults. Nothing is
> deployed. The limits are written down beside every figure and collected in
> [docs/LIMITATIONS.md](docs/LIMITATIONS.md); they are part of the work, not a footnote to it.

![Evidence inspector: the quoted words marked inside the page they came from, with the checks that passed](docs/cloud/img/web-evidence-kept.png)

## The three kinds of figure

Every number in these pages is one of three kinds, and the kind is always named:

- **expert**: measured against the 72 labels a patent expert gave. One labeller, working fast,
  who missed planted faults and asked an AI for 16 of the answers
  ([label log](docs/evalbench/LABEL-LOG.md)). A pilot reading, not a validated accuracy.
- **by construction**: a script planted a fault, so the right answer is known without any label.
- **provisional AI**: a model's judgment, or anything built on the 12 AI-written, unreviewed
  questions. Never a headline. Never mixed into an expert figure.

## What was measured

| What | Figure | Measured against |
|---|---|---|
| The rule-based support checker agrees with the labeller | 47 of 72 = 0.653 (95% interval 0.538 to 0.752) | expert, with the limits above |
| Claims the checker calls "supported" that the labeller also does | 40 of 41 | expert, same limits |
| Claims the labeller calls "supported" that the checker lets through | 40 of 50 | expert, same limits |
| Clean constructed patent items the checker passes | 20 of 20 | by construction |
| Planted faults in patent items the checker rejects | 18 of 20 | by construction |
| Planted faults in scientific-paper items the checker rejects, rules version 4 | 79 of 125: number 24 of 24, negation 30 of 30, added condition 25 of 30, **unit 0 of 13, name 0 of 28** | by construction |
| The same after the fix (rules version 5), on the half of the papers the rule was not shaped on, scored once | unit 6 of 6, name 12 of 12; number 12 of 12, negation 14 of 14, added condition 10 of 14; clean passed 58 of 58 | by construction; one script planted the faults of both halves |
| The LLM support judge, against the same 72 labels | version 1: kappa 0.562, bar 0.70, **failed**. Version 2, scored once on 37 held-out items: kappa 0.898 (0.740 to 1.000), 0.783 on the 26 not AI-led (0.465 to 1.000), **passed**, a point estimate. Neither scores anything | expert, same limits |
| Mean pooled Recall@10 over 12 questions: PatentFlow keyword 0.858, engine hybrid 0.897 | no engine retriever could be told apart from a PatentFlow one | provisional AI |
| Required facts matched, of 50: PatentFlow's pipeline 15, the engine's plain pipeline 5, the engine's agent 9 | **the engine lost on recall**; it used 77 s and 263 s against 2,009 s | provisional AI, matcher not audited |
| Round 2: on-topic documents over 16 questions, 1 week of applications against 11 weeks | 128 of 160 to 151 of 160; CMP 3 to 10, ceramics 4 to 9, **nanomaterials 8 to 7**; checker rate lower on 6 of 16 questions | counted by script (CPC prefix) |
| Round 2: checker version 6 on a fresh sample of 40 held-back facts, scored once | correct released 6 of 34, wrong or partly right released 0 of 5; controls, papers and 47 of 72 unchanged | AI reading; controls by construction; expert |
| Round 2: the checker on real model mistakes with the quote in the passage | overclaim caught 1 of 3; expert faults 4 of 5, correct passed 16 of 23 (AI-led labels out) | AI reading; expert, cells of 1 to 23 |
| Round 2: judge version 2 on 200 constructed items | kappa 0.887 (0.828 to 0.939); never added to the 37 | by construction |
| Round 2: claim parser on 16 unseen public file wrappers | parsed 16 of 16, amendment notes 83 of 83, **claim numbers continuous 8 of 16** | counted by script |

The rows that say the most are the losses. The checker of the build (rules version 4) let a
swapped name or a swapped unit through in a sentence-long statement, and the engine's own
answer pipeline finds a third of the facts PatentFlow's slower pipeline finds. Both were found
by measuring and both are written up ([docs/prooflayer/EVAL.md](docs/prooflayer/EVAL.md),
sections 4, 5 and 7). The first was then fixed in rules version 5: the papers were split in
two by paper before any look, the rule was written against failing tests on made-up text,
checked on one half and scored once on the other
([docs/evalbench/CHECKER-V5.md](docs/evalbench/CHECKER-V5.md)). That figure shows the rule
holds across papers. It does not show it catches the mistakes a real model makes, because one
script planted every fault. The second loss was not fixed.

Round 2 (2026-11-27) added the rows marked "Round 2". Each figure with its source, before and after, and
everything still weak: [docs/CASE-STUDY.md](docs/CASE-STUDY.md). The art unit number is still in git history;
the plan to remove it before anything goes public: [docs/HISTORY-SCRUB-PLAN.md](docs/HISTORY-SCRUB-PLAN.md).

## Run each in under ten minutes

Timings are from a clean clone of commit `f24e205` on 2026-11-26, in a fresh virtual
environment with an empty home folder, on one Linux machine with Python 3.13. The package
download cache was warm; a first download was not timed.

### Everything, once

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev,prooflayer,cloud]"      # 26 s here
.venv/bin/pytest                                        # 1179 passed, 7 skipped, 107 s here
```

The 7 skips on a new machine: 3 need a model file that is not downloaded by itself (see
ProofLayer below), 4 need private or large files that are not in the repository. With a
PostgreSQL container beside it (`bash deploy/dev/pg.sh up`) the database tests run; without it
they skip, and a skip is not a pass.

### EvalBench: no model, no key, no graphics card

```bash
.venv/bin/evalbench validate         # the dataset is intact: ends with "problems: 0"
.venv/bin/evalbench run              # scores the checker, writes one JSON file
.venv/bin/evalbench report var/evalbench/patent-chem-v1-0.1.0.reproducible.json
```

About 9 seconds for the three. The HTML page prints the expert figures only together with what
is known about the labels.

### ProofLayer: a PDF in, a passage with its page position out

```bash
.venv/bin/python -I benchmarks/prooflayer/fetch_embedder.py    # once: the 133 MB embedding model, 5 s here
.venv/bin/python -m prooflayer.api &                            # 127.0.0.1:8640, pages at /docs
curl -s -X POST --data-binary @cloud/web/e2e/fixtures/sample.pdf \
     'http://127.0.0.1:8640/v1/documents?filename=sample.pdf&wait=true'
curl -s -X POST -H 'Content-Type: application/json' \
     -d '{"query": "how hot was the oven", "mode": "hybrid", "top_k": 1}' http://127.0.0.1:8640/v1/search
```

The reply holds the passage, its page number and the box it occupies on the page. Without the
first line keyword search still works and vector search says plainly that the model is missing.
Asking a question (`POST /v1/ask`) needs a model server that speaks the OpenAI chat API; the
runs recorded here used a 9-billion-parameter model on one graphics card
([docs/prooflayer/API.md](docs/prooflayer/API.md) shows every call with its real reply).

### ProofLayer Cloud: the whole service in containers

```bash
bash deploy/stack.sh up --e2e        # database, service, worker, web server, and a scripted stand-in for the model
# open http://127.0.0.1:8650 (not "localhost"), sign up, upload a PDF, ask, open the evidence
bash deploy/e2e/run.sh               # 11 browser tests against those containers
bash deploy/stack.sh destroy
```

Needs Docker with Compose; the browser tests also need Node 22 and pnpm. `--e2e` puts a script
in the model's place, so it shows that the parts are connected and nothing about answers. For
a real model leave `--e2e` out and set `PROOFLAYER_LLM_BASE_URL`
([docs/cloud/DEPLOY.md](docs/cloud/DEPLOY.md)). The first build downloads base images and
about 800 MB of Python packages and was not timed.

### PatentFlow: the offline demo

```bash
.venv/bin/patentflow run "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?" --out var/reports
```

No key and no model. The rest is in [docs/patentflow/README.md](docs/patentflow/README.md).

## What is not here

- **No live deployment.** Files for one host exist and were checked offline. Nothing was ever
  started on a server, no certificate was ever obtained, and the GitHub workflows have never run
  on GitHub. What it would cost and the exact commands: [docs/cloud/DEPLOY.md](docs/cloud/DEPLOY.md), section 6.
- **No review by a person** of the service's security, of the pictures of the page, or of the
  12 questions. "Tested" in these pages means the named test passed, never "secure".
- **No expert relevance judgment.** Every retrieval figure is provisional.
- **No evidence from real model output for the checker's fix** for swapped names and units
  (rules version 5). It is shown by construction only. An ordinary word swapped for another
  and 5 of 30 added conditions still pass.
- **Financial filings**: a description of the work, nothing built
  ([docs/evalbench/README.md](docs/evalbench/README.md)).

The full list is [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

## Layout

```
src/prooflayer/         the engine: ingest, chunk, store, retrieve, generate, verify, agent, api
src/evalbench/          the harness; imports a system only inside adapters/
src/prooflayer_cloud/   the web service and its worker
src/patentflow/         the first application
cloud/web/              the page: React 19, TypeScript, Vite
deploy/                 Dockerfiles, compose files, the stack script, browser-test runner
datasets/               patent-chem-v1 (frozen, 72 expert labels), papers-mini-v0 (by construction only)
benchmarks/             the scripts behind every table; results as they came out
tests/                  pytest; the front end's tests are in cloud/web
docs/                   one folder per project, DECISIONS.md, LIMITATIONS.md, BUILD-REPORT.md
```

## Data and licence

Patent documents are public USPTO publications. The 15 papers are open access (13 CC BY 4.0,
2 CC0, licence read from arXiv's record for each). No confidential or unpublished material is
used. The labels are one person's own judgments of public documents, made in a personal
capacity; they are not determinations of any patent office and say nothing about patentability.

Code: MIT, see [LICENSE](LICENSE). One dependency, PyMuPDF, is under the AGPL or a paid
licence, which matters to anyone who would run the service for others
([docs/DECISIONS.md](docs/DECISIONS.md), entry 9).
