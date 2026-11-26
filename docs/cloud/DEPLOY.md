# ProofLayer Cloud: containers, CI and deployment

Status on 2026-11-26: the containers were built and run on one development machine, and a browser was
driven through them. **Nothing has been deployed anywhere, and nothing was pushed.** The production
files and the GitHub workflows were checked offline only. Section 8 lists what was run and what was not.

## 1. The parts

| Container | Image, built from | Runs as | Listens on | Healthcheck asks |
|---|---|---|---|---|
| `db` | `pgvector/pgvector:pg16` (stock) | the image's own start-up (root, then `postgres`) | 5432, compose network only | `pg_isready` |
| `init` | `prooflayer-service:local` | uid 10001 | nothing; runs once and exits | none needed: the others wait for exit code 0 |
| `service` | `deploy/app.Dockerfile`, target `service` | uid 10001 | 8641, compose network only | its own `GET /health` |
| `worker` | `deploy/app.Dockerfile`, target `worker` | uid 10001 | nothing | "can I reach the database" (see limits) |
| `web` | `deploy/web.Dockerfile` (Caddy) | uid 10002 | 8080 inside, published as `127.0.0.1:8650` | a listener of its own on 8081 |

The browser talks to `web` only. `web` serves the built front end and passes `/v1/*` and `/health` to
`service`. So there is one address, the refresh cookie needs no cross-site setting, and the database
and the service have no port on the machine at all.

`init` runs `deploy/init.sh`: the engine's tables, the service's tables, then the first admin account
when `PROOFLAYER_ADMIN_EMAIL` is set. It can run on every start. It refuses, and so stops the start,
when that email belongs to an account that is not an admin (`docs/cloud/DEBUGGING-NOTES.md` note 5).

## 2. One machine, one command

```bash
bash deploy/stack.sh up          # build, start, wait until healthy; then open http://127.0.0.1:8650
bash deploy/stack.sh status
bash deploy/stack.sh logs worker
bash deploy/stack.sh down        # stop; the database and the uploads stay
bash deploy/stack.sh destroy     # stop and delete the database and the uploads
```

The first `up` writes `var/deploy/local.env` (git-ignored, readable by you only) with a random database
password and a random admin password. The admin signs in as `admin@example.org` with the password in
that file. No password is in a tracked file.

Open the page as `127.0.0.1`, not `localhost`: the service accepts a refresh and a sign-out from the one
origin it was told about.

**The model.** Plain `up` points the worker at `http://host.docker.internal:1234/v1`, which is LM Studio
on the machine that runs Docker. LM Studio must be set to listen on the network (by default it listens
on 127.0.0.1 only, which a container cannot reach). This path was NOT run in this step. Another server:
set `PROOFLAYER_LLM_BASE_URL`, `PROOFLAYER_LLM_MODEL` and `PROOFLAYER_LLM_API_KEY` in `var/deploy/local.env`.
Uploading and reading a document work without any model; asking a question does not.

## 3. What was run on 2026-11-26, and what came out

All of this is one machine, one run each unless it says otherwise. None of it is a benchmark.

- `bash deploy/stack.sh up --e2e` ended with exit code 0 with `db`, `service`, `worker`, `web` and the
  stand-in model all `healthy`. `init` printed: the engine's tables are up to date, the service's tables
  are at migration c0003, created the admin account.
- A second `up --e2e` on the same data also ended with 0, and `init` printed "is already an admin;
  nothing was changed".
- Who the processes are, asked inside each container with `id`: service and worker uid 10001, web uid
  10002, stand-in model uid 10003, database uid 0 (the stock image).
- `touch` inside the service's `/opt/venv` and `/home/app` was refused: "Read-only file system".
- The service's port is not on the machine: `curl http://127.0.0.1:8641/health` could not connect.
- The page came with `Content-Security-Policy: default-src 'self'; script-src 'self'; ...; frame-ancestors 'none'`,
  and the browser's console reported nothing blocked during the tests.
- Which address the rate limits counted. A sign-in was sent through the web server with a forged header
  `X-Forwarded-For: 9.9.9.9`. The row the service wrote was `signin:addr:172.31.86.1`: the address the
  caller really had (the Docker gateway of this machine). Not the forged 9.9.9.9, and not the proxy's own
  172.31.86.10.
- No container log held the database password or the admin password (searched with `grep`, 0 lines in each).
- Image sizes: service 1.3 GB, worker 1.8 GB, web 93.5 MB. The Python folder is 798 MB of that; the
  largest parts are OpenCV (288 MB, loaded by the OCR package), PyMuPDF (116 MB) and onnxruntime (78 MB).
  The worker adds the embedding model (133 MB). These are not small images; see limits.
- Memory after the tests (one 2-page PDF, one question): worker 526 MiB, service 130 MiB, database 38 MiB,
  web 24 MiB. One reading with `docker stats`, almost no load.
- `caddy validate` said "Valid configuration" for the plain setting and with a domain name
  (`PROOFLAYER_SITE_ADDRESS=docs.example.org`); with the domain the adapted configuration listens on 8443
  for that host name.
