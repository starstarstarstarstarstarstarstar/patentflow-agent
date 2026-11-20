# How the unseen applications were chosen

Written 2026-11-20, before any of these applications was looked at, fetched or run.

**Why.** The amendment note in `prosecution/parse.py` and the verifier were adjusted on three
applications, all about atomic layer deposition. This set measures the same pipeline on
applications it was not shaped around, across the patent office's technology centers.

**Rule.**

1. Art units: for each of the eight technology centers 1600, 1700, 2100, 2400, 2600, 2800,
   3600 and 3700, the art units numbered center+12 and center+62 (1612, 1662, 1712, 1762, ...).
   If an art unit has no qualifying application, the next number up is used (center+13, ...).
2. From each art unit: the most recently filed application that qualifies (ties: higher
   application number). That gives 16.
3. Four more, the second most recent qualifying application from 1712, 1762, 2812 and 2862:
   the materials and semiconductor centers this project is aimed at. Total 20.
4. Qualifies = status "Patented Case", filed 2023-01-01 to 2023-12-31, and the file wrapper
   offers as XML at least one Non-Final Rejection (CTNF), one applicant reply (REM) and one
   claim set (CLM). Nothing else about the application is looked at.
5. An application already used (19049395, 18522056, 18519290) is skipped.

**Marks, set now.**

- Quote check: at least 90% of quotes occur in the passage they cite.
- Verifier acceptance: at least 70% of facts (the three tuned applications reached 82.3%; a
  drop below 70% on unseen ones means the tuning did not transfer).
- Blind audit of sampled facts: of those the verifier accepts, at most 5% graded wrong.
- Every application completes (a run that fails counts against the set, and is reported).

**What is not changed after the run.** Parser, prompt and verifier are frozen at the commit
that adds this file. If the run shows a defect, it is reported, not fixed-and-rerun under the
same heading.
