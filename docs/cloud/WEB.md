# ProofLayer Cloud: the front end

The web page for the service in `src/prooflayer_cloud/`. Code: `cloud/web/` (React, TypeScript in
strict mode, Vite, pnpm). Why these and nothing more: `docs/DECISIONS.md` entry 29.

Read section 8 before saying what it can do. It was looked at once, with a scripted stand-in for
the model, by an AI. No person has used it.

## 1. Run it on this machine

```
bash deploy/dev/pg.sh up                                   # PostgreSQL, container prooflayer-pg
export PROOFLAYER_CLOUD_DATABASE_URL=...                   # see docs/cloud/SPEC.md
export PROOFLAYER_CLOUD_COOKIE_SECURE=false                # plain http, this machine only
.venv/bin/python -m prooflayer.store upgrade "$PROOFLAYER_CLOUD_DATABASE_URL"
.venv/bin/python -m prooflayer_cloud migrate
.venv/bin/python -m prooflayer_cloud serve                 # 127.0.0.1:8641
.venv/bin/python -m prooflayer_cloud worker                # needs a model, see the session card
cd cloud/web && pnpm install && pnpm run dev               # http://127.0.0.1:8650
```

Open `http://127.0.0.1:8650`, not `localhost:8650`. The service accepts a token refresh and a
sign-out from one origin only (`PROOFLAYER_CLOUD_CORS_ORIGIN`, by default exactly that address).

The dev server passes `/v1` and `/health` on to the service, so the browser talks to one origin.
To put the page and the service on different origins, build with `VITE_API_BASE=https://...`;
that is an address, not a secret. This was NOT tried.

All of it in one command, with a scripted model and pictures of every screen:

```
bash benchmarks/cloud/web_tour.sh OUT_FOLDER
```

It makes its own database, builds the page, serves the BUILT page, drives it in a headless
browser, and stops what it started. `--model` uses the real local model instead of the script;
that option was NOT run in this step.

## 2. Commands in `cloud/web`

| Command | What it does |
|---|---|
| `pnpm run dev` | The page with live reload on 127.0.0.1:8650 |
| `pnpm run typecheck` | `tsc --noEmit`, strict, with `noUncheckedIndexedAccess` |
| `pnpm run test` | The unit tests (vitest, jsdom) |
| `pnpm run build` | Type check, then the bundle in `dist/` |
| `pnpm run check:bundle` | Searches `dist/` for the shapes of secrets (section 6) |
| `pnpm run generate` | Makes `src/api/schema.d.ts` from `openapi.json` |
| `pnpm run check:api` | Fails if `schema.d.ts` is not what `generate` would make |

There is no linter beyond the type checker.

## 3. The screens

| Address | Shows | While loading | When empty | When it fails |
|---|---|---|---|---|
| `/sign-in`, `/sign-up` | The two forms | "One moment..." on the button | (not applicable) | The service's message and its request id |
| `/` | Upload with a progress bar; the documents with their status | "Loading your documents" | "You have no documents yet" | A red box with "Try again" |
| `/documents/{id}` | A document's facts and its text, passage by passage with page numbers, 20 at a time | "Loading the document", then "The document is being read (stage)" | "No text was found" | 404: "You have no document with this id"; else a red box |
| `/ask` | The question form, and earlier questions | "Loading your documents" | "There is nothing to ask yet" with a link to upload | A red box with "Try again" |
| `/answers/{id}` | The claims, the withheld claims, the evidence inspector | "Working on it: (stage)" | "No answer was given" with the reason | The job's error, or a red box |
| `/evaluation`, `/evaluation/runs/{run id}`, `/evaluation/compare?a=&b=` | Administrators only: the evaluation dashboard (`DASHBOARD.md`) | "Loading the evaluation runs" | The service's words ("No folder is configured...") | A red box; for anybody else "The evaluation pages are for administrators" |
| `/usage` | Administrators only: cost and latency per user and day, and the latest requests, jobs and model calls (`OBSERVABILITY.md`) | "Loading" | "Nothing was recorded in this period." | A red box; for anybody else "The cost and latency page is for administrators." |

