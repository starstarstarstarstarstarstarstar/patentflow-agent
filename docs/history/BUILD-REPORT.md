# Build report: the 23-step portfolio build of 2026-11-26

Written by step 23, the last step, which built nothing new in the three projects. Its job was to
check the other 22 and to say plainly what stands. Branch `portfolio-build`, local, **not
pushed, nothing deployed**. Front page: [README.md](../../README.md). Every weakness in one place:
[LIMITATIONS.md](../LIMITATIONS.md).

## 1. The short version

- All 22 steps reported DONE. I checked one claim of each against the repository as it is now.
  **22 of 22 held.** Four held with a condition, written in section 3.
- A clean clone of the branch, in a fresh virtual environment with an empty home folder,
  installs, passes **1179 tests with 7 skipped**, runs `evalbench validate`, `run` and
  `report`, builds the page, starts the containers and passes **11 of 11 browser tests**.
- What does not stand is not a failed step. It is what the steps measured: **the engine's own
  answer pipeline finds 5 of 50 required facts where PatentFlow's finds 15, and the checker
  lets every swapped name (0 of 28 caught) and every swapped unit (0 of 13) through** in
  sentence-long statements. Both are written up and neither is fixed.
  *Note, 2026-11-26, after this report: the second one was fixed in rules version 5 and scored
  once on held-out papers, by construction only. See section 4, item 1.*
- The one human-labelled figure rests on 72 labels from one labeller with known faults. It is
  a pilot reading. No person has reviewed the service's code, its security or its page.
- One thing is left for the owner: the live deployment (section 8). My advice is not to do it
  yet, and section 8 says why.

## 2. Step by step: the verdict, one number, and what I checked

"Checked" means a command was run in this step against the repository as it is today. Where it
says "from the stored file", the run itself needs the model and was not repeated.

| Step | What it built | Verdict | One number | Checked in step 23 |
|---|---|---|---|---|
| 01 | Expert figures print only with the label limits beside them | DONE | accuracy 0.653 on n = 72 (expert, pilot) | Recomputed from the label file: 47 of 72, 40 of 41, 40 of 50, controls 20 of 20 and 18 of 20. Holds |
| 02 | 12 questions frozen, 12 judging pools | DONE | 225 pool documents then | Counted at commit 700ec67: 225. Today 322 after step 11's top-ups. Holds |
| 03 | LLM support judge, calibrated against the labels | DONE (the judge FAILED) | kappa 0.562, bar 0.70 | Kappa recomputed by hand: 0.562 on 72, 0.426 on 56. Holds |
| 04 | Relevance judge over the pools | DONE | 225 pairs graded, 53 with grade 2 | Counted at commit 024206e. Holds; 322 pairs today |
| 05 | Recorded runs with the model | DONE | 15 of 50 required facts (provisional) | From the stored file: 15 of 50, 1,974.1 s, 543,884 prompt tokens. Holds; not rerun |
| 06 | Run registry, `evalbench compare` | DONE | checker v3 to v4: 44 to 47 of 72, p = 0.25 | `evalbench compare` run again, and both checker versions run fresh. Holds |
| 07 | Engine specification, data model, 11 interfaces | DONE | 75 new tests | 56 + 5 + 11 + 3 collected from four files unchanged since. Holds |
| 08 | Checker moved into the engine; optional judge | DONE | 121 of 200 `supported`, same as before the move | `second_opinion_effect.py` run again: every row the same. Holds |
| 09 | PDF, text and patent XML parsing, OCR | DONE | 3 papers: 17, 27, 6 pages; 5, 0, 3 tables | Parsed again: pages, characters, block kinds, tables the same. Last four fields of each line not recounted |
| 10 | Chunking, SQLite and PostgreSQL stores | DONE | 214 chunks, 0 not at their spans | SQLite half rerun: 214, 188 of 203 first. **PostgreSQL half (180 of 203) not rerun** |
| 11 | Keyword, vector, hybrid retrieval, reranker | DONE | hybrid 0.897 mean pooled Recall@10 (provisional AI) | Seven of eight figures recomputed without EvalBench's scoring code. **`pl_keyword_pg` 0.778 not rerun** |
| 12 | Answers with quotes, checked | DONE | engine 5 of 50 against PatentFlow 15 (provisional) | The no-model check rerun: 12, 19, 23, 27, 34 of 50 at 8 to 80 chunks, to the character. 5 and 15 read from stored files |
| 13 | LangGraph agent | DONE | agent 9 of 50 against 5, for 69 model calls against 12 | Replay of the 36 stored traces: 9, 9, 6 first pass, 13 extra rounds on 10 questions. Holds |
| 14 | Engine HTTP API | DONE | 12 routes | Schema built in process: 12 routes, 11 document a 422. I also started it in the clean clone: upload and search answered |
| 15 | PatentFlow on the engine | DONE | same verdict on 200 of 200 items | `patentflow_on_engine.py` rerun by the checker and by me: 200 of 200; 24 against 25, 47 against 42. Holds |
| 16 | Papers dataset, planted faults | DONE | 79 of 125 planted faults rejected (by construction) | Recounted on all three code paths: 79 of 125; unit 0 of 13, name 0 of 28. Holds |
| 17 | Service core: sign-in, roles, ownership, limits | DONE | 7 faults found by a second AI read, all fixed | Tokens are 32 random bytes, no JWT library imported or declared. Holds |
| 18 | Uploads, job queue, worker | DONE | 8 faults found by a second AI read, 7 with a test | The claim compiles to ONE statement with `FOR UPDATE SKIP LOCKED`. **The race (218 against 60 claims) not rerun** |
| 19 | The page | DONE | 34 page tests then | 34 in four files unchanged since; 57 today, all pass. Holds |
| 20 | Evaluation dashboard | DONE | 3 rules held twice each | The no-arithmetic test passes. **Condition: the file counts two lists with `len()`**, which the test does not forbid |
| 21 | Tracing, logs, cost and latency | DONE | 24 new tests | A model with no price returns "unknown", never 0; no API model is listed. Holds. The step could not place 1 of its 24 tests: all 24 are in its two new files |
| 22 | Containers, CI, browser tests, deployment files | DONE | 11 of 11 browser tests | **I ran it again from a clean clone: 11 of 11.** Condition: `config --prod` is valid only once the password line is filled; the page said "with the example values" and is corrected |

