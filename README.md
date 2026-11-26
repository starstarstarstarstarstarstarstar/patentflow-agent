# PatentFlow Agent

Evidence-backed patent research that runs on your own machine, with a local model and public
USPTO data. It does two jobs:

- **Landscape research.** You ask a technical question. PatentFlow plans a search, retrieves
  patent publications, extracts technical facts, and checks every fact against a verbatim quote
  from the passage it cites.
- **Prosecution history.** You give a US application number. PatentFlow reads the examiner's
  rejections, the applicant's replies and the claim amendments from the public file wrapper, and
  reports what was rejected, over which references, what was argued or changed, and what was
  allowed. Every statement cites the paragraph it came from.

In both, a human accepts, edits or excludes each fact before a report is final, and reports
export as Markdown, HTML, CSV and JSON.

> PatentFlow produces technical research summaries. It does not give patentability, validity,
> infringement or freedom-to-operate opinions, and it is not legal advice.

![Verification and review screen: one fact with its quote, source passage and every check](docs/img/ui_review.png)

## How it works

![Pipeline: plan, retrieve, extract, verify, synthesize, human review](docs/img/architecture.png)

The model proposes; code decides. A fact reaches a report only if its quote occurs in the cited
passage and every number, unit and chemical formula in the statement is in that quote. The model
never writes a publication number, a title or an assignee. Details: [docs/architecture.md](docs/architecture.md).

## Results on real USPTO data

All numbers below come from runs on one RTX 4090 with `qwen/qwen3.5-9b` (a 9-billion-parameter
model, 6 GB) in LM Studio. Nothing was sent to a cloud model.

### Landscape benchmark: 16 questions, 8 technology areas

Corpus: every application in one USPTO weekly file (`ipa241226`, 8,116 applications).
Full table: [benchmarks/RESULTS.md](benchmarks/RESULTS.md).

| Measure | Result |
|---|---|
| Questions completed | 16 of 16 (14 on the first pass; 2 after a fix, see below) |
| Retrieved documents in an expected CPC class | 128 of 160 (80.0%) |
| Facts extracted | 2,576 |
| Quotes found in the passage they cite (independent re-check) | 2,360 of 2,576 (91.6%) |
| Facts the verifier accepts | 2,232 (86.6%) |
| Facts the verifier holds back | 344 (55 partial, 289 unsupported) |
| Median time per question | 232 s |

**Independent audit.** A second model graded 64 sampled facts from the passage text alone,
without seeing the verifier's verdict. Of the 53 the verifier accepts, 47 were graded correct,
6 partly correct and none wrong. Both facts graded wrong in the sample are ones the verifier
holds back. The "partly" cases are mostly fragments that are true but say too little on their
own, such as a clause quoted without the rest of its claim.

**The verifier was loosened once, and the change was audited.** The first version accepted
2,112 facts (82.0%) and held back many true ones whose quote was a bare range such as
`0.1% ≤Si≤0.5%`. Version 2 lets the other words of a statement come from the sentence around
the quote; numbers, units and formulas must still be in the quote. Re-scoring the stored runs
(no model calls) accepted 120 more facts. A blind audit of 40 of those graded 38 correct,
1 partly correct and none wrong; one could not be judged from the excerpt the grader was given.
Details: [benchmarks/VERIFIER-V2.md](benchmarks/VERIFIER-V2.md).

Two questions failed on the first pass: one batch of dense text overflowed the model's context
window, and one made the model run to its token limit mid-answer. Extraction now splits a batch
it cannot answer and retries the halves; both questions then completed. Their first-pass results
are kept in `benchmarks/results/first_pass/`.

### Prosecution-history test on 20 unseen applications

The fair test of the prosecution mode. Twenty applications across all eight USPTO technology
centers were chosen by a rule written down before any of them was fetched, together with the
marks; parser, prompt and verifier were frozen in a commit before the run and not changed after
it. Rule and marks: [benchmarks/prosecution/SELECTION-UNSEEN.md](benchmarks/prosecution/SELECTION-UNSEEN.md).
Full table: [benchmarks/prosecution/unseen/RESULTS.md](benchmarks/prosecution/unseen/RESULTS.md).

