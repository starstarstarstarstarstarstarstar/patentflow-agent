# Architecture

One repository, four Python packages and one front end. This page shows how they fit, with a
diagram for each level. The reasons behind each choice are in [DECISIONS.md](DECISIONS.md)
(33 entries); what is weak or was never run is in [LIMITATIONS.md](LIMITATIONS.md).

GitHub draws the diagrams below. In a plain editor they are text between ` ```mermaid ` fences.

## 1. The packages and who may import whom

| Package | What it is | Docs |
|---|---|---|
| `src/prooflayer/` | The engine: read a document, cut it into chunks with positions, store, search, answer with quotes, check each quote | [prooflayer/README.md](prooflayer/README.md) |
| `src/evalbench/` | The benchmark harness: frozen datasets, runs, reports, comparisons | [evalbench/README.md](evalbench/README.md) |
| `src/prooflayer_cloud/` | The web service: accounts, uploads, a job queue, a worker, tracing | [cloud/README.md](cloud/README.md) |
| `cloud/web/` | The page: React and TypeScript, typed against the service's schema | [cloud/WEB.md](cloud/WEB.md) |
| `src/patentflow/` | The first application: patent research on the engine | [patentflow/README.md](patentflow/README.md) |

```mermaid
flowchart TD
    PF["patentflow<br/>patent research application"]
    PL["prooflayer<br/>document engine"]
    EB["evalbench<br/>benchmark harness"]
    AD["evalbench.adapters<br/>one file per system under test"]
    CL["prooflayer_cloud<br/>web service and worker"]
    DB["prooflayer_cloud/dashboard.py<br/>the one file that reads EvalBench results"]
    WEB["cloud/web<br/>React page"]

    PF -->|imports| PL
    CL -->|imports| PL
    EB --- AD
    AD -->|imports| PL
    AD -->|imports| PF
    CL --- DB
    DB -->|imports| EB
    WEB -->|HTTP only, types generated from the schema| CL
```

Three rules, each held by a test that reads the source files:

- The engine imports neither `patentflow` nor `evalbench` (`tests/test_prooflayer_imports.py`).
  It can be lifted out of this repository.
- The harness imports a system only inside `src/evalbench/adapters/`. A new system under test is
  one adapter file; the metrics never see which system produced a result.
- The service imports `evalbench` in one file, `dashboard.py`, to read result files
  (`tests/test_cloud_hardening.py`; the cost of that choice is DECISIONS entry 30).

## 2. The engine: from a file to a checked answer

```mermaid
flowchart LR
    F["PDF, text or patent XML"] --> P["ingest<br/>PdfParser, OCR for pages without text"]
    P --> D["Document<br/>blocks with page and box"]
    D --> C["chunk<br/>StructureChunker: by heading and paragraph,<br/>tables as their own chunks"]
    C --> S[("store<br/>SQLite FTS5 or PostgreSQL + pgvector")]
    Q["question"] --> R["retrieve<br/>keyword, vector, or hybrid<br/>(reciprocal rank fusion)"]
    S --> R
    R --> G["generate<br/>QuoteGenerator: claims,<br/>each with a quote and a chunk id"]
    G --> V["verify<br/>RuleVerifier: is the quote in the chunk?<br/>are the numbers and units in the quote?"]
    V -->|supported| A["Answer.claims"]
    V -->|partial| A
    V -->|unsupported| X["Answer.dropped<br/>kept with the reason, not shown as a finding"]
```

The rule that shapes everything: **the model proposes, code decides.** A claim reaches an answer
only if its quote occurs in the chunk it cites. Every chunk carries the page and the character
span it came from, so a quote can be shown in place.

Each stage is an interface in `src/prooflayer/interfaces.py` (11 of them) with a stand-in in
`tests/prooflayer_fakes.py`, so every stage is tested without a model, a key or a GPU.

## 3. The agent workflow

A LangGraph graph around the same generator and checker. The plain pipeline of section 2 stays
as the baseline it is measured against.

```mermaid
stateDiagram-v2
    [*] --> plan
    plan --> retrieve
    retrieve --> extract
    extract --> verify
    verify --> decide
    decide --> draft: all claims passed, or no round left and some passed earlier
    decide --> rewrite: a claim failed or none was made, rounds left
    rewrite --> retrieve
    decide --> abstain: no round left, nothing passed
    draft --> [*]
    abstain --> [*]