- `bash deploy/stack.sh config --prod` with the example values and a database password filled in (the
  example file leaves that line empty on purpose, and the command refuses it empty): valid; the only published ports are the
  web server's 80 and 443.
- `bash deploy/stack.sh destroy` removed the containers, both volumes and the network.

## 4. End-to-end tests

```bash
bash deploy/stack.sh up --e2e     # as above, but the worker talks to a scripted stand-in, NOT a model
bash deploy/e2e/run.sh            # the browser tests, then one question to the database
bash deploy/stack.sh destroy
```

`cloud/web/e2e/cloud.spec.ts` (Playwright) is one story in 11 tests: a visitor gets the sign-in screen
and the page has its content policy; sign up; sign out, a wrong password is refused, sign in; upload a
PDF and wait until the worker has read it; open the document; ask and open the evidence inspector for a
kept and for a withheld claim; a second user's list is empty and the first user's document address
answers 404 for them; the admin made at start-up signs in and opens "Cost and latency"; an ordinary user
has no admin link; sign out ends the session; the console had no complaint.

Result here: **11 of 11 passed, twice** (once on the image with the fault of note 29, once after the
fix), in about 7 seconds each. After the fix `run.sh` also printed `rows in chunk_vectors: 2`.

Pictures, looked at by an AI only:

- `img/e2e-06-answer.png`: one claim kept, two withheld, each withheld one marked "Not supported" and "Withheld".
- `img/e2e-07-evidence-kept.png`: the quoted words marked inside page 1 of the uploaded file, seven checks passed.
- `img/e2e-09-second-user-refused.png`: "You have no document with this id."

What these tests do not show:

- Anything about answers. The stand-in copies a sentence and plants two faults by a fixed script.
- That the upload was a real-world PDF. The file is `cloud/web/e2e/fixtures/sample.pdf`, 2 pages, written
  for the test (`make_sample.py` beside it).
- The browser Playwright downloads for itself. The run here used the Chromium already on the machine
  (build 1243, through `E2E_CHROME`); Playwright 1.65.1 asks for build 1255, which CI would download.
- One browser, one window size, no phone, no screen reader, no person.
- The test files are not type-checked (`tsconfig.json` covers `src` only).

## 5. CI (`.github/workflows/tests.yml`)

| Job | What it does |
|---|---|
| `lint` | `ruff check` and `ruff format --check` |
| `unit` | `pytest` on Python 3.11, 3.12, 3.13 with no database (those tests skip here), then the EvalBench reproducible steps |
| `integration` | `pytest` with a `pgvector/pgvector:pg16` service container; fails when a database test was skipped |
| `web` | `pnpm install --frozen-lockfile`, generated types match, type check, vitest, build, search the bundle for secrets |
| `images` | compose files valid (local, e2e, production), all images built, none runs as root, Caddy configuration valid |
| `e2e` | `stack.sh up --e2e`, Playwright, the vector count, pictures kept as an artifact, `destroy` |

Both workflow files pass `actionlint` (exit 0). **Neither has run on GitHub**: this branch was not pushed.
A first run there may still fail on something a linter cannot see (a missing system package for the
browser, a slow runner against the test timeouts). The tests that need the embedding model skip in
`unit` and `integration`, as before this step: CI has no copy of the model outside the worker image.

## 6. Production on one host

**Choice: one small virtual server, Docker Compose, the same files as above plus `deploy/compose.prod.yaml`.**

Why this and not something larger:

- It is the thing that was tested. The end-to-end tests ran these containers from this compose file. The
  production override is 20 lines: a domain name, ports 80 and 443, a volume for certificates.
- The service needs PostgreSQL with pgvector, a worker that shares a folder of uploads with the service,
  and one web address. One host gives all three with no extra service.
- Kubernetes was not chosen: with one host and one worker there is nothing for it to schedule.
- A platform that runs containers plus a managed database was not chosen: two more accounts, a shared
  disk for uploads to solve, and the job queue and the vectors would still sit in PostgreSQL.
- Caddy was chosen as the web server because it obtains and renews the TLS certificate by itself; that
  removes a certificate job from the host. `docs/DECISIONS.md` entry 32.

What it does not give: a second copy of anything. If the host is down, the service is down.

### What it costs per month

Prices as read by a tool from the providers' own pages on 2026-11-26. No person checked them, and such
pages change: look again before paying.

| Host | Size | Price per month |
|---|---|---|
| Hetzner CX23 | 2 vCPU, 4 GB, 40 GB disk | EUR 5.99 (before VAT, public IPv4 included). Shown as unavailable on the day it was read |
| Hetzner CX33 | 4 vCPU, 8 GB, 80 GB disk | EUR 8.99 (before VAT). Shown as unavailable on the day it was read |
| DigitalOcean Basic | 2 vCPU, 4 GB, 80 GB disk | USD 24.00; backups 20 percent (weekly) or 30 percent (daily) more |

Sources: `https://www.hetzner.com/cloud/cost-optimized`, `https://www.digitalocean.com/pricing/droplets`.

