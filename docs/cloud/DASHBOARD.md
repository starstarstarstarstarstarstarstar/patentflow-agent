# ProofLayer Cloud: the evaluation dashboard

Built in step 20. An administrator's view of what EvalBench's result files say: one screen that
lists the registered runs by dataset, one screen for a run, one screen for two runs side by side.
The service reads files. It runs no evaluation, calls no model and writes nothing.

Read section 6 before saying what this does: it was looked at once, by an AI.

## 1. Run it on this machine

```bash
# the folder EvalBench writes to when it runs in this repository
export PROOFLAYER_CLOUD_EVAL_DIR=var/evalbench/runs
PROOFLAYER_CLOUD_DATABASE_URL=... .venv/bin/python -m prooflayer_cloud serve   # 127.0.0.1:8641
cd cloud/web && pnpm run dev        # then open http://127.0.0.1:8650/evaluation as an admin
```

Everything at once, with pictures, on a copy of the runs and a database of its own:

```bash
bash benchmarks/cloud/dashboard_tour.sh OUT_FOLDER
```

Without `PROOFLAYER_CLOUD_EVAL_DIR` the list answers `configured: false` with the sentence the
page then shows. The folder holds `index.jsonl` (the run registry, `evalbench.registry`) and one
`<run id>.json` per run (the copy `evalbench run` registers).

## 2. The routes

All three are in the admin group: a caller without a token gets 401, a signed-in user who is not
an admin gets 403 (`admin_only`), and every call is written to the audit log.

| Route | Returns |
|---|---|
| `GET /v1/admin/eval/runs` | The runs by dataset: id, tier, system, model, start, finished or not, and whether the result file is still the registered one. No score: the registry holds none |
| `GET /v1/admin/eval/runs/{run_id}` | One run in sections: expert, controls, provisional, retrieval, recorded |
| `GET /v1/admin/eval/compare?a=&b=` | Two runs: what differed in their settings, each figure of both, the difference and its reading. Optional `retriever_a`, `retriever_b` (two retrievers of one run) |

Errors: 404 `eval_run_not_found`; 409 `eval_result_gone`, `eval_result_changed` (the file's
SHA-256 is not the registered one), `eval_result_unreadable`, `eval_registry_unreadable`;
422 `eval_not_comparable` (EvalBench refused the pair, in its own words).

## 3. Three rules, and where each is held

| Rule | In the service (`src/prooflayer_cloud/dashboard.py`) | On the page (`cloud/web/src/evalFigures.tsx`) |
|---|---|---|
| It works out no number | Figures come from `evalbench.compare.metrics_of` or are copied from one field. The comparison is `evalbench.compare.compare`. A test reads the source and fails on any arithmetic; another checks every number sent is a number in the file | `showNumber` cuts a number to four decimal places for reading and nothing else. The value as it arrived is in the cell's tooltip and `data-exact` |
| A value, or words | `FigureOut` refuses to exist with neither (and with both). Out of 0 is "undefined: nothing to measure", not 0 | A figure without a value is drawn as its words in a dashed box, never as an empty cell |
| No expert figure without its limits | `showable` takes an expert score that has no limits out of the result before anything reads it. `RunOut` and `ComparisonOut` then refuse to be built with an expert value and no limits (a 500 is better than a bare score) | `FigureValue` prints words, not the number, when handed an expert figure and no limits. The limits block is drawn before the score |

"Limits" is the block `beside_the_score` of a result: the constructed controls, the labeller
attention check, the count of AI-led labels and the limits in words. EvalBench records it when
the run was given a label facts file.

An expert figure is any figure measured against the expert labels. That is the support score,
retrieval against expert grades (today always "awaiting expert labels"), and the LLM judge's
agreement with the expert labels (kappa). The last one was missed at first: `DEBUGGING-NOTES.md`
note 25.

## 4. What each section shows

| Section | From the result file | Marked |
|---|---|---|
| Expert-labelled results | `citation_verification.expert`: accuracy, 'supported' precision and recall, each with its interval and counts; `beside_the_score` first | `expert labels` |
| Controls | `beside_the_score.constructed_controls`: clean passed, planted faults rejected, by fault kind where recorded, and the ids let through | `by construction` |
| AI judgments | `llm_judge` (status, calibration verdict, kappa per group, the judge on the controls) and `provisional_ai` | PROVISIONAL, dashed border, the file's own warning |
| Retrieval against expert grades | `retrieval`: status, mean pooled Recall@K, judged share of the top K, questions scored, not fully judged | `expert labels` |
| Retrieval against an AI judge's grades | `retrieval_provisional`: the same, plus the warning, the questions note, the judge's calibration words and pairs judged of pairs in the pools | PROVISIONAL |
| Recorded run | `summary`: required facts matched (provisional), time in all and per stage, tokens, claims, API charges; each with the lowest and highest repeat and every repeat's own value | `provisional` or `measured` |