Status comes from polling: once a second the page asks `GET /v1/documents/{id}/status` for each
document that is not finished, and `GET /v1/jobs/{id}` plus `GET /v1/answers/{id}` for a question
that is not finished. Polling stops when the status is `done`, `failed` or `cancelled`, and when
the screen is left. There is no push from the server.

## 4. The API client (`src/api/client.ts`)

The types come from the service. `cloud/web/openapi.json` is a copy of the service's OpenAPI
schema; `src/api/schema.d.ts` is generated from it and is not edited by hand.

Three checks keep the two sides together:

1. `tests/test_cloud_web.py` (pytest) fails when `openapi.json` is not the schema the service
   has now. To update: `PROOFLAYER_WRITE_OPENAPI=1 .venv/bin/pytest tests/test_cloud_web.py -k copy`,
   then `pnpm run generate`.
2. `tsc` fails when the client calls a path or a method the schema does not have (`ROUTES` in
   `client.ts` must satisfy the type `Route`, which is built from the schema's paths), or reads a
   field a response does not have.
3. A unit test says the same about `ROUTES` at run time.

Check 2 found a real fault while this was written: debugging note 23.

Three rules the client holds, each with a test in `client.test.ts`:

- The access token lives in one variable in memory. It is never written to `localStorage`,
  `sessionStorage` or a cookie. After a page reload the client asks for a new one with the refresh
  cookie, which page scripts cannot read.
- Only one refresh runs at a time. The service ends the session when a refresh token is used
  twice (no grace period), so two requests that both find the token expired share one refresh.
  Across tabs the browser's Web Locks do the same. Web Locks were not tested (jsdom has none).
- Every failure becomes one class, `ApiError`, with the service's code, message, request id,
  `Retry-After` and failed fields. "The service cannot be reached" is an `ApiError` too and does
  NOT sign the person out.

The refresh cookie is sent to `/v1/auth/...` only (`credentials: "include"` there, `"omit"`
everywhere else).

## 5. The evidence inspector (`src/components/EvidenceInspector.tsx`)

A click on a claim opens it. For that one claim it shows:

- the claim and the checker's verdict as a word (Supported, Partly supported, Not supported,
  Contradicted, Not checked);
- the checker's reasons: every check by name, passed or failed, with its detail, then any warnings
  and the checker's name and version;
- each quoted passage: the page number, the document (a link), the heading path, and the passage
  text with the quote marked.

What it never does: decide. The verdict, the checks and "was the quote found" come from the
checker on the server. The page only finds the quote in the passage again to mark it
(`src/highlight.ts`: exact match, then a match that lets any white space stand for any other).

It says so plainly when something is off:

- a withheld claim: "This claim is NOT part of the answer";
- a quote the checker did not find: a warning, the words the model wrote, and no mark;
- a passage the model cited without being shown it: a warning;
- a quote the checker found but the page cannot place: a note, and no mark;
- a passage whose document was deleted since: a note.

Withheld claims have their own section on the answer screen. The section is always on the page,
also when it is empty.

## 6. Security notes

- No secret is in the bundle and none is needed. `pnpm run check:bundle` searches the built files
  for database addresses, private keys, common API key shapes, the service's own token shapes,
  browser storage calls and home folder paths. It is a search for known shapes. It cannot show
  that a secret of an unknown shape is absent.
- Text from documents and from the model is put on the page as text. `dangerouslySetInnerHTML` is
  not used anywhere, so a passage that holds `<script>` shows as those characters.
- The page sets no headers of its own. The content policy for the page is the job of whatever
  serves it (step 22). The dev and preview servers set none.
- Not defended here: anything the service does not defend (`docs/cloud/SPEC.md` section 5).

## 7. Keyboard

