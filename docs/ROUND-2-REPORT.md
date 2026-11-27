# Round 2 report (2026-11-27)

Branch `portfolio-build`. Eight queued steps, each a fresh session. This report was written by step 08, which also
rechecked one number from every earlier step with its own code (section 7).

How each figure was measured is named beside it:
- `expert`: the 72 human labels (limits in `docs/evalbench/LABEL-LOG.md`).
- `by construction`: faults planted by a script, so the right answer is known.
- `AI reading`: a model or Claude read the items. Never accuracy, never a headline.
- `counted by script`: a rule in code counted it (for example a CPC prefix match).

## 1. Retrieval: more USPTO weeks, 16-question benchmark rerun

What changed: 10 more weeks of published applications were added, 11 in total (ipa241121 to ipa250130, 89,880 applications), indexed into a
new file `var/bulk_index_r2.sqlite3` (11.93 GB) with the existing downloader. The old index was left alone. The
16 questions were run again live with the local model qwen3.5-9b, engine off, the same as the BEFORE runs.

| Figure | Against | Before | After |
| --- | --- | --- | --- |
| on-topic documents, all 16 questions | counted by script (CPC prefix) | 128 / 160 | 151 / 160 |
| CMP (Q08) | counted by script | 3 / 10 | 10 / 10 |
| ceramics (Q11) | counted by script | 4 / 10 | 9 / 10 |
| nanomaterials (Q16) | counted by script | 8 / 10 | 7 / 10 (worse) |
| facts extracted | counted by script | 2,576 | 2,787 |
| quote found in the cited passage | counted by script | 2,360 (91.6%) | 2,609 (93.6%) |
| checker passes, rules version 5 (frozen copy) | counted by script | 2,280 (88.5%) | 2,515 (90.2%) |
| checker passes, rules version 6 | counted by script | 2,292 (89.0%) | 2,519 (90.4%) |
| total run time, 16 questions | measured | 4,485 s | 7,894 s |

Model-free replay of the old search plans on the new index (isolates the corpus from the model): 151 / 160, CMP 3 to 10,
ceramics 4 to 9. On the old index the replay gave back 128 / 160 with the same documents for 16 of 16 questions.

Still weak:
- On-topic is a CPC prefix match. Nobody read whether the documents answer the question.
- The checker pass rate went DOWN on 6 of 16 questions. Worst: Q05 solid electrolytes 89.2% to 71.1%, Q16 94.9% to
  83.0%, Q04 87.1% to 81.9% (all rules version 6).
- Only 17 of the 160 documents are shared with the BEFORE runs, so the facts are not comparable one by one.
- The code changed between the BEFORE runs and now, so "same settings" is close, not identical.
- Runs take about 1.8 times as long.

Files: `docs/patentflow/RETRIEVAL-ROUND-2.md`, `benchmarks/retrieval_round2/`, `benchmarks/RESULTS.md`.

## 2. Verifier: loosen only where the meaning is kept, re-audit on a fresh sample

Tuning set: the 16 facts the checker held back in the first audit. Read again: 8 correct, 5 partly right, 3 wrong (this settles
the earlier docs that said 4 of 11 or 7 of 16). Rules version 6 adds six rules (G brackets, H claim element and preamble,
I formula subject, J hedge words, K verb forms, L the word "claim" as a label). Under version 6 the 7 correct facts that
were still held back are released and the 8 partly right or wrong stay held. That is by design on the tuning set, not evidence.

The fresh sample: rule committed first (72f492e, before any rule change), 40 facts drawn from a pool of 580 the rules were
never tuned on, scored ONCE.

| Figure | Against | Version 5 | Version 6 |
| --- | --- | --- | --- |
| correct fresh facts released | AI reading (40 facts) | 0 of 34 | 6 of 34 (Wilson 0.083 to 0.335) |
| wrong or partly right fresh facts released | AI reading | 0 of 5 | 0 of 5 (0 to 0.434) |
| clean constructed items passed | by construction | 20 / 20 | 20 / 20 |
| planted faults rejected | by construction | 18 / 20 | 18 / 20 |
| same label as the expert | expert | 47 / 72 | 47 / 72 |
| papers held-out clean / planted | by construction | 58/58, 54/58 | 58/58, 54/58 |
| unlabelled outputs whose verdict moved | counted by script | | 2 of 128, partial to supported |

Still weak:
- 28 of the 34 correct fresh facts are still held back. 13 of them because the quote is not word for word, which was
  not loosened on purpose.
- Rule L moved one correct fresh fact from partial to unsupported (a cost).
- The fresh sample was read by an AI, not by a person.

Files: `benchmarks/VERIFIER-V6.md`, `benchmarks/verifier_v6/`, `benchmarks/evalbench/frozen/rules_v5.py`.

