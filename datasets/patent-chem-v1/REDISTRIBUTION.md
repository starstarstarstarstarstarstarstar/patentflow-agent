# patent-chem-v1: may this corpus be redistributed?

Checked on 2026-11-25. This is a record of what the USPTO's own pages say, not legal advice.
The repository is private; this check is one of three gates before any public release
(`docs/evalbench/SPEC.md`, decision 8).

## What was verified

**Source 1. USPTO, "Terms of Use for USPTO websites"**
URL: https://www.uspto.gov/terms-use-uspto-websites (fetched 2026-11-25, HTTP 200).
Section "Patent information". The governing sentence, quoted exactly:

> Subject to limited exceptions reflected in 37 CFR 1.71(d) & (e) and 1.84(s), the text and
> drawings of a patent are typically not subject to copyright restrictions.

The same page, section "Copyright information", quoted exactly:

> Public domain information may be freely distributed and copied, but it is requested that in
> any subsequent use the United States Patent and Trademark Office (USPTO) be given appropriate
> acknowledgement (e.g., “Source: United States Patent and Trademark Office, www.uspto.gov”).

and, quoted exactly:

> WARNING: Not all materials on the USPTO website are works of the U.S. government.

**Source 2. 37 CFR 1.71(d), the exception the sentence above points to**
URL: https://www.ecfr.gov/current/title-37/section-1.71 (text fetched 2026-11-25 through the
eCFR API, version dated 2026-01-01). Quoted exactly:

> Inclusion of a copyright or mask work notice will be permitted only if the authorization
> language set forth in paragraph (e) of this section is included at the beginning (preferably
> as the first paragraph) of the specification.

Paragraph (e) gives that language; it contains the words "copyright or mask work".

## What this corpus does about the exception

- The corpus holds text only: no drawings, so 37 CFR 1.84(s) (notices in drawings) is not in
  play for the drawings themselves.
- Every document whose text contains a copyright or mask-work notice, or even the word
  "copyright", was excluded by a rule fixed in advance (`SELECTION.md`, exclusion (a)).
  2 documents were excluded this way (`build_info.json`). Because 1.71(d) requires the
  paragraph (e) wording at the start of the specification whenever a notice is used, a text
  test for those words also catches an application whose notice sits only in a drawing,
  provided the applicant followed the rule.
- The requested acknowledgement is given here: Source: United States Patent and Trademark
  Office, www.uspto.gov.

## What was NOT verified

- UNVERIFIED: the governing sentence speaks of "a patent". This corpus is made of published
  patent **applications**. The terms-of-use page does not say in so many words that the same
  holds for published applications. (37 CFR 1.71(d) itself is written about a "patent
  application", which points the same way, but that is a reading, not a statement by the
  Office.)
- UNVERIFIED: no separate licence or terms page for the Open Data Portal bulk product
  (`APPXML`) was found and read in this check. Only the two sources above were read.
- "Typically" in the governing sentence is the Office's own hedge. The Office states on the
  same page that it "will not assist in determining if a potential trademark issue or
  copyright issue exists for a particular patent".
- The exclusion test is a text search, not a legal review of each document.

## Passage text outside the corpus (added 2026-11-25)

`support_items.jsonl` also carries passage text. Its 160 drawn items quote passages of
published applications from the weekly file `ipa241226.zip` (the stored benchmark runs read
that week), which is not part of the frozen corpus. The same notice test was applied to those
documents before the draw (counts: `sampling/support_draw.json`, `frame.documents_excluded`),
and everything above, including both UNVERIFIED points, applies to that text as well. The 40
constructed items quote short snippets of the fixture corpus
(`data/fixtures/sodium_ion_anode_snippets.json`); the source and terms of those snippets were
NOT checked here.

## Before a public release

Resolve the two UNVERIFIED points (ask the Office's data team or counsel), and re-fetch both
sources: this file records the wording on one day.
