# Rule for the AI-reading sample of real-faults-v0 (written and committed BEFORE the draw)

Written 2026-11-27, before any sampled item was drawn or read.

Frame: the real-faults frame (every distinct fact of the 16 stored landscape runs, minus the
privately excluded documents), minus every item that is an expert-labelled support item of
patent-chem-v1 (source a), minus every item that source (b) flags by script.

Strata, from verdicts only (read by the script, never shown to the reader):
- `held`: checker version 5 (frozen copy) OR the rules on disk (version 6) give a verdict other
  than `supported`.
- `accepted`: both give `supported`.

Draw: in each stratum sort item ids by sha256("real-faults-v0/ai-reading/1:draw:<item id>") and
take the first 30. Reading order: the 60 ids sorted by sha256("real-faults-v0/ai-reading/1:order:<item id>").

Reading: the reader (Claude, an AI) sees statement, quote and passage only, no verdict, no stratum.
For each item: `correct` (the quote, in its passage, carries everything the statement says) or
`fault` with one kind from: `quote_not_in_passage`, `quote_spliced`, `number_or_unit_not_carried`,
`entity_not_carried` (a material, compound or component the statement names is not the one the
quote names), `overclaim` (the statement says more or more firmly than the quote: a range made a
value, "may" made "is", a condition dropped), `wrong_attribute` (the value is real but the
statement puts it on the wrong property or step), `not_a_fact` (the statement is a label or
heading, nothing to support), plus a one-line reason. Every item gets a reading; none is dropped
after it is read. The readings are written once and not changed after the verdicts are joined.
These readings are `AI reading`: never mixed with expert labels, never called accuracy.
