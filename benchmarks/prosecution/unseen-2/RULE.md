# Unseen set 2 for the amendment parser: how the applications are chosen

Written 2026-11-27, committed before any of these applications was searched for, fetched or read.
The only earlier call was one search on a 2019 window (outside this rule) to check that the
search accepts a CPC wildcard; none of its results can be picked by this rule.

**Why.** `src/patentflow/prosecution/parse.py` turns a claim set (`CLM`) into one passage per
claim and writes a note saying what the amendment added and deleted. It was shaped on three
applications about atomic layer deposition (`../applications.json`) and run once on 20 more
(`../applications_unseen.json`, filed in 2023, eight technology centers). This set asks how the
claim parser alone does on claim amendments from a different filing window and two technology
areas the tuning set did not touch.

**Rule.**

1. Search the USPTO Open Data Portal (`/patent/applications/search`, public data) with
   status "Patented Case" and filing date 2021-07-01 to 2021-12-31, in two areas:
   - area M: `applicationMetaData.cpcClassificationBag:A61B*` (medical diagnosis and surgery);
   - area T: `applicationMetaData.cpcClassificationBag:H04L*` (digital transmission).
   Sort: filing date ascending; ties by application number ascending. Pages of 50, read in order.
2. Walk each area's list in that order. An application qualifies when its document list offers
   as XML at least one Non-Final Rejection (`CTNF`) and at least one claim set (`CLM`) dated
   after the earliest `CTNF`. Only the document list (codes, dates, formats) is read to decide.
3. Take the first 8 qualifying applications of each area: 16 in total. An application that is
   in both areas counts only in the area where it was reached first (M is walked first).
4. Skip every application already used: the 3 tuning applications, the 20 of the first unseen
   set, and any number in a private exclusion list kept outside the repo (its contents are not
   written anywhere). Skipping does not count as a pick.
5. The document scored for each application is its **claim amendment**: the first `CLM` with
   XML whose official date is after the earliest `CTNF` (ties: lower document identifier).
6. If the rate limit stops the walk, the set is the applications qualified so far, and the
   report says so. At most 60 candidates per area are examined.

**What is scored (no person).** The parser is run once on each claim amendment, unchanged.
- Counted by script: parsed without error; claims found (claim elements in the XML, passages
  the parser kept, claims it dropped as unchanged dependents); status words found (each claim's
  status text matched against the USPTO status words); claim numbers continuous (1 to N, no gap,
  no repeat); every claim with `Ins` or `Del` markup gets an amendment note, and every claim
  whose status says amended has markup.
- AI reading: 5 items drawn with `random.Random(20261127)` from the scored list, read by the
  Claude session running this step against the claim text with its markup. Not accuracy.

**Frozen.** The parser is the one at the commit that adds this file. A defect found is
reported with an example; it is not fixed in this step.