| Measure | Result | Mark set in advance |
|---|---|---|
| Applications completed | 20 of 20 | all: pass |
| File-wrapper documents read | 126 of 135 (9 are offered as PDF only) | |
| Facts extracted | 879 | |
| Quotes found in the passage they cite | 844 (96.0%) | at least 90%: pass |
| Facts the verifier accepts | 649 (73.8%) | at least 70%: pass |
| Accepted facts graded wrong in the blind audit | 0 of 80 (80 correct) | at most 5%: pass |
| Time for all 20 | 40 min | |

Of 20 sampled facts the verifier held back, the blind grader found 14 correct, 4 partly correct
and 2 wrong. Acceptance by technology center ranges from 64.2% (2100, computing) to 82.2% (3700).

Claim amendments are the weak kind of fact: 191 of 326 accepted, against 100 of 115 for
rejections and 117 of 134 for prior-art references. Most held-back amendment facts are true
statements that fail the word check on form: "adding" in the statement where the source note
says "Added", or "Claims 5-7 were canceled" quoted from "5. - 7. (Canceled)". These were written
up, not fixed and rerun.

### Prosecution-history test: the 3 applications the parser was tuned on

A smoke test of whether the same method works on examination records. The pass mark was set
before the runs: at least 90% of quotes found in the cited passage.
Full table: [benchmarks/prosecution/RESULTS.md](benchmarks/prosecution/RESULTS.md).

| Measure | First pass | Second pass |
|---|---|---|
| File-wrapper documents read | 19 of 22 | 19 of 22 (3 are offered by USPTO as PDF only) |
| Facts extracted | 67 | 79 |
| Quotes found in the passage they cite | 67 of 67 | 75 of 79 (94.9%), pass |
| Facts the verifier accepts | 42 (62.7%) | 68 (86.1%) |
| Claim-amendment facts accepted | 11 of 33 | 35 of 45 |
| Facts the verifier holds back | 25 | 11 (6 partial, 5 unsupported) |
| Time for all three | 4.7 min | 4.2 min |

**What changed between the passes.** USPTO marks a claim amendment letter by letter in places
(`p` + `lurality of` + `p` + `lenums ...`), and the first parser passed those fragments on and
repeated nested claim text. The parser now joins the marks and ends an amended claim with a note
the model can quote, such as `[Claim 1 as amended by this paper. Added: each of the plurality of
plenums having uniform dimensions throughout]`. The second pass took three runs, because the
model miscopied two earlier wordings of that note; all three are in
`benchmarks/prosecution/intermediate/` and the first pass is in `benchmarks/prosecution/first_pass/`.

**Independent audit of the second pass.** Of 25 sampled facts the verifier accepts, 24 were
graded correct, 1 partly correct and none wrong. Of 4 it holds back, 3 are in fact correct; the
fourth has a quote the model miscopied (`#` where the document has `§`).

The verifier counts in the second-pass column are from verifier version 3, which ignores
quotation-mark style when matching a quote ([benchmarks/VERIFIER-V3.md](benchmarks/VERIFIER-V3.md)).
Version 2, which scored the run, accepted 65 (82.3%).

