# Gate version 1: result

Scored once on 2026-11-28 with `python -m evalbench gate`. This is attempt 1 in `datasets/patent-gate-v1/gate_ledger.jsonl`,
and it is THE result (GATE-V1 section 7). Rule `docs/evalbench/GATE-V1.md` (0c6ba42), checker version 7 locked by hash.

## Verdict: version 7 FAILS

| | wrong-pass (weighted) | upper 95% | released in sample (wrong) | true-fact release (weighted) |
| --- | --- | --- | --- | --- |
| v5 | 6.0% | 12.5% | 100 (6) | 95.2% |
| v6 | 6.0% | 12.5% | 100 (6) | 95.2% |
| **v7** | **6.0%** | **12.9%** | 112 (6) | 95.3% |

The limit is 2.0%. The AI-label estimate made before scoring was 5.7% (`CHECKER-V7.md`), so it was close.

## By group (unweighted)

- **A**, the 100 facts version 6 releases. Version 7 releases 98 of them. 6 are wrong; you labelled 94 correct, and v7 releases 92 of those.
- **B**, the 50 facts version 6 holds back. You labelled 31 of them correct. Version 7 releases 14 of those 31, and none of the 19 wrong ones.
- So rules T and S gained true facts at no measured cost. Every error comes from facts that versions 5 and 6 already released.

## The 6 wrong releases: one shape

All 6 are labelled `partial` with the reason `over_generalised`. In each one, the quote is a fragment, and the statement adds a subject the
quote does not contain. Examples: "the thermosetting resin composition includes …", "the TiCl4 was supplied …", "the carbon
nanotube unwoven cloth used in the present invention is …". All the checks on the quote pass, because the quote itself is real.

A simple rule for "the statement is extra words plus the whole quote" does not separate this shape on the tuning pool's AI labels.
It would hold back 11 facts the AI called correct to catch 4. On this shape the AI labeller and the owner disagree.

## Labels

- 150 items, 201 records, all from one expert labeller on the first pass.
- 51 records are corrections. They come from blind recheck 1 (`sampling/recheck_1.json`), whose list covers every item labelled when it was written.
- No items are AI-led.
- Labels: supported 125, partial 21, invalid_citation 4 (resolved).

## Limits

- There is one labeller, so no agreement figure exists.
- The sample is 150 facts from 2024 materials and chemistry applications.
- Group A has only 100 sample facts, which is why the upper bound is wide.
- Summary sentences, retrieval and relevance are not measured.
- Any version 8 must be scored on a NEW sample under a new gate rule. These 150 items have now been seen.
