# real-faults-v0: citation faults a real model made

Statements, quotes and cited passages written by a real model (`qwen/qwen3.5-9b`) in the 16
stored landscape benchmark runs, copied without a change. No fault here was planted or generated,
and no item is a one-word swap. Each item is marked `fault` or `correct`. What differs between
the three files is how that is known, so the files are never added together.

| source | faults | correct | how the truth is known |
|---|---|---|---|
| `expert` | 7 | 25 | the expert's label on a system-output support item of `patent-chem-v1` |
| `script` | 205 | 0 | counted by script: the quote is not in the cited passage |
| `ai_reading` | 7 | 53 | AI reading: Claude read a seeded sample, blind to the checker |

- `expert.jsonl`: all 32 expert-labelled system outputs of `patent-chem-v1`. Faults are the
  labels `partial` (4) and `invalid_citation` (3); no system output was labelled `unsupported`.
  4 labels were made after the labeller asked an AI (`docs/evalbench/LABEL-LOG.md` section 1):
  they carry `ai_led: true` (2 faults, 2 correct) and are reported apart.
- `script.jsonl`: every other fact of the frame whose quote is not in its passage even after
  case, spacing and dash differences are taken out. `quote_spliced` (116) = the parts are there but
  not next to each other; `quote_not_in_passage` (89) = not there. `punctuation_only: true` (51)
  = the quote IS there once punctuation is also taken out (a dropped bracket or full stop).
  The second script check, a number in the statement in no form in the passage while the quote is
  found, fired on 0 items. A script can prove no item correct, so this file has no correct ones.
- `ai_reading.jsonl`: 60 items drawn by the rule in `benchmarks/real_faults/AI-READING-RULE.md`
  (committed before the draw): 30 the checkers held, 30 both accepted, from items in neither file
  above. The reader saw `sampling/ai_reading_sample.jsonl` (no verdict, no stratum). Each reading
  has a fault kind and a one-line reason. These are an AI's readings, not labels.

Frame: 2,529 distinct facts of the 16 runs, minus 10 from one document left out for privacy by the
same private exclusion file the support draw used, = 2,519. `sampling/ai_reading_frame.json` gives
the stratum of every drawable item (73 held, 2,209 accepted).

Build and score: `benchmarks/real_faults/build.py` (needs the private run database),
`benchmarks/real_faults/score.py` (needs only these files). Results and limits:
`docs/evalbench/REAL-FAULTS.md`. Licence: `LICENCE.md`.

Fields of every row: `item_id` (the support item id rule of `patent-chem-v1`), `doc_id`,
`passage_id`, `statement`, `quote`, `passage_text`, `produced_by`, `origin` (run id and fact id),
`origin_note`, `source`, `truth`, `fault_kind`, `reason`; plus `expert_label` and `ai_led`
(expert), `punctuation_only` (script), `reader` and `stratum` (AI reading).