![Prosecution report: rejections, the applicant's argument and the allowance, each with a citation](docs/img/prosecution_report.png)

Example: for application 18/519,290 the report shows the rejection of claims 1-9 under
35 U.S.C. 103 over Inagaki in view of Senzaki, the amendment that added "each of the plurality
of plenums having uniform dimensions throughout" to claim 1, the applicant's argument that claim 1
is then not obvious, and the examiner's withdrawal of the rejection "in light of the amendments".
The whole report is in [examples/outputs/prosecution/](examples/outputs/prosecution/).

### What these numbers do not show

- **The verifier still holds back true facts.** In the metallurgy question 79 of 252 facts are
  held back. Of the 16 held-back facts in the audit sample, 7 were graded correct. A reviewer
  has to rescue those by hand.
- **The landscape example report predates the verifier change.** It and the summaries stored for
  the 16 benchmark runs were written from version 1 verdicts. The prosecution example is current.
- **Retrieval is the weak stage.** Two questions (polishing slurries 3/10, ceramics 4/10) got
  mostly off-class documents from a one-week corpus. More weeks of text is the likely fix; it has
  not been measured.
- **Tuned numbers overstate.** The three applications the amendment note was adjusted on reach
  86.1% accepted; the 20 unseen ones reach 73.8%. Quote the unseen figure.
- **The unseen set is fast grants.** The rule takes the most recently filed 2023 applications
  that are already patented, so their files are short. Long, contested files are not covered.
- **Summary sentences are checked less than facts.** They must cite verified facts and may not
  contain numbers that are not in those quotes, but their wording is the model's. The prosecution
  example has a bad one: "The examiner rejected the application based on the grounds that Claim 1
  was amended by adding ...". The fact it cites is right; the sentence around it is not.
- **The word check is literal.** It does not treat "adding" and "Added" as the same word, which
  holds back many true amendment facts (101 of the 135 held back in the unseen set failed it).
- **Applicant replies are USPTO's OCR of scanned pages.** Quotes are checked against that OCR text.

## EvalBench: an expert-labelled benchmark (harness built, labels pending)

None of the audit grades above comes from a human expert: the samples were graded by a second
model. [EvalBench](docs/evalbench/README.md) is the part of this repository built to change
that: a frozen corpus of 325 published applications, 200 "does this quote support this
statement?" items, a blind labelling page for a patent expert, and a harness that writes a JSON
result and an HTML report.

**No expert label exists yet, so EvalBench reports no performance number.** Every performance
cell reads "awaiting expert labels".

```bash
evalbench validate      # dataset checks: schema, checksums, labels
evalbench run           # no model, no key, no GPU -> var/evalbench/*.reproducible.json
evalbench report var/evalbench/patent-chem-v1-0.1.0.reproducible.json
```

The labels will be the author's own judgments of public documents, made in a personal capacity.
They are not USPTO determinations and say nothing about patentability.

More: [what it is and how to run it](docs/evalbench/README.md) ·
[decisions](docs/evalbench/SPEC.md) · [audit of PatentFlow](docs/AUDIT.md) ·
[roadmap](docs/ROADMAP.md).

### A second kind of document: scientific papers

The benchmark and the engine are not tied to patents. [`datasets/papers-mini-v0`](datasets/papers-mini-v0/README.md)
holds fifteen open-access arXiv papers (CC BY 4.0 or CC0, licence read from arXiv's own record
for every paper), parsed by the engine's PDF parser, with 250 support items in 125 pairs: a
statement that repeats its quote, and the same statement with one planted fault (a number, a
unit, a name, a "not", an added condition). A script made them, so the right answer is known
**by construction. No person and no model labelled anything.**

On these items the rule-based checker passes 125 of 125 clean statements and rejects 79 of 125
planted faults: every wrong number (24 of 24) and every flipped "not" (30 of 30), 25 of 30 added
conditions, and **none of the 28 swapped names and none of the 13 swapped units**. Why, and why
the patent controls did not show it: [`docs/prooflayer/EVAL.md`, section 7](docs/prooflayer/EVAL.md).
What the parser gets wrong on papers (page headers inside sentences, reference lists with no
heading, formulas): [`docs/prooflayer/INGEST-LIMITS.md`, section 6](docs/prooflayer/INGEST-LIMITS.md).

### Financial filings: what a third kind of document would need (not built)

Nothing below exists in this repository; it is the list of work, so nobody takes the paragraph
for a feature. The source would be company filings on SEC EDGAR, which are public, but EDGAR's
access rules ask each client to say who it is and to keep to a request limit, so that has to be
read and decided before the first download. Filings are HTML with tagged numbers (inline XBRL),
not PDF, so the engine would need an HTML parser that fills the same `Document` model, and most
of the content is tables: a figure means nothing without its row label, its column header, the
period ("2023" against "2022") and the scale line ("in millions"). The tags would give something
neither patents nor papers have: for each number, a machine-readable value, unit, period and
scale, so support items could be made by construction with faults that matter in finance (the
right number from the wrong year, thousands for millions, a loss printed in brackets read as a
gain). The checker would need all of that first. Today it compares numbers as printed, knows
eleven units from battery chemistry, and has no idea of a period or a scale; and the papers
dataset has already shown that it lets a swapped name through in a long sentence, which in a
filing is the wrong company or the wrong line item. Until that is built and measured, no claim
about financial documents is made here.

## What it guarantees

- **No invented references.** Publication numbers, titles, assignees, inventors and text come
  only from the data provider. The model never writes them.
- **Every reported fact has a verbatim quote** that occurs in the cited passage of the cited
  document, and every number (with its sign), unit and chemical formula in the statement
  appears in that quote. The statement's other words must be in the quote or in the sentence
  around it; a fact accepted the second way carries a warning to read the passage. Facts that
  fail go to an "uncertainty flags" section, not the findings.
- **Synthesis sentences must cite facts**, and sentences containing numbers that are not in the
  cited quotes are dropped.
- **A model judge can only downgrade** a fact, never upgrade one.
- **Human review gates the final report.** Reviewer edits are re-verified against the original
  quote, so an edit cannot push an unsupported statement into an approved report.
- **Offline data is labelled as such** in every run, warning and report.
- **Retrieved text is treated as untrusted data.** Prompts wrap document text as escaped JSON with
  explicit rules not to follow instructions found inside documents.
- **One bad passage cannot fail a run.** A batch the model cannot answer is split and retried; a
  single passage that still fails is skipped with a warning.

## Data sources

| Source | What it is | Full text | Needs |
|---|---|---|---|
| `uspto_bulk_xml` (primary) | Weekly USPTO pre-grant publication full text (ODP product `APPXML`, `ipaYYMMDD.zip`, about 200 MB a week), parsed into a local SQLite FTS5 index | yes | ODP API key, or files placed by hand |
| `patentflow prosecution` | The public file wrapper of one application: Office actions, applicant remarks and claim sets that USPTO offers as XML | yes | ODP API key |
| `uspto_odp` | USPTO Open Data Portal application search (metadata only: titles, applicants, dates); enriched with text from the bulk index when present | only via bulk index | ODP API key |
| `offline` | 10 real public sodium-ion anode documents with short verbatim excerpts, for demos and tests | excerpts only | nothing |
| `patentsview` | Retired in 2026; kept as a stub that refuses to run | n/a | n/a |

See [docs/data-sources.md](docs/data-sources.md) for the details, the API key steps and what is
not used (no scraping of unsupported sites, no unpublished or confidential USPTO material).

## Quick start (offline demo, no keys, no model)

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
patentflow run "What anode materials and synthesis conditions are disclosed for sodium-ion batteries?" --out var/reports
patentflow runs                      # find the run id
patentflow review RUN_ID -v          # see each fact, its quote and every check
patentflow review RUN_ID F_xxxx excluded --note "background art"
patentflow approve RUN_ID --out var/reports
```

The finished example from exactly this flow is in [examples/outputs/](examples/outputs/).

## Real data, start to finish

These commands were run as written on 2026-11-20. You need a free USPTO Open Data Portal key
(steps in [docs/data-sources.md](docs/data-sources.md)) and LM Studio with `qwen/qwen3.5-9b`.

```bash
export USPTO_ODP_API_KEY=...                      # never commit it

# 1. One week of published applications: 207 MB, downloaded in 4 s
patentflow pgpub-list --from 2026-11-01 --to 2026-11-20
patentflow pgpub-download --file ipa261119.zip

# 2. Index the part you care about: 185 applications in 43 s
patentflow ingest-bulk data/uspto_bulk/ipa261119.zip --keep "atomic layer deposition"

# 3. Load the model (16k context) and point PatentFlow at it
lms load qwen/qwen3.5-9b --context-length 16384 --gpu max
export PATENTFLOW_PROVIDER=uspto_bulk_xml PATENTFLOW_LLM_BACKEND=openai_compatible
export PATENTFLOW_MAX_DOCUMENTS=10 PATENTFLOW_PASSAGES_PER_DOCUMENT=15 PATENTFLOW_LLM_MAX_TOKENS=6000

# 4. Ask
patentflow run "What ALD precursors and temperatures are disclosed for high-k dielectric films?" --out var/reports
```

A report from this question on the benchmark corpus (10 documents, 54 facts, 49 verified, 115 s)
is in [examples/outputs/live/](examples/outputs/live/). Leave out `--keep` to index a whole week
(about 8,000 applications and a 3 GB index).

## Prosecution history

```bash
export USPTO_ODP_API_KEY=... PATENTFLOW_LLM_BACKEND=openai_compatible PATENTFLOW_LLM_MAX_TOKENS=6000
patentflow prosecution 18519290 --out var/reports
```

The command lists the application's file wrapper, downloads the Office actions, applicant remarks
and claim sets that USPTO offers as XML, and runs them through the same extract, verify and
review steps. Requests are spaced out and cached under `var/cache/file_wrapper/`, so a second
run of the same application makes no requests. Documents offered as PDF only are listed in the
report as not read.

## Local models

The pipeline talks to any OpenAI-compatible server. Small local models need two things that are
easy to miss, both found the hard way on real data:

- **Send a JSON schema, and keep it simple.** Qwen 3.5 in LM Studio writes reasoning text until
  it runs out of tokens unless the request carries `response_format: json_schema`. If that schema
  contains `maxLength` or `pattern`, LM Studio silently drops the whole constraint. PatentFlow
  strips those keywords before sending and enforces them itself afterwards.
- **Cap every list.** Without `maxItems` the model can repeat one list item until the token limit.

See [docs/local-models.md](docs/local-models.md).

## API and UI

```bash
patentflow serve                     # FastAPI on http://127.0.0.1:8000 (docs at /docs)
patentflow ui                        # Streamlit on http://localhost:8501
```

The UI has five screens: Research (new question), Results (documents, plan, stage log),
Analysis (charts and the comparison table), Verification & review (every fact with its quote,
passage and check results; accept, edit or exclude), and Report & export (approve and download).

| Results | Analysis |
|---|---|
| ![Results screen](docs/img/ui_results.png) | ![Analysis screen](docs/img/ui_analysis.png) |

## Reproducing the numbers

```bash
python benchmarks/run_benchmark.py            # 16 landscape questions -> benchmarks/RESULTS.md
python benchmarks/prosecution_test.py         # 3 applications -> benchmarks/prosecution/RESULTS.md
python benchmarks/prosecution_select.py       # pick the unseen set by the written rule
python benchmarks/prosecution_test.py --set unseen   # 20 applications -> benchmarks/prosecution/unseen/
python benchmarks/audit_tools.py samples      # blind sample for an independent grader
python benchmarks/audit_tools.py merge        # grades -> benchmarks/audit/grades.json
python benchmarks/rescore.py --report         # re-score stored runs after a verifier change
patentflow eval                               # change detector: verifier on 40 AI-labelled items (offline)
```

`patentflow eval` scores the verifier against 40 items whose labels were written by an AI.
Its figures (precision 0.909, recall 1.000) are provisional, pending expert verification. They
show whether a code change altered the verifier's behaviour, not how good the verifier is.

The audit sample hides the verifier's verdict from the grader; the grader's instructions and
every grade with its reason are in [benchmarks/audit/](benchmarks/audit/).

## Tests

```bash
pytest
ruff check src tests ui
```

## Layout

```
src/patentflow/
  schemas.py           data contracts
  config.py            settings from env / .env
  providers/           offline, uspto_bulk (Red Book), st96, pgpub_download, uspto_odp, http
  prosecution/         file-wrapper download, ST.96 Office-action and claims parsing, run builder
  retrieval/index.py   SQLite FTS5 BM25 index
  llm/                 OpenAI-compatible client, deterministic mock, prompts
  pipeline/            orchestrator (state machine), verification, synthesis, review
  storage/db.py        run persistence (SQLite)
  reports/render.py    Markdown, HTML, CSV, JSON
  api/main.py          FastAPI
  evaluation/metrics.py
  cli.py
ui/streamlit_app.py
benchmarks/            query set, harnesses, results, blind audit
eval/verification_set.jsonl
data/fixtures/sodium_ion_anode_snippets.json
docs/                  architecture, data sources, Fedora setup, local models, AUDIT, ROADMAP
src/evalbench/         benchmark harness (imports patentflow in one adapter file only)
ui/evalbench_label.py  blind labelling page
datasets/patent-chem-v1/  frozen corpus, support items, labelling guide, draft questions
docs/evalbench/        EvalBench README, SPEC, debugging notes
src/prooflayer_cloud/   web service: sign-in, roles, ownership, rate limits, uploads, a job queue and its
                       worker (docs/cloud/SPEC.md, docs/cloud/JOBS.md)
cloud/web/              the front end: React + TypeScript, typed against the service's OpenAPI schema;
                       sign in, upload, ask, evidence inspector (docs/cloud/WEB.md); for an admin,
                       the evaluation dashboard (docs/cloud/DASHBOARD.md) and the cost and latency
                       screen (docs/cloud/OBSERVABILITY.md)
examples/outputs/      offline demo, a real landscape report, a real prosecution report
```

## License

MIT. See [LICENSE](LICENSE).