```

At most 2 extra rounds. Every step is written to an `AgentTrace` (JSON) that `replay(...)` runs
again with no model. What the extra rounds bought and what they cost is in
[prooflayer/EVAL.md](prooflayer/EVAL.md), section 5: on provisional figures the agent matched 9
required facts of 50 against 5 for the plain pipeline, for 69 model calls against 12.

## 4. The web service on one machine

```mermaid
flowchart LR
    B["browser"] -->|"127.0.0.1:8650"| W["web container<br/>Caddy: static page,<br/>passes /v1 to the service"]
    W --> SV["service container<br/>FastAPI: sign-in, ownership,<br/>rate limits, uploads"]
    SV --> PG[("db container<br/>PostgreSQL 16 + pgvector:<br/>users, sessions, jobs,<br/>chunks, vectors, usage_spans")]
    SV --> UP[("uploads volume")]
    WK["worker container<br/>takes jobs, runs the engine"] --> PG
    WK --> UP
    WK -->|OpenAI chat API| M["model server<br/>outside the stack"]
    INIT["init job<br/>migrations, first admin"] --> PG
```

Only the web container has a port on the machine. The service and the worker are one image
with two entry points, running as a user that is not root, on a read-only file system.
`bash deploy/stack.sh up` starts all of it ([cloud/DEPLOY.md](cloud/DEPLOY.md)).

## 5. A question, from click to answer

```mermaid
sequenceDiagram
    participant U as browser
    participant S as service
    participant D as PostgreSQL
    participant K as worker
    participant M as model server
    U->>S: POST /v1/ask (access token)
    S->>D: insert answer (queued) and job, with the owner's id
    S-->>U: 202 with the job id
    K->>D: claim one job (FOR UPDATE SKIP LOCKED), get a lock token
    K->>D: read the owner's chunks only
    K->>M: draft claims with quotes
    K->>K: check every quote against its chunk
    K->>D: save claims, kept and withheld, with the lock token
    U->>S: GET /v1/jobs/{id} until done
    U->>S: GET /v1/answers/{id}/evidence
    S-->>U: quote, passage, page, the checker's reasons
```

Why a queue: reading a PDF and calling a model take seconds to minutes, longer than a web
request should stay open. Why the lock token: a worker that was presumed dead and comes back
must not overwrite the work of the worker that replaced it ([cloud/JOBS.md](cloud/JOBS.md)).
One trace covers each request and each try of a job; its id is in the `X-Trace-ID` header, in
every error body and in every log line ([cloud/OBSERVABILITY.md](cloud/OBSERVABILITY.md)).

## 6. How a change is measured

```mermaid
flowchart LR
    DS["frozen dataset<br/>corpus, support items,<br/>questions, pools, labels"] --> RUN["evalbench run<br/>--adapter module:Class"]
    SYS["system under test<br/>through its adapter"] --> RUN
    RUN --> JS["result JSON<br/>every figure says what it<br/>was measured against"]
    JS --> REG["run registry<br/>var/evalbench/runs/index.jsonl"]
    JS --> HTML["evalbench report<br/>one HTML page"]
    REG --> CMP["evalbench compare A B<br/>difference per item, with the noise"]
    REG --> DASH["cloud dashboard<br/>reads, never computes"]
```

Three kinds of figure exist and are never mixed:

| Kind | What stands behind it | Where it may appear |
|---|---|---|
| `expert` | 72 labels by one patent expert, with known faults ([evalbench/LABEL-LOG.md](evalbench/LABEL-LOG.md)) | only together with its limits |
| `by construction` | a script planted the fault, so the right answer is known without a label | anywhere, named as such |
| `provisional AI` | a model's judgment, or a figure built on AI-written questions | never as a headline, never inside an expert score |

## 7. Storage

Two back ends behind one interface, chosen by setting:

- **SQLite** with FTS5 (BM25) and vectors stored as bytes: tests and local use with no setup.
- **PostgreSQL 16 with pgvector**: the service. Keyword ranking there is `ts_rank`, which is not
  BM25, and the two rank differently ([prooflayer/STORE.md](prooflayer/STORE.md)).

The engine and the service each have their own Alembic migration history in the same database.
The job queue is a table in that database, not a separate broker (DECISIONS entry 26).

## 8. PatentFlow on the engine

PatentFlow keeps its own pipeline (plan, retrieve, extract, verify, synthesize, human review;
[patentflow/PIPELINE.md](patentflow/PIPELINE.md)). Two settings, both on by default, route its
passage choice, its fact checking and its model calls through the engine
([prooflayer/PATENTFLOW.md](prooflayer/PATENTFLOW.md)). Turning them off gives the old path;
nothing was removed.