### Claims I could not confirm

- **Anything that needs the model.** The recorded runs (15, 5 and 9 of 50; times; tokens), the
  live looks (step 12's four questions, step 14's two `ask` calls, step 18's four answers, step
  21's 11.8 s and 4.2 s). The stored result files say what the reports say. The runs were not
  repeated.
- **Two PostgreSQL figures:** step 10's 180 of 203 and step 11's 0.778. The PostgreSQL tests
  themselves ran and passed in this step; these two measurements were not repeated.
- **Step 18's fault experiments:** 218 claims for 60 jobs without `SKIP LOCKED`, the worker
  killed with `kill -9`, three jobs refused in 1.54 s by the breaker.
- **Step 22's one-time observations:** the forged `X-Forwarded-For` that was not counted, the
  read-only file system, the user ids inside the containers, no password in a log.
- **Every "looked at by an AI" picture.** I looked at two things myself: the report page from
  the clean clone and the six diagrams.
- **The test count at the end of each step** (422 at the start, up to 1186). Only today's
  count was run: section 4.
- **The server prices** in the deployment page, and step 01's line about the GitHub run list.

## 3. What works, and how that was verified

### From a clean clone (commit `f24e205`, 2026-11-26)

Clone into an empty folder, a fresh virtual environment, four environment variables, an EMPTY
home folder (no model cache, no configuration). Logs: `var/pq/portfolio-build/steps/23.clean/`.

```
$ git clone --branch portfolio-build ... && python3.13 -m venv .venv
$ .venv/bin/pip install -e ".[dev,prooflayer,cloud]"          exit 0, 26 s (download cache warm)
$ .venv/bin/pytest -rs
SKIPPED [1] tests/test_artsearch.py:265: could not import 'faiss': No module named 'faiss'
SKIPPED [1] tests/test_evalbench_denylist.py:93: private deny-list not present on this machine (expected in CI)
SKIPPED [1] tests/test_evalbench_support_items.py:277: the private run database var/patentflow.sqlite3 is not here
SKIPPED [1] tests/test_evalbench_support_items.py:306: the weekly file ipa241226.zip is not here
SKIPPED [2] tests/test_prooflayer_retrieve.py:290: the embedding model is not on this machine: BAAI/bge-small-en-v1.5 is not in the Hugging Face cache
SKIPPED [1] tests/test_prooflayer_retrieve.py:366: reranker NOT INSTALLED: cross-encoder/ms-marco-MiniLM-L-6-v2 is not in the Hugging Face cache (run benchmarks/prooflayer/fetch_reranker.py)
1179 passed, 7 skipped in 107.08s (0:01:47)
$ .venv/bin/evalbench validate --dataset datasets/patent-chem-v1
problems: 0
$ .venv/bin/evalbench run --dataset datasets/patent-chem-v1 --out var/evalbench/ci.reproducible.json
expert    n=72 accuracy=0.653
controls  clean passed 20 of 20, planted faults rejected 18 of 20 (by construction)
labeller  caught 3 of 6 planted faults found only by reading (0 in the first pass); AI-led labels 16 of 72
judge     FAIL (provisional AI, scores nothing): kappa 0.562 on n=72, 0.426 on the 56 labels not AI-led; needs 0.70 on both; gap to retest not measurable
retrieval awaiting expert labels
retrieval PROVISIONAL AI, uncalibrated judge, not a result: mean pooled Recall@10 keyword_question 0.858, keyword_planned_terms 0.775; 322 of 322 pooled pairs judged
written   var/evalbench/ci.reproducible.json
$ .venv/bin/evalbench report var/evalbench/ci.reproducible.json --out var/evalbench/ci.report.html
written   var/evalbench/ci.report.html
$ .venv/bin/evalbench validate --dataset datasets/papers-mini-v0
problems: 0
$ ruff check ... ; ruff format --check ... ; python -m evalbench.denylist
All checks passed!
246 files already formatted
tracked files scanned: 573; findings: 0
```

The report page was opened in a headless browser and read: the expert table appears inside the
box "Read these beside the expert score", with the limits in it, and shows 65.3% (53.8% to
75.2%), 97.6% of 41, 80.0% of 50.

The page, as the CI job `web` does it:

```
pnpm install --frozen-lockfile   exit 0
pnpm run check:api               exit 0     (generated types match the service's schema)
pnpm run typecheck               exit 0
pnpm run test                    Test Files 6 passed (6)   Tests 57 passed (57)
pnpm run build                   built in 946ms
pnpm run check:bundle            checked 3 files, 288468 characters; findings: 0
```

The containers and the browser tests against them:

```
$ bash deploy/stack.sh up --e2e          exit 0, 74 s (image layers already built on this machine)
prooflayer-db-1 (healthy)  prooflayer-model-1 (healthy)  prooflayer-service-1 (healthy)
prooflayer-web-1 (healthy) 127.0.0.1:8650->8080   prooflayer-worker-1 (healthy)   prooflayer-init-1 Exited (0)
$ bash deploy/e2e/run.sh
  11 passed (7.3s)
rows in chunk_vectors: 2
$ bash deploy/stack.sh destroy           exit 0: containers, both volumes and the network removed
```

Memory at that moment, one reading: worker 526 MiB, service 131 MiB, database 74 MiB, web 25 MiB.
The "model" in that run is a script. The tests show that the parts are connected and nothing
about answers.

### Found by the clean clone, and closed in this step

**On a new machine vector and hybrid search did not work, and no command in the repository
fixed that.** The engine never downloads a model (on purpose), the worker image fetches its own
copy at build time, and nothing did the same for a person running the engine directly. The
engine said so clearly (`embedder_unavailable`; "Keyword search still works"), so this was a
missing step, not a silent fault.

New: `benchmarks/prooflayer/fetch_embedder.py`. Python's standard library only, the same
revision and SHA-256 checksums as `deploy/app.Dockerfile`. Run in the clean clone with the empty
home folder:

```
$ python -I benchmarks/prooflayer/fetch_embedder.py        5.43 s, exit 0, both files fetched and checked
$ pytest tests/test_prooflayer_retrieve.py -rs             19 passed, 1 skipped (the optional reranker)
$ python -m prooflayer.api ; upload sample.pdf             "pages":2,"chunks":2,"vectors":2,"warnings":[]
$ POST /v1/search {"query": "how hot was the oven", "mode": "hybrid"}
  -> the passage "... cured at 180 degrees Celsius for 45 minutes in a small test oven ..." with page_number 1 and a bbox
```

### After this step's changes (the working folder, PostgreSQL container up)

The pasted output is in section 10 of this report: 1192 passed, 0 skipped.

## 4. What does not work, or is weaker than it looks

Measured, written up, not fixed. Detail and more in [LIMITATIONS.md](../LIMITATIONS.md).

1. **The checker misses swapped names and units**: 0 of 28 and 0 of 13 on the papers, by
   construction. The 20 patent controls could not show it (their statements are 2 or 3 words
   long). This is the most important finding of the build, because the checker is the product.
   *Note, 2026-11-26, after this report: closed in rules version 5, by the method of section
   9, step 2. The papers were split by paper first (8 development, 7 held out). Rejected, by
   construction: unit 7 of 7 and name 16 of 16 on the development half, 6 of 6 and 12 of 12
   on the held-out half, scored once. No clean item newly rejected, no verdict moved on the
   200 patent items, 47 of 72 unchanged. Both halves were made by the same planting script,
   so the held-out figure shows the rule holds across papers, not across the mistakes a real
   model makes. An ordinary word swapped for another still passes, and 5 of 30 added
   conditions still pass. [evalbench/CHECKER-V5.md](../evalbench/CHECKER-V5.md).*
2. **The engine's answer pipeline has low recall**: 5 of 50 against PatentFlow's 15
   (provisional). More chunks did not help. The agent reached 9 for 5.8 times the model calls.
3. **The LLM judge failed its calibration** (kappa 0.562, 0.70 needed). No model-graded figure
   may be used as a score.
   *Note, 2026-11-26, after this report: a second version of the judge passed the same mark on
   a held-out half, with wide intervals. Its labels still score nothing. See section 12.*
4. **No engine retriever was told apart from PatentFlow's**, and the reranker leaned to a loss.
5. **The PDF parser has no accuracy figure.** Tables, formulas and page headers come out wrong
   in known ways.
6. **A fault got through 11 passing browser tests** in step 22 (the worker had no embedding
   model). It was found by looking. The run now counts vectors, but the lesson stands: a
   passing page proves less than it seems.
7. **The expert figure is a pilot reading.** 72 labels, one labeller, 0 of 6 reading-only
   planted faults caught at first, 16 labels AI-led, rules shaped on 7 of the source documents.

## 5. Decisions taken on the owner's behalf

The 22 reports record 193 decisions under "Decisions taken", each with its reason
(`var/pq/portfolio-build/steps/NN.report.md`), and `docs/DECISIONS.md` has 33 long entries.
Below are the ones the owner may want to reverse or should know about. A decision that is only
a detail of the code is not repeated here.

**Data and evaluation**

- The 12 AI-written questions were frozen without item-by-item expert review (the owner's
  instruction). Every figure built on them is marked provisional (step 02).
- The judge's pass bar is kappa 0.70 on all 72 labels AND on the 56 that are not AI-led (03).
- The judge is the same 9B model that wrote the system outputs it judges; said in JUDGE.md (03).
- The relevance judge reads whole documents in parts and a grade 2 needs a quote that code
  finds (04). No negative control was run for it.
- Pools were added to (225 to 322 pairs), not rebuilt, and the dataset version was not bumped,
  although the handoff said a correction is a new version. Reason given: a top-up adds
  documents and changes none (11). **For the owner to confirm or undo.**
- The checker was NOT changed after the papers showed its two blind spots, because a rule
  shaped and scored on the same 125 faults would prove nothing (16).
- The text of 15 arXiv papers is in the repository (CC BY 4.0 and CC0). One of them carries the
  word "CONFIDENTIAL" in a page header of its public PDF. Kept (16). **For the owner to decide.**
- `con-E037` is left out of the labeller attention check; three labels known to be wrong stay
  in the key, marked on the report page (01).

**Engine**

- PyMuPDF for PDF. It is AGPL or a paid licence; two of its dependencies state no licence, not
  verified (09, DECISIONS 9). **This matters before anyone else is given access to a running
  service.**
- PostgreSQL keyword ranking is `ts_rank`, not BM25 (10).
- The reranker stays off (11). The 24-chunk variant did not become the default (12).
- LangGraph for the agent, with the note that a plain loop would do the same work (13,
  DECISIONS 20).
- The engine's own API has no sign-in and keeps ingest records in memory (14).
- PatentFlow now runs on the engine by default (two settings, both `on`). The rule for that
  default was written before the results; the results did not show the engine path better
  (15). Setting either to `off` gives the old path.

**Web service**

- Tokens are random strings in the database, not JWTs (17, DECISIONS 24).
- A refresh token used twice ends the session with no grace period. The first version allowed
  10 seconds; the second AI read called that a fault and it was removed (17).
- Another user's id and a missing id both answer 404 (17).
- **One file of the service imports `evalbench`**, against a rule step 17 had written and
  tested. The test was edited to say so (20, DECISIONS 30). **For the owner to confirm or undo.**
- The circuit breaker is a small class of our own, not a library (18, DECISIONS 27).
- The upload is the raw request body, kept on local disk under its checksum (18).
- No API model is in the price file, so a paid model would show as "unknown" cost (21).
- Compose on one host with Caddy; one Dockerfile for service and worker (22, DECISIONS 32).
- Server prices in the deployment page were read by a tool and checked by nobody (22).
- Work given to helpers: the cost screen (21) and the first draft of SECURITY.md (22) were
  written by a sub-agent and then checked by the step.

**This step (23)**

- The clean clone was made under `~/.cache/`, not `/tmp`: `/tmp` is a RAM disk with 9 GB free.
  It is deleted at the end.
- The home folder was EMPTY for the Python part of the check, to see what a stranger's machine
  would do. That is how the missing model step was found.
- The three checkers of section 2 were sub-agents with read-only rules. I reran 10 of their 22
  commands myself (steps 02, 06, 08, 15, 16, 17, 18, 20, 21, 22) and got the same output, and
  reran step 22's main claim in full. The other 12 verdicts rest on their pasted output.
- The front page was rewritten around the three projects. What it used to say about PatentFlow
  moved word for word to `docs/patentflow/README.md`.
- `docs/architecture.md` was renamed to `docs/patentflow/PIPELINE.md`, because
  `docs/ARCHITECTURE.md` and `docs/architecture.md` are one file on a Mac or on Windows.
- A new script, `benchmarks/prooflayer/fetch_embedder.py` (above). No new dependency.
- A new test file, `tests/test_docs_front.py` (6 tests): the front pages exist, their relative
  links lead to files, no long dashes. Seen failing (4 of 6) before the pages were written.
- Two stale lines in `docs/evalbench/README.md` were corrected (it said pool top-ups were not
  built and that a retest was coming), and the sentence about a dropped release gate was
  removed, as the owner asked.
- The handoff was shortened as the contract requires (124 to 98 lines; the text moved to the
  archive word for word).

## 6. What was never run

- **Any deployment.** No server, no domain, no certificate, no HTTPS, no secure cookie over a
  real name.
- **Both GitHub workflows.** Linted only. The branch was never pushed.
- **A real model behind the containers, and a real model through the page.**
- A person: on the code, on the security, on the page, on the 12 questions.
- Load, several workers, a reboot, a restore from a backup, a full disk, an image scan, arm64.
- Langfuse and an OTLP collector (nothing was ever sent anywhere).
- OCR on a real scan. The parser on a weekly patent XML file.
- Chunk size and overlap; HNSW against exact search; the hybrid retriever for PatentFlow's
  passage choice; the agent's "extra rounds with no rewrite" control.
- All 12 questions with 3 repeats for PatentFlow on the engine.
- Python 3.11 and 3.12 (named in CI, not run in this check).
- A cold install and a cold image build (both had warm caches in this check).
- Anything for financial filings.

## 7. Where things stand on the machine

- Branch `portfolio-build`, local. Nothing pushed. `benchmarks/finetune/` is untracked and was
  not touched.
- Running: the docker container `prooflayer-pg` on 127.0.0.1:8632, left up as before. The
  compose stack is down and its volumes are deleted. Images `prooflayer-*:local` are on disk
  (about 3.2 GB). No server, no worker, no model loaded.
- The clean clone under `~/.cache/prooflayer-step23/` was deleted at the end of this step.

## 8. The one thing left for the owner: the live deployment

**My advice: do not deploy this to the open internet yet.** Push the branch to the private
repository first and let the workflows run (step 1 of section 9). Reasons, all from this
build's own findings:

- **Sign-up is open to anyone and cannot be switched off.** There is no setting for it. A
  stranger can register (the limit is 5 sign-ups per address per minute), upload 500 MiB per
  account, and ask questions.
- **Every question a stranger asks is a model call you pay for.** The host has no GPU, so the
  worker must call a paid model. The limits are per account and per address; there is no
  spending cap.
- **A stranger's PDF is parsed with the worker's rights**, with no sandbox. The worker holds
  the database password and can read every user's uploads.
- **Nobody has reviewed the security.** Two AI readings found 15 faults in two parts. The rest
  was read once.
- **PyMuPDF's licence is the AGPL.** Letting other people use the running service brings its
  terms into play: the source they interact with has to be offered to them, or a licence
  bought. The repository is private today.
- HTTPS, the certificate and the secure cookie were never run even once.

If the goal is something a hiring manager can click, a recorded walk through the page on this
machine with the real model shows the same thing and exposes nothing.

### If you deploy anyway

**Cost per month** (read by a tool from the providers' pages on 2026-11-26, checked by nobody;
look again before paying):

| Item | Price |
|---|---|
| Hetzner CX23 (2 vCPU, 4 GB, 40 GB) | EUR 5.99 before VAT; shown as unavailable on the day it was read |
| Hetzner CX33 (4 vCPU, 8 GB, 80 GB) | EUR 8.99 before VAT; shown as unavailable on that day |
| DigitalOcean Basic (2 vCPU, 4 GB, 80 GB) | USD 24.00; backups 20 to 30 percent more |
| A domain name | not looked up |
| **The model** | **not known.** Depends on the provider and the use. No figure was measured or read. This is the part that can grow without limit |

Whether 4 GB is enough was not measured. One reading with almost no load: about 760 MiB for all
containers.

**What it exposes:** ports 22, 80 and 443 of one host. A public sign-up page. An upload
endpoint that parses PDFs. Your model account, through the worker. The uploads and the database
on one disk with no copy unless you make one.

**Before the first start**

1. Point the domain's DNS A record at the host. Without it no certificate can be obtained.
2. Decide the licence question for PyMuPDF.
3. Put a spending limit on the model account at the provider, since the service has none.

**Exact commands** (from [cloud/DEPLOY.md](../cloud/DEPLOY.md) section 6; package names as on
Ubuntu 24.04; **never run by this project**):

```bash
# once, as root on the host
apt-get update && apt-get install -y docker.io docker-compose-v2 git ufw
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw enable
git clone <the repository's address> /opt/prooflayer        # a private repository needs a read-only deploy key
install -m 700 -d /etc/prooflayer
install -m 600 /opt/prooflayer/deploy/prod.env.example /etc/prooflayer/prod.env
nano /etc/prooflayer/prod.env        # every line: POSTGRES_PASSWORD (openssl rand -hex 24), PROOFLAYER_DOMAIN,
                                     # PROOFLAYER_PUBLIC_ORIGIN, PROOFLAYER_COOKIE_SECURE=true, the admin's email
                                     # and password, PROOFLAYER_LLM_BASE_URL, PROOFLAYER_LLM_MODEL, PROOFLAYER_LLM_API_KEY

# start, and after every update
cd /opt/prooflayer && git fetch --tags origin && git checkout --detach <commit or tag>
bash deploy/stack.sh up --prod
bash deploy/stack.sh status

# a copy of the data
docker exec prooflayer-db-1 pg_dump -U prooflayer -Fc prooflayer > /root/prooflayer-$(date +%F).dump
docker run --rm -v prooflayer_uploads:/data:ro -v /root:/out alpine tar czf /out/uploads-$(date +%F).tgz -C /data .

# stop (keeps the data) / stop and delete everything
bash deploy/stack.sh down
bash deploy/stack.sh destroy
```

The deploy workflow (`.github/workflows/deploy.yml`) does the three "start" lines over SSH. It
is started by hand, needs four repository secrets, and has never run.

## 9. The next three steps I would take

1. **Push the branch to the private repository and get the six CI jobs green.** It costs
   nothing new, it is reversible, and it is the largest piece of "never run" that can be closed
   in an hour. Expect the first run to fail on something small: the browser download for
   Playwright, a timeout on a slow runner. Needs the owner's word, because the standing rule is
   no push unless asked.
2. **Fix the checker's two blind spots, measured properly.** Split the 15 papers in two by
   paper. Shape a rule for names and units on one half, score it once on the other half, keep
   20 of 20 and 18 of 20 on the patent controls and the 47 of 72, bump the rules version. This
   needs no label and no model, and it is the finding a reader of this repository will care
   about most: the build found a real weakness in its own core, by construction, and the
   natural next commit closes it with a held-out number.
   *Done 2026-11-26: [evalbench/CHECKER-V5.md](../evalbench/CHECKER-V5.md). Read its "Limits"
   before quoting the held-out number.*
3. **Put the real model behind the containers and through the page once, and record it.**
   Every browser test and every picture so far used a script in the model's place. One run
   with the local model, five real PDFs, the answers and the evidence screens saved, would
   replace the weakest sentence in the cloud page ("shows nothing about answers") with
   something seen. It also gives the walk-through of section 8 without deploying anything.

Not on the list, on purpose: the live deployment (section 8), and more labelling (closed by
the owner).

## 10. The last test run, after this step's changes

The working folder with every change of this step, the PostgreSQL container up, so the
database tests ran instead of skipping. 1192 = the 1186 of step 22 plus the 6 new tests of
`tests/test_docs_front.py`.

```
$ .venv/bin/pytest -rs
1192 passed in 123.56s (0:02:03)
$ .venv/bin/ruff check src tests ui benchmarks/evalbench benchmarks/prooflayer/fetch_embedder.py
All checks passed!
$ .venv/bin/ruff format --check (the same paths)
248 files already formatted
$ .venv/bin/python -m evalbench.denylist | tail -1
tracked files scanned: 573; findings: 0
$ .venv/bin/evalbench validate | grep problems
problems: 0
```

The deny-list line was printed before this step's new files were added to git; the run made
just before the commit is in `var/pq/portfolio-build/steps/23.report.md`.

### The commit that holds these pages, from a second clean clone

Commit `3433926` (the pages, the test file, the fetch script) was cloned into a second empty
folder with a second empty home folder, after it was made:

```
$ .venv/bin/pip install -e ".[dev,prooflayer,cloud]"       exit 0
$ .venv/bin/pytest -rs
1185 passed, 7 skipped in 101.02s (0:01:41)                 (the same 7 skips; 1179 + the 6 new tests)
$ .venv/bin/evalbench validate | grep problems
problems: 0
$ .venv/bin/python -m evalbench.denylist | tail -1
tracked files scanned: 581; findings: 0
```

The containers and the browser tests were not run a second time: that commit changed no file
they are built from. This paragraph was added in a following commit that changes two pages only.

## 11. After the report: the checker fix, before and after (2026-11-26)

Section 4, item 1 said the checker let every swapped name and every swapped unit through.
That was fixed the same day, by the method of section 9, step 2. In plain words:

- The 15 papers were split in two by paper, 8 for development and 7 held out, before anything
  was looked at. The rule was written, then the held-out papers were scored one time.
- The new rule lines the statement up with its quote word by word. Where exactly one word
  was put in the place of another, and that word is written like a name or stands right
  after the same number (a unit), the statement is `unsupported`.
- A failing test was written first. The rules version went from 4 to 5.

Every figure below is by construction: a script planted the fault and nobody judged the item.
None of it is accuracy.

| What was counted | Before (rules version 4) | After (rules version 5) |
|---|---|---|
| Held-out papers: swapped units caught | 0 of 6 | 6 of 6 |
| Held-out papers: swapped names caught | 0 of 12 | 12 of 12 |
| Held-out papers: all planted faults caught | 36 of 58 | 54 of 58 |
| Held-out papers: clean items passed | 58 of 58 | 58 of 58 |
| Development papers: swapped units caught | 0 of 7 | 7 of 7 |
| Development papers: swapped names caught | 0 of 16 | 16 of 16 |
| Development papers: all planted faults caught | 43 of 67 | 66 of 67 |
| Development papers: clean items passed | 67 of 67 | 67 of 67 |
| Patent controls: clean passed, planted faults caught | 20 of 20, 18 of 20 | 20 of 20, 18 of 20 |
| Patent items where the checker agrees with the labeller | 47 of 72 | 47 of 72 |
| Patent items whose verdict changed | | 0 of 200 |

What these numbers do not show:

- The planting script swaps exactly one word and the rule looks for exactly one swapped word.
  The rule was also written before any development item was read, and was not adjusted. So
  the full marks are close to a check that the rule was coded correctly.
- Both halves were made by the same script. The held-out figure shows the rule holds on
  papers it was not written on. It does not show the rule catches the mistakes a real model
  makes. On the 160 real patent outputs the new rule fires 0 times.
- Still let through: an ordinary word swapped for another, a name written like an ordinary
  word, two words swapped in a row. Added conditions did not move (10 of 14 on the held-out
  papers, 25 of 30 over all papers).
- Wrongly rejected, on made-up text: "2 hours" for "2 h", and two names listed in the other
  order.

Also fixed: `python -m evalbench` now runs the same command line as `evalbench`. The dataset
is given as `--dataset datasets/patent-chem-v1`.

Commits da87302 (the split), a2ed54c, 8f64326 (the rule), 62ec101 (the one scoring and the
write-up). Tests: 1231 pass with PostgreSQL up. Detail:
[evalbench/CHECKER-V5.md](../evalbench/CHECKER-V5.md).

## 12. After the report: the LLM judge, before and after (2026-11-26)

Section 4, item 3 said the judge failed: it agreed with the labeller at kappa 0.562 where 0.70
was needed. (Kappa is agreement beyond chance: 1 is perfect, 0 is chance.) In plain words,
what was done:

- The 72 labelled items were split in two by source document, 35 for development and 37 held
  out, before any item was read. The pass mark stayed at 0.70 and was written down again
  before the held-out run.
- Why version 1 disagreed, on the 35 development items (11 disagreements): in 6 the judge was
  wrong by the guide (it faulted a statement for saying less than its quote, or wanted the
  subject inside the quote); in 3 the label is doubtful or known wrong (two planted unit
  swaps the labeller accepted); in 2 the quote is two pieces joined with the middle cut out,
  which the guide has no rule for.
- Version 2 no longer lets the model pick a label. The model answers five yes-or-no questions,
  the guide's reasons in the guide's order, and code works out the label. The model is
  `qwen/qwen3.6-27b`, chosen on development items and made-up probes. Nothing was done to
  make the judge agree with the labels known to be wrong.
- The held-out half was judged and scored one time.

| What was counted | Before (judge version 1) | After (judge version 2) |
|---|---|---|
| Held out, all 37 items: kappa | 0.668 | 0.898 (interval 0.740 to 1.000) |
| Held out, all 37 items: same label as the labeller | 30 of 37 | 35 of 37 |
| Held out, the 26 labels not AI-led: kappa | 0.605 | 0.783 (interval 0.465 to 1.000) |
| Held out, the 26 labels not AI-led: same label | 22 of 26 | 24 of 26 |
| Development half (shaped on, not evidence): kappa | 0.432 | 0.624 |
| All 40 constructed items: clean accepted (by construction) | 18 of 20 | 20 of 20 |
| All 40 constructed items: planted faults rejected (by construction) | 19 of 20 | 18 of 20 |
| Items called `supported`, of 200 | 130 | 152 |

By the rule written beforehand, version 2 passes. What that pass does not show:

- It is a point estimate on 37 items. The interval for the 26 labels not AI-led reaches down
  to 0.465; two more disagreements among them would have failed.
- The held-out half was the easier half: version 1 scored 0.668 on it and 0.432 on the other.
  Version 2 scores 0.624 on the half it was shaped on, below the mark.
- The yardstick is one labeller with a measured miss rate, and 11 of the 37 held-out labels
  are AI-led. One of the two held-out disagreements is a label known to be wrong.
- Version 2 is more lenient. It accepts one planted fault more than version 1 did, and it
  moved 22 items to `supported`; 15 of those have no expert label and nobody has checked them.
- The judge is a Qwen model, the same family as the model that wrote the statements.

The judge's labels still score nothing: no expert figure contains them. The held-out kappas
and the counts of 152 and 130 were recomputed by the main session from the label files with
separate code and match. `evalbench run` now prints a `judge v2  PASS (provisional AI, scores
nothing)` line after the version 1 line. Commits 86ef12d (the split), 4235994 (version 2
frozen with its rule), 210c631 (the one run). Detail: [evalbench/JUDGE.md](../evalbench/JUDGE.md).
