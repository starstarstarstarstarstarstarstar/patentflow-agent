# Audit instructions (given to the grader as-is)

You are checking the output of a fact-extraction system against its source text. You did not
produce these facts and you are not told whether the system accepted or rejected each one.

`samples.json` is a list of items. Each has:

- `statement`: what the system claims the source says
- `quote`: the span the system says it copied from the source
- `passage_text`: the source passage (cut at 2,500 characters; `passage_truncated` is true when it was cut)
- `kind`: `landscape` (a passage of a published patent application) or `prosecution` (a passage
  of an Office action, an applicant's reply, or a claim set from an application's examination record)
- `question`, `document`: context only

Grade each item using ONLY `passage_text`. Do not use outside knowledge to fill gaps.

- `correct`: the quote appears in the passage, and every element of the statement (materials,
  numbers, units, conditions, claim numbers, patent numbers, statute sections, who did what) is
  stated in the passage. Wording may differ; meaning may not.
- `partly`: the statement is mostly right but adds, drops or changes something that matters
  (a number, a range end, a condition, a claim number, a qualifier such as "may" or "preferably"
  turned into a certainty), or it is cut so short that it misleads.
- `wrong`: the passage does not say it, contradicts it, or the quote is not in the passage.
- `unknown`: only when `passage_truncated` is true and the part needed to judge is cut off.

Be strict. A statement that copies the quote word for word is `correct` if the quote is in the
passage and is a meaningful statement on its own.

Write `grades_raw.json`: a JSON list with one object per item, in any order:
`{"fact_id": "...", "grade": "correct|partly|wrong|unknown", "reason": "one short sentence"}`.
Grade every item. Do not skip any.