## 3. Citation checker against real model mistakes

`datasets/real-faults-v0/`: every item is a real qwen3.5-9b output from the 16 stored runs; nothing planted or edited.
Three sources: expert labels (32 items), mistakes found by a script (205), and an AI reading of a draw of 60.
There was no "before" catch rate on real faults; the earlier figure was on one-word swaps (papers held-out 54 / 58).
Version 5 and version 6 give the same answers here except on 2 items.

| Figure | Against | Result |
| --- | --- | --- |
| faults caught | expert, the 4 AI-led labels left out | 4 of 5 |
| correct outputs passed | expert, AI-led left out | 16 of 23 |
| quote words differ from the passage: caught | counted by script | 154 of 154 |
| punctuation-only differences caught | counted by script | v5 51 / 51, v6 50 / 51 |
| faults caught | AI reading (60) | 5 of 7 |
| overclaims caught | AI reading | 1 of 3 |
| correct outputs passed, "held" stratum | AI reading | v5 0 / 25, v6 1 / 25 |

Still weak:
- Very small cells: expert fault cells of 7, 5, 4, 3 and 1 items. One item moves a rate by 15 to 50 points.
- 154 of 154 is close to the checker checking its own quote rule.
- Overclaims (a fact that says more than its quote) are the real gap: 1 of 3 caught.
- The frame is the same 16 runs version 6 was tuned on (8 tuning facts are in `script.jsonl`).
- `evalbench validate` cannot read this folder: it has no `dataset.json` (it is plain JSONL, not an EvalBench dataset).

Files: `docs/evalbench/REAL-FAULTS.md`, `benchmarks/real_faults/`.

## 4a. AI judge eval past 37 items

Rule and 200 constructed items committed (00ec28c) before judge version 2 ran. Judge version 2 run once, unchanged,
on 396 items.

| Figure | Against | Before (37 held out) | New |
| --- | --- | --- | --- |
| kappa, four labels | expert (37) / by construction (200) | 0.898 (0.740 to 1.000) | 0.887 (0.828 to 0.939) |
| planted faults rejected | by construction | | 99 / 100 |
| clean items accepted | by construction | | 100 / 100 |
| real script faults rejected (162) | counted by script | | 162 / 162, ALL by the address check in code |
| correct outputs accepted (33) | AI reading | | 31 / 33 |
| the 1 real fault (AI reading) | AI reading | | accepted (missed) |

The 0.887 is by construction and is never merged with the expert 0.898.

Still weak:
- The 200 items are easy (whole-sentence quotes). The planting script made 7 "number faults" out of reference numerals
  and 1 "entity fault" out of a change of letter case.
- The 162 real faults tell nothing about the model: code rejected them before the model saw them.
- No new expert items: all 32 expert real-fault items were already among the 72.

Files: `docs/evalbench/JUDGE.md` part 3, `benchmarks/judge_growth/`.

## 4b. Amendment parser on file wrappers it was not tuned on

Rule and chooser committed (129251a) before any download: CPC A61B and H04L, patented, filed July to December 2021,
first 8 per area by date with an office action and a later claim set in XML; the 23 applications used before excluded.
The claim parser ran once, unchanged.

| Figure | Against | Result |
| --- | --- | --- |
| claim sets parsed | counted by script | 16 / 16 |
| claims in the XML / kept as passages | counted by script | 337 / 126 |
| status words found | counted by script | 337 / 337 |
| marked claims noted, marked pieces missing | counted by script | 83 / 83, 0 missing |
| claim numbering continuous | counted by script | 8 / 16 |
| inserted and deleted pieces in the right list (5 applications) | AI reading (Claude) | all |

Failure kinds found (none fixed, listed in `benchmarks/prosecution/unseen-2/RESULTS.md`): a cancelled range read as one
element (4 applications), two claims in one element (2), a claim missing beside an image (2), `[[..]]` deletions not
read (32 claims in 9 applications), page headers inside claim text (13 claims), OCR noise in struck text (5 pieces).

Still weak: the date-ascending rule picked 16 applications all filed on 2021-07-01, so the set is narrow in time.

## 5. Portfolio cleanup

- `docs/HISTORY-SCRUB-PLAN.md`: 92 of the 108 commits before the fix carry the art unit number, all from one commit on.
  It is on origin in `evalbench-mvp` and `portfolio-build`. Recommended: option A, a fresh repository made from a
  squashed copy, rather than rewriting history and force-pushing. NOTHING was rewritten or force-pushed.
- The current tree no longer has the number (an ordinary commit). The private deny-list now holds it, so
  `evalbench.denylist --history` reports 2 findings in that one old commit by design until the scrub is done.
- `docs/CASE-STUDY.md` holds the updated case study numbers; README and `docs/LIMITATIONS.md` section 12 agree with it.