Cost: the label reads "API charges (US dollars). This is not the total cost", and "Computing
cost" is the file's words, "not measured" (decision D9).

Comparison: the reading in the last column ("inside the noise", "outside the noise", "no
difference", "not comparable") and the rule it used are EvalBench's. The four rules are in
`docs/evalbench/EXPERIMENTS.md`. A side whose expert score is withheld shows the reason in every
expert row, and the reading is "not comparable".

## 5. Safety of the file reading

- Every file opened is `<folder>/<run id>.json`. The registry line also names a `result_path`;
  it is not used, so a line cannot make the service open another file. A test puts a real
  result outside the folder and a line that points at it: it is listed as "gone".
- A run id must match `rep|rec-YYYYMMDDTHHMMSSZ-6 hex`. A line with another id is not listed and
  is counted under "Not listed".
- A file that changed after it was registered is not shown under that run's name (409).
- The routes take no path, read no upload and reach no user's data.

## 6. What was checked, and how

All of this on 2026-11-26, on this machine.

- `tests/test_cloud_dashboard.py`: 21 tests on results made by EvalBench's own runner on the tiny
  test dataset (seven made-up items). They cover the three rules, each section, the comparison
  against `evalbench.compare.compare` row by row, 401 and 403, a changed and a missing file, a
  registry line that points outside the folder, and the service with no folder.
- `cloud/web/src/screens/EvaluationScreen.test.tsx`: 11 tests in jsdom on made-up data of the
  service's shape: limits before the score, no expert number without limits, words for a figure
  without a value, a real zero stays a zero, the provisional marks, no screen and no request
  for a user who is not an admin.
- Seen failing first, by switching the code off: the withholding (2 tests fail), the model's
  refusal (3), "out of 0 is undefined" (1), the page's refusal (2), the withheld side of a
  comparison (1).
- Every registered run read through the service's reader: 26 of 26 after the fix of note 25
  (23 of 26 before it). 42 pairs of reproducible runs compared without an error.
- `bash benchmarks/cloud/dashboard_tour.sh`: the real service, the built page and a headless
  browser on a copy of the 26 runs plus one run made without a label facts file. 11 pictures.
  Read off the page by the script: the limits are on the screen and before the first expert
  number; the withheld run shows no limits and the words; a user who is not an admin sees no
  link and gets 403 from the service. 23 audit lines.
- The 11 pictures were read by an AI, 5 of them only in an earlier run of the same tour (the
  report of step 20 says which). Five faults were found in the pictures and fixed (notes 26, 27).

Pictures: `img/dashboard-expert-with-limits.png`, `img/dashboard-expert-withheld.png`,
`img/dashboard-compare.png`.

## 7. Limits and what is not built

- Nobody but an AI has looked at it: one browser, one window width (1360), no phone, no screen
  reader, no person.
- The tests use a seven-item dataset. The real files were read once by a loop and in the tour;
  no test in the suite reads them (they are in `var/`, which git ignores).
- Not shown: the confusion matrix, per-label figures, the reasons items were not supported, the
  consistency retest, per-question retrieval, per-question answers of a recorded run. The HTML
  report of `evalbench report` has all of them.
- The page cannot choose two retrievers of one run; the route can (`retriever_a`, `retriever_b`).
- No history or trend across runs: that would be a number the files do not hold.
- The list reads and hashes every result file on each request (27 files, 1.7 MB today). No cache.
  With thousands of runs this needs one.
- Numbers on the page are cut to four decimal places for reading; the exact value is in the tooltip.
- The mean, lowest and highest of a recorded run are the ones EvalBench wrote into the file.
  The dashboard does not check them against the repeats.
- A result written by a later EvalBench with another layout is read by whatever
  `evalbench.compare` is installed; a figure it does not know is not shown.
- `/v1/admin/eval/runs` returns no page size: every run comes at once.
- CI does not run the page's tests yet (step 22).