Not in that table, and not looked up: a domain name, and **the model**. A host of this size has no GPU.
The worker needs a server that speaks the OpenAI chat API; what that costs depends on the provider and
the use, and no figure is given here because none was measured or read. The service's own price file
lists no API model, so its cost page would show such calls as "unknown", never as $0.

Is 4 GB enough? Not measured. The one reading in section 3 is 0.72 GiB for all containers with almost no
load; a large PDF in the worker and several sign-ins at once (64 MiB each for the password hash) were not
tried. 40 GB of disk leaves about 30 GB after the images for the database and the uploads.

### What must be set

Copy `deploy/prod.env.example` to `/etc/prooflayer/prod.env` on the host, mode 600.

| Variable | What it is |
|---|---|
| `POSTGRES_PASSWORD` | database password; letters and digits only (it goes into a URL): `openssl rand -hex 24` |
| `PROOFLAYER_DOMAIN` | the name people open, for example `docs.example.org`; its DNS A record must point at the host BEFORE the first start, or no certificate can be obtained |
| `PROOFLAYER_PUBLIC_ORIGIN` | the same name as an address: `https://docs.example.org` |
| `PROOFLAYER_COOKIE_SECURE` | `true` |
| `PROOFLAYER_ADMIN_EMAIL`, `PROOFLAYER_CLOUD_ADMIN_PASSWORD` | the first admin; at least 12 characters |
| `PROOFLAYER_LLM_BASE_URL`, `PROOFLAYER_LLM_MODEL`, `PROOFLAYER_LLM_API_KEY` | the model server |
| `PROOFLAYER_CLOUD_OTLP_ENDPOINT` | optional: where traces go besides the log |

### Exact commands (package names as on Ubuntu 24.04, not checked on a host; never run by this project)

```bash
# once, as root
apt-get update && apt-get install -y docker.io docker-compose-v2 git ufw
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw enable
git clone <the repository's address> /opt/prooflayer        # a private repository needs a read-only deploy key
install -m 700 -d /etc/prooflayer
install -m 600 /opt/prooflayer/deploy/prod.env.example /etc/prooflayer/prod.env
nano /etc/prooflayer/prod.env                                # fill in every line

# start, and after every update
cd /opt/prooflayer && git fetch --tags origin && git checkout --detach <commit or tag>
bash deploy/stack.sh up --prod
bash deploy/stack.sh status

# a copy of the data (the database, then the uploaded files)
docker exec prooflayer-db-1 pg_dump -U prooflayer -Fc prooflayer > /root/prooflayer-$(date +%F).dump
docker run --rm -v prooflayer_uploads:/data:ro -v /root:/out alpine tar czf /out/uploads-$(date +%F).tgz -C /data .
```

The containers come back after a reboot through their restart policy, as long as the Docker service is
enabled. Going back to an older commit works for the code; the database tables are not taken back by it.

## 7. The deploy job (`.github/workflows/deploy.yml`)

Started by hand only (`workflow_dispatch`), with the commit or tag as its one input. It needs four
repository secrets: `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY` (a key that may sign in to the host),
`DEPLOY_KNOWN_HOSTS` (the host's own key line, from `ssh-keyscan` checked against the host). **Without
all four its first step prints which are missing and the job ends; nothing else runs.** With them it
signs in to the host and runs the three "start" lines of section 6. It has never been run.

## 8. Run, and not run

Run on 2026-11-26 on one machine: everything in sections 3 and 4.

Not run, not tried:

- Any deployment. The production override was parsed, never started. No certificate was ever obtained;
  HTTPS, the HTTP-to-HTTPS redirect and the secure cookie over a real domain are untested.
- Both GitHub workflows (linted only). The deploy job.
- A real model behind the containers. The default LM Studio address from inside a container.
- A reboot of the host, a container killed on purpose, a full disk, two workers.
- The backup lines of section 6, and a restore from them.
- A scan of the images for known vulnerabilities. An arm64 build.
- A person. Every picture was looked at by an AI only.

## 9. Limits

- The Python images are large (1.3 GB and 1.8 GB). One list of packages is installed into both, so the
  service carries OpenCV and onnxruntime that only the worker uses. Splitting the list was not done.
- Package versions are not pinned: `pyproject.toml` gives lower bounds, so two builds on two days can
  differ. Each image records what it got in `/opt/venv/installed.txt`. The base images are named by tag,
  not by digest.
- The worker's healthcheck shows that its container reaches the database. It does not show that the loop
  takes jobs.
- The parser runs inside the worker with the worker's rights. The container has no special rights and a
  user of its own, but it holds the database password and can read every user's uploads.
- The database container is the stock image and is not restricted like the others.
- The service still believes `X-Forwarded-For` from the web container. Anybody who can run a container on
  the same Docker network at that fixed address could set it. On a host that runs only this stack that
  means: root on the host.
- Making a NEW migration needs the source tree: the images do not carry Alembic's template file. Running
  the existing ones works (section 3).
- Uploads and the database are in Docker volumes on the one host. No copy is made unless you run the
  backup lines.