## 6. Decisions taken for the owner

- Disk: the stricter limit (20 GB) was followed; the round used 13.7 GB for data.
- A compact index layout was used to fit; it gave the same documents, order and scores as the full layout on one week (640 / 640).
- The rerun used the engine OFF, as the BEFORE runs did, and wrote to a new folder so the BEFORE files stay as they were.
- The live rerun was left running across two step caps instead of being killed and restarted.
- Verifier: quotes that are not word for word were NOT loosened.
- Real faults: punctuation-only items kept in their own table; step 02's later questions left out of the frame because
  their documents were not screened for privacy. No checker change from that step.
- Judge growth: no "wrong passage" fault kind (code would decide it and inflate the kappa); the pass mark applies to the
  constructed group only.
- Parser set: areas chosen by CPC prefix, never by art unit; only the claim parser was scored, no model run.
- History: the number was added to the private deny-list outside the repo; an all-digit private term now matches only
  standing alone. Recommendation is a fresh repository, not a force-push.
- Commit trailers follow the contract's two lines.
- Step 08: the personal author address in commit metadata was not treated as a blocker for a push to the private
  repository (already on origin); it was added to the scrub plan. Pushed `portfolio-build` only (see section 8).

## 7. Numbers rechecked by step 08 (own code, not the step's own script)

| Step | Number claimed | Rechecked how | Result |
| --- | --- | --- | --- |
| 01 | 89,880 applications in the new index | `count(*)` on the documents table | 89,880 |
| 02 / 07 | 151 / 160 on-topic | re-derived from the CPC codes of every stored document | 151 / 160 |
| 03 | 20/20, 18/20, 2 unlabelled moved | reran `compare_verifier.py --old 5` | same |
| 04 | 205 script faults | line count of `script.jsonl` | 205 |
| 05 | kappa 0.887 | own kappa code from the truth file and the label file | 0.8869 |
| 06 | 16 parsed, 337 claims, 126 kept | reparsed the 16 cached archives | 16, 337, 126 |
| 07 | 92 of 108 commits carry the number | `git rev-list` counts and `git grep` at the commits around the fix | 92 of 108; head tree 0 |

Not confirmed by step 08: the fresh-sample AI reading (6 of 34), the AI readings of steps 04, 05 and 06, the 13.7 GB
disk figure, the replay figures, the run times.

## 8. Checks and push (step 08, real output)

| Check | Result |
| --- | --- |
| full tests, PostgreSQL up | 1323 passed in 126.62 s |
| full tests, PostgreSQL down | 1132 passed, 191 skipped in 73.27 s |
| `ruff check src tests ui benchmarks/evalbench` and the round 2 benchmark folders | All checks passed |
| `ruff format --check`, same paths | 264 and 20 files already formatted |
| `evalbench validate`, patent-chem-v1 and papers-mini-v0 | problems: 0 (both) |
| `evalbench validate`, real-faults-v0 | cannot run: no `dataset.json` (plain JSONL folder, see 3) |
| `evalbench.denylist` (tree) | findings: 0 |
| `evalbench.denylist --history` | findings: 2, both in the one old commit of section 5, by design |
| front-end tests | not run: nothing under `cloud/web` changed since the last push |

Secret scan of the 19 commits not yet on origin (104 files, 17,904 added lines): no secret-shaped file name; 0 token
shapes (GitHub, OpenAI style, AWS, Slack, private key blocks, Google, JWT, Hugging Face); the ODP key value 0 times in
lines and messages; the owner's email address 0 times in lines; no `password=`-style value.
One finding: every commit's AUTHOR field holds the git `user.email`, a personal address. At the time of the scan it was already on 86 commits on
`origin/portfolio-build` and 7 on `origin/main` (the pushed branch had 107 commits carrying it before this correction), so the push adds no new exposure to a private repository. Decision:
push, and add it to `docs/HISTORY-SCRUB-PLAN.md` (new last section) because it matters before anything goes public.

Repository visibility checked before the push: PRIVATE.

Pushed: `git push origin portfolio-build`, a70361d..b9d6d07, no force, no other branch, no pull request.
GitHub checks on b9d6d07 (run 45991751668, workflow `tests`): lint, unit 3.11, unit 3.12, unit 3.13, integration, web,
images and e2e all success. The manual deploy workflow was not run. The commit that adds this paragraph was pushed
after it (documentation only).

## 9. Never run in this round

- No person read any new item. Every new "correct" or "wrong" is an AI reading or a script count.
- The relevance judge is still uncalibrated. Judge version 2 was not tried as the engine's second opinion on version 6.
- The parser fixes listed in 4b were not made. The rule L side effect was not fixed.
- The engine path (engine on) was not part of the retrieval rerun.
- Nothing was deployed. The repository stayed private. `main` was not touched. No pull request.