Every action is a link, a button or a form field, so Tab reaches it; the focus ring is always
drawn. After a move to another screen the focus goes to the top of the new content. Opening the
inspector moves the focus into it; Escape or "Close" gives it back to the claim that opened it.
Delete asks twice, in the page, and the focus lands on "Keep". A "Skip to the content" link is
the first Tab stop.

Checked by the tour (section 8), in one browser. No screen reader was used. Contrast was not
measured.

## 8. What was checked, and how

Unit tests (`pnpm run test`): 34 tests in 4 files. They cover the client (15), the quote marker
(6), the evidence inspector and the claim list (11), and the frame of the app without a session (2).
The screens for documents, a document and asking have NO unit test; only the tour drove them.

The tour (`benchmarks/cloud/web_tour.sh`), run on this machine, with the service, one worker, the
built page and a headless Chromium. The model was `benchmarks/cloud/fake_model.py`, a fixed script
and NOT a model: it copies a line of a passage as one claim, adds numbers the quote lacks to a
second, and invents a quote for a third. So the answer text means nothing; the run shows that the
screens work, not that answers are good.

What the run recorded (one run, read by an AI):

| Step | Seen |
|---|---|
| Any address without a session | Sent to `/sign-in` |
| Wrong password | "The email or the password is wrong." with a request id |
| Sign up, typed with the keyboard only | Signed in, empty documents screen |
| Upload of a 2.2 MiB paper, upload speed held to 400 KiB a second | Progress bar read 22% when photographed |
| After the upload | `queued`, "waiting for the worker", then `done`: 27 pages, 95 passages |
| The same file again | "You already have this exact file"; still 1 row |
| Document view | 20 of 95 passages, each with its page |
| A question | 1 claim kept, 2 withheld |
| Tab from the top of the answer | 2 presses to the first claim; Enter opened the inspector; focus on its heading; Tab went to "Close"; Escape closed it and the focus was back on the claim |
| Kept claim | Quote marked, "Page 4", 7 of 7 checks passed |
| Withheld claim with planted numbers | "Not supported", "Withheld", 3 of 7 checks failed (`numbers_supported`: "not in quote: 4242, 987") |
| Withheld claim with an invented quote | Warning that the quote was not found, 0 marks |
| A question the script declines | "No answer was given" with the reason |
| Page reload while signed in | Still signed in |
| Requests to `/v1/documents` cut off | Red box, "Try again" worked |
| An id that is nobody's document | "You have no document with this id" |
| Delete, sign out, reload | Signed out; `localStorage`, `sessionStorage` and readable cookies all empty |

The browser console showed 5 error lines, all of them requests that were meant to fail (two 401
on refresh with no session, the wrong password, the cut-off request, the unknown id). No script
error.

Three faults were found by looking at the pictures and fixed: debugging notes 22 to 24.

Pictures from that run (the paper is arXiv:2410.22097, Del Vecchio Del Vecchio and Majumdar,
CC BY 4.0; the claims are the script's, not a model's):

![Documents](img/web-documents.png)
![Evidence of a kept claim](img/web-evidence-kept.png)
![Evidence of a withheld claim](img/web-evidence-withheld.png)

## 9. Limits and what is not built

- Looked at by an AI in one browser at one window size (1280 by 900). No person, no phone, no
  Firefox or Safari, no screen reader.
- No test runs the screens against the real service in CI; the tour is a script run by hand.
  CI does not run `pnpm` at all yet (step 22).
- The real model was not used in this step.
- The passage text shows what the parser produced, faults included: a formula can show as
  replacement characters (see `docs/prooflayer/INGEST-LIMITS.md`). The page does not hide that.
- No page image of the PDF: the inspector shows the passage as text with a page number, not the
  place on the page. The boxes are in the engine's data; no route serves them.
- No cancel button for a running job, no file download, no password change or reset, no admin
  screens for users, documents or jobs. The evaluation dashboard exists (`DASHBOARD.md`).
- The document view pages by 20 with "Show more"; it cannot jump to a passage.
- Two tabs: guarded by Web Locks where the browser has them, untested.
