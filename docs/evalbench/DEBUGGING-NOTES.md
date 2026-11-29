# EvalBench debugging notes

One entry per meaningful bug met while building EvalBench: what went wrong in plain words,
where, how it was reproduced, the test that failed, the fix, and a short exercise.
Newest entry last.

---

## 1. The privacy scan said "findings: 0" for a file it could not read (2026-11-25)

**What went wrong, in plain words.** The deny-list scanner opens every tracked file, turns its
bytes into text and searches the text for private terms. The corpus is committed as a gzip
file. Gzip bytes are not text: they are the compressed form, and the original words do not
appear in them at all. So the scanner "read" the corpus, found nothing, and reported a clean
result, without ever having looked at a single sentence in it. A check that cannot fail is
worse than no check, because it is trusted.

**Where.** `src/evalbench/denylist.py`, function `scan_tree`, the line that read
`target.read_bytes().decode("utf-8", "replace")` (now line 152, which calls `_readable_bytes`).
The `"replace"` argument is what made it silent: bytes that are not valid text are swapped for
a placeholder character instead of raising an error.

**How it was reproduced.** Write a tiny gzip file that contains a made-up application number,
put that number on a made-up private list, and scan:

```python
(tmp_path / "corpus.jsonl.gz").write_bytes(gzip.compress(b"see application 99/000,099\n"))
terms = [denylist.PrivateTerm(1, denylist._term_pattern("99000099"))]
denylist.scan_tree(tmp_path, ["corpus.jsonl.gz"], terms)   # returned [] : nothing found
```

**The failing test.** `tests/test_evalbench_corpus.py::test_denylist_scanner_looks_inside_gzip_files`.
Before the fix it failed with `assert [] == ['corpus.jsonl.gz:1: private term (private list line 1)']`.

**The fix.** A new helper, `_readable_bytes` (`src/evalbench/denylist.py`, line 125), unpacks a
file whose name ends in `.gz` before the rules are applied. If the file is named `.gz` but is
not really gzip, it is scanned as it is rather than skipped. A second test,
`test_decompressed_corpus_has_no_private_term`, unpacks the real corpus and runs the same rules
on it, so the corpus is checked on every test run as well.

**Still open.** `python -m evalbench.denylist --history` reads `git log -p`, and git prints
only "Binary files differ" for a gzip file. The history scan therefore still cannot see inside
old versions of the corpus. Today there is one version and the two checks above cover it.

**Exercise.** In a Python prompt run `import gzip; gzip.compress(b"hello hello hello")` and look
at the bytes. Can you find the word "hello" in them? Then run
`gzip.compress(b"hello hello hello").decode("utf-8", "replace")` and compare it with the same
call using `"strict"` instead of `"replace"`. Which of the two would have told us about this
bug on day one?

---

## 2. The same text can compress to different bytes on another machine (2026-11-25)

**What went wrong, in plain words.** Nothing broke, but a promise was about to be made that
would not hold. The plan was "rebuild the corpus and get the identical file". The file is
gzip. Gzip only fixes how to *unpack*; two compression libraries may pack the same text into
different bytes that unpack to the same thing. This machine's Python uses the zlib-ng library
(`zlib.ZLIB_RUNTIME_VERSION` prints `1.3.1.zlib-ng`); many other machines use classic zlib.
A correct rebuild elsewhere could therefore show a different checksum for `corpus.jsonl.gz`
and look like a failure.

**Where.** `src/evalbench/corpus.py`, function `corpus_gzip` (the `gzip.compress(...)` call).

**How it was noticed.** By printing `zlib.ZLIB_RUNTIME_VERSION` while writing the build, not by
a failing run: only one machine was available, so the difference itself was NOT reproduced
here. Treat it as a known property of gzip, not as something measured in this project.

**The test.** `tests/test_evalbench_corpus.py::test_build_info_matches_the_file` checks both
checksums against the committed file. `test_rebuilding_twice_gives_the_same_checksum` shows the
bytes do repeat on one machine.

**The fix.** `build_info.json` records two checksums: `sha256` of the compressed file and
`uncompressed_sha256` of the text inside. `build_corpus.py build --check` passes when the text
matches and says so plainly when only the compression differs. The manifest still pins the
compressed file, which is right for a file that is downloaded from the repository and never
rebuilt.

**Exercise.** `gzip.compress(data, mtime=0)` is used instead of `gzip.compress(data)`. Compress
the same bytes twice, a couple of seconds apart, without `mtime=0`, and compare the results
byte by byte. Which bytes differ, and what do they store?

## 3. The answer keys did nothing right after choosing a mode (2026-11-25)

**What went wrong, in plain words.** On the labelling page, pressing `U` straight after clicking
"Retest" in the side bar did nothing at all. The mode switch was a pair of radio buttons. A radio
button is an `<input>` element, and a click leaves the keyboard focus on it. A browser sends a
letter typed while an input has the focus to that input, as typing, so the page's keyboard
shortcuts never fired. One click anywhere else on the page and the keys worked again, which is
exactly the kind of fault a labeller would call "it sometimes ignores me".

**Where.** `ui/evalbench_label.py`, function `main`, the two side-bar controls for Task and Pass
(the two `st.sidebar.segmented_control(...)` lines; they used to be `st.sidebar.radio(...)`).

**How it was reproduced.** `benchmarks/evalbench/label_page_shots.py` drives the real page in a
real browser. Its step "click Retest, press U, wait for the reason step" timed out. Asking the
browser what had the focus (`document.activeElement`) printed `<input ... type="radio" ...>`.

**The failing test.** That browser script is the test: there is no pytest for it. Streamlit's
headless test tool (`AppTest`, used in `tests/test_evalbench_labelling.py`) clicks buttons
directly and has no idea of keyboard focus, so it passed the whole time. This is why the page
has to be driven in a browser before it is called working.

**The fix.** The two radios became `st.segmented_control`, which draws ordinary buttons. A
button can hold the focus without swallowing letters. The same reasoning is behind the note box
help text: after typing a note, press Enter and then Tab (or click outside) before using a key.
The script checks that too: it types `s` inside the note box and confirms no label was saved.

**Exercise.** Open the page on a temp copy, click inside the note box and press `S`. Then press
Tab and press `S` again. Which press saved a line in `labels/support.jsonl`, and why?

## 4. A "hand-worked" expected value that was itself wrong (2026-11-25)

**What went wrong, in plain words.** A new test said the passage "Heat at 80 C. Then heat at 80 C
again." contains the quote "heat at 80 C" twice. It contains it once: the first one starts with a
capital H. The code was right and the test was wrong.

**Where.** `tests/test_evalbench_labelling.py::test_null_passage_gives_the_nothing_at_this_address_view`;
the code it checks is `src/evalbench/labelling.py`, function `highlight`.

**How it was reproduced.** The test failed on its first run: `[False, True, False]` (one match)
against the expected `[False, True, False, True, False]` (two).

**The fix.** The expectation was corrected and now spells out the three pieces, with a comment
that matching is case-sensitive. Nothing in the code changed. Before "fixing" code to satisfy a
red test, check the expected value by hand a second time.

**Exercise.** In a Python prompt, run `"Heat at 80 C".find("heat")` and
`"Heat at 80 C".lower().find("heat")`. What does -1 mean, and which of the two does the labelling
page use when it decides what to highlight?

## 5. A word that came straight after a number stopped being a word (2026-11-25)

**What went wrong, in plain words.** The fact matcher first rewrites text so that "5 minutes" and
"5 min" become the same characters, `5min`. To do that it deletes the space between a number and
the letters after it. It also refuses to find a word in the middle of a longer word, so that
"amine" is not found inside "diamine": the character before the word must not be a letter or a
digit. Put the two rules together and "In example 1 the membrane" becomes `in example 1the
membrane`, where "the membrane" now has a digit in front of it and is refused. Two rules that
were each right made a wrong answer together.

**Where.** `src/evalbench/matching.py`, function `_left_ok`, the line `return not
before.isalpha()` (line 104 when this was written).

**How it was reproduced.** Change that line back to `return not before.isalnum()` and run
`.venv/bin/pytest tests/test_evalbench_matching.py`. One test goes red.

**The failing test.** `tests/test_evalbench_matching.py::test_a_word_straight_after_a_number_still_starts_a_word`.

**The fix.** A word may start after a digit; it may not start after a letter. `isalpha()` is true
for letters only, `isalnum()` for letters and digits. Numbers keep the stricter rule, so "90" is
still not found inside "190".

**Exercise.** In a Python prompt try `"1".isalpha()`, `"1".isalnum()`, `"μ".isalpha()` and
`"°".isalnum()`. Then explain why "m" is not found inside "μm".

## 6. The result in memory was not the result in the file (2026-11-25)

**What went wrong, in plain words.** `run()` builds a dictionary and a second function writes it
as JSON. A test read the dictionary and expected `["D4"]`, a list. It got `("D4",)`, a tuple.
JSON has no tuples: on the way to the file every tuple becomes a list. So the same result had
two shapes, one in memory and one on disk, and a test of one said nothing certain about the other.

**Where.** `src/evalbench/runner.py`, function `run`, its last line (line 605 when this was
written). The tuples come from `dataclasses.asdict` on `PooledRecall` in `evalbench/metrics.py`.

**How it was reproduced.** `.venv/bin/pytest tests/test_evalbench_runner.py -k pooled_recall`
failed with `('D4',) != ['D4']`.

**The failing test.** `tests/test_evalbench_runner.py::test_pooled_recall_by_hand`.

**The fix.** `run()` now ends with `json.loads(json.dumps(result, allow_nan=False))`: the result
goes through JSON and back before anybody sees it. What a test checks is exactly what the file
will hold, and a NaN (a "not a number" value that JSON does not allow) stops the run at once.

**Exercise.** Run `import json; json.loads(json.dumps({"a": (1, 2)}))`. What type is the value
now? Then try `json.dumps(float("nan"), allow_nan=False)` and read the error.

## 7. A test that would have frozen the real questions one day (2026-11-25)

**What went wrong, in plain words.** A test proved that the freeze command refuses the real
drafts by calling it with `--confirm` on the real dataset. Today it refuses, because every draft
still says DRAFT. On the day the owner finishes reviewing and deletes the last marker, running
the test suite would have frozen the questions and pinned them, with nobody having asked. The
test was green and still dangerous: it only worked because of today's data.

**Where.** `tests/test_evalbench_pools.py`, function
`test_real_drafts_are_not_frozen_and_no_real_pool_exists`.

**How it was reproduced.** By reading it, before it ever ran against changed data: ask of every
test that touches real files, "what does this do when the data is in its next state?"

**The fix.** The test never passes `--confirm` (without it the command cannot write), it checks
"no frozen questions, no pools" BEFORE it calls anything, and it compares the list of files in
the real dataset folder before and after.

**Exercise.** Find the two `assert not ... .exists()` lines at the top of that test. Why must
they come before the `cli.main(["build-pools", ...])` call and not after it?


## 8. A table that looked complete and was cut off at the edge (2026-11-25)

**What went wrong, in plain words.** The first HTML report passed every test and was still
wrong to look at. The per-label table had nine columns; the last three (recall, its interval,
F1) were pushed past the right edge of the page and simply not visible. In the recorded-run
table the "Range" column was cut off the same way, and on a phone-width screen the whole page
scrolled sideways. The cause was one style rule: the words that stand in for a missing value
("undefined: nothing to measure") were forbidden to wrap onto a second line, so each such cell
demanded its full width and the table grew wider than the page. A reader would have seen
precision and never known a recall column existed.

**Where.** `src/evalbench/report.py`, the `CSS` text, rule `.none` (it said
`white-space: nowrap`), and function `_per_label` (nine columns).

**How it was reproduced.** `.venv/bin/python benchmarks/evalbench/report_shots.py build WORK`
then `<python with playwright> benchmarks/evalbench/report_shots.py shoot WORK docs/evalbench/img`.
The script printed `phone width: sideways scroll of the whole page: True`, and the picture of
the expert section showed the table ending in the middle of a word.

**The failing test.** There is none in `pytest`, and that is the lesson: the tests read the
HTML as text, and as text all nine columns were there. Only a browser lays the page out. The
check is the line the `shoot` command prints (`sideways scroll: False` for every page) plus
looking at the pictures.

**The fix.** The stand-in words may wrap (`display:inline-block`, no `nowrap`); a score and
its interval share one cell (`with_interval`), so the per-label table has seven columns; the
fact lists use `minmax(0, 1fr)` so a long checksum breaks instead of widening the page; under
640 pixels the fact lists become one column.

**Exercise.** In `report.py`, put `white-space: nowrap;` back into the `.none` rule, run the two
commands above, and open `WORK/report-demo-made-up-labels--recorded.png`. Which column is gone?
Then run `.venv/bin/pytest tests/test_evalbench_report.py`. Does any test notice?

## 9. An expected list that I sorted in my head instead of by the alphabet (2026-11-25)

**What went wrong, in plain words.** A new test built a pool from two retrievers and checked
their names with `sorted(names) == ["keyword_question", "keyword_planned_terms"]`. The code was
right and the test failed. `sorted` puts text in alphabetical order, letter by letter: both
names start with `keyword_`, and then `p` (planned) comes before `q` (question). I had written
the expected list in the order I think of the retrievers, not in the order `sorted` returns.

**Where.** `tests/test_evalbench_retrievers.py`, function
`test_vector_search_without_its_pieces_is_skipped_and_says_why`, the line that checks
`tag["retrievers"]`.

**How it was reproduced.** `.venv/bin/pytest tests/test_evalbench_retrievers.py`: two failures
(the test runs twice, once per missing piece), each saying
`At index 0 diff: 'keyword_planned_terms' != 'keyword_question'`.

**The failing test.** The test itself. The message showed both lists held the same two names.

**The fix.** The order does not matter for what the test checks (which retrievers ran), so it
now compares sets: `set(tag["retrievers"]) == {KEYWORD_QUESTION, PLANNED_TERMS}`. A set has no
order, so the question "which order?" cannot be answered wrongly.

**Exercise.** In a Python prompt type `sorted(["b_question", "b_planned", "a"])` and predict the
answer first. Then say when you would compare two lists and when two sets.

## 10. One more key in a dictionary broke a test that compared the whole dictionary (2026-11-25)

**What went wrong, in plain words.** To report partial pools I added a count `pools_partial` to
the dictionary `evalbench validate` prints. An existing test compared that whole dictionary
with `==` against a hand-written one, so one extra key made it fail, although every old number
was unchanged. The test was right to be strict: it is the written list of what the validator
counts, and existing tests are not edited to make new code pass.

**Where.** `src/evalbench/runner.py`, function `_counts`; the test is
`tests/test_evalbench_runner.py::test_tiny_dataset_validates`.

**How it was reproduced.** `.venv/bin/pytest`: `Left contains 1 more item: {'pools_partial': 2}`.

**The fix.** The count moved out of `counts` into its own field, `Validation.partial_pools`
(with a default of 0, so every existing caller still works). It is a warning about how the
pools were made, not a count of what the dataset holds, so it reads better there anyway.

**Exercise.** `{"a": 1} == {"a": 1, "b": 2}` is False. Write the comparison that asks only
"does the second dictionary contain everything in the first?" (hint: `.items()` and `<=`).

---

## 11. The warning was in the file, four lines from the number it was about (2026-11-25)

**What went wrong, in plain words.** An old figure (precision 0.909) was measured on AI-written
labels. Every document that shows it must say so. In `docs/history/TRANSFER-CHECK.md` the warning was
added as a three-line note above a block of pasted program output. The key words landed on the
note's second line; then came the note's last line, the code fence and one line of output, and
only then the figure. A reader who jumps to the number sees no warning beside it. The words
were "in the file", which is what a person checks, but not "next to the number", which is what
a reader needs.

**Where.** `docs/history/TRANSFER-CHECK.md`, section 4, line 31. The check is
`tests/test_evalbench_docs.py`, function `lines_missing_the_warning`, which looks three lines
either side of the figure (`NEAR = 3`).

**How it was reproduced.** `.venv/bin/pytest tests/test_evalbench_docs.py` on the first run of
the new test. Nothing had to be broken on purpose: the test found a real case.

**The failing test.**
`tests/test_evalbench_docs.py::test_the_old_figure_never_appears_without_its_warning`, with the
message `say so within 3 lines: ['docs/history/TRANSFER-CHECK.md:31']`.

**The fix.** The note was reworded so that its last line, the one touching the output block,
carries the warning words. The pasted output itself was not edited: it is a record of what the
program printed.

**The first fix did not work, and that is the useful part.** The first rewording moved the
warning from the note's second line to its second line again: the sentence was rearranged, the
line breaks fell in the same places, and the test failed with the same message. It also failed
on a second file: this note, which quoted the figure while describing the bug. Reading the
rewritten paragraph, it looked fixed. Only counting lines (`sed -n 24,31p docs/history/TRANSFER-CHECK.md`)
showed that the warning was still four lines up. Run the test after the fix, not only before it.

**Exercise.** In `tests/test_evalbench_docs.py`, read `test_lines_missing_the_warning_by_hand`.
Line 11 of its made-up text holds the warning. Work out on paper which lines the window around
line 9 covers when `NEAR` is 3, then when it is 1. With `NEAR = 1`, which line numbers would
the function return? Change the constant, run the test, and check your answer. Put it back.

---

## 12. A test that passed only on the machine that had the optional packages (2026-11-25)

**What went wrong, in plain words.** Vector search needs two optional packages and a model
file. The adapter checks for the packages first; if one is missing it stops and says so, and
never looks for the model. One test has two cases: "a package is missing" and "the model is
missing". The second case replaced only the model lookup with one that fails. On the machine
where it was written both packages are installed, so the adapter got past the first check,
met the fake failure, and the test passed. On a fresh install neither package is there: the
adapter stopped at the first check, reported the packages, and the test, which expected the
model message, failed. The test was not testing the code alone. It was testing the code plus
whatever happened to be installed.

**Where.** `tests/test_evalbench_retrievers.py`,
`test_vector_search_without_its_pieces_is_skipped_and_says_why`, the `else:` branch (case
`model`). The code it exercises is `vector_search_problem` in
`src/evalbench/adapters/patentflow.py` (line 92), which was right all along.

**How it was reproduced.** Clone the repository into an empty folder, make a new virtual
environment, `pip install -e ".[dev]"` (which does not install the optional packages), then
`pytest -q`. One failure:

```
assert 'is not in the Hugging Face cache' in
  "skipped: optional package(s) not installed: onnxruntime, tokenizers (pip install -e '.[artsearch]')"
```

In the working copy all 368 tests passed, before and after. Only the clean clone showed it.
CI would have shown it too, on the first push.

**The failing test.** The `[model]` case of the test named above.

**The fix.** The `model` case now also sets `EMBEDDING_PACKAGES` to `("json",)`, a module every
Python has, so the package check passes on any machine and the case reaches the model check
it exists to test. The adapter was not changed.

**Exercise.** `importlib.util.find_spec("json")` returns something;
`importlib.util.find_spec("a_package_nobody_installed")` returns `None`. Try both in a Python
prompt. Then answer without running anything: if `onnxruntime` were installed but `tokenizers`
were not, which message would `vector_search_problem()` return, and would it mention the model?
Read the function to check.

## 13. Five tests failed the moment the first real labels were committed

**In plain English.** Five tests checked that the real dataset had no expert label yet. That was
true for every day the tests existed, so they passed. On 2026-11-25 the first 60 labels were
committed, the statement stopped being true, and the tests failed. Nothing in the program was
broken: the tests had pinned a moment in time, not a rule.

**Where.** `tests/test_evalbench_runner.py` (`test_real_dataset_validates`,
`test_real_run_shows_nulls_not_zeros_for_expert_scores`,
`test_real_run_counts_items_and_keeps_ai_labels_apart`), `tests/test_evalbench_report.py`
(`test_real_report_expert_section_awaits_labels_and_shows_no_percentage`) and
`tests/test_evalbench_support_items.py`
(`test_legacy_gold_became_provisional_ai_labels_in_a_separate_file`).

**How it was reproduced.** Commit `datasets/patent-chem-v1/labels/support.jsonl`, run
`.venv/bin/pytest | tail -1`: `5 failed, 363 passed`. One of the messages:

```
assert ('scored', None, 60) == ('awaiting expert labels', 'awaiting expert labels', 0)
```

**The failing tests.** The five named above.

**The fix.** The rule these tests protect is "a dataset nobody has labelled shows the words
'awaiting expert labels' and no number". That rule is now tested on a copy of the real dataset
with the `labels/` folder left out (`copy_without_expert_labels` in `tests/evalbench_dummy.py`),
so it holds whether or not the real one has labels. One new test runs the real dataset as it
is and checks what must hold at any stage: 200 items, each in one status, and the expert score
counting exactly the settled items. No program code changed.

**Exercise.** A test can check a rule ("an unlabelled dataset shows no score") or a snapshot
("this dataset has 0 labels today"). Open `tests/test_evalbench_runner.py`, find
`test_real_run_counts_items_and_keeps_ai_labels_apart`, and say which of its assertions are
rules and which are snapshots. Which ones will need the unlabelled copy for ever?

## 14. "(wt. %)" ended the sentence, and the subject of the statement was lost (2026-11-25)

**In plain English.** The checker compares a statement with the quote offered as its evidence.
When the quote is short ("(1.5-2.5)% Ti") the statement needs words the quote does not have
("the cobalt based filler alloy"), and the checker may take them from the sentence the quote
stands in. To find that sentence it walks back from the quote to the last full stop followed by
a space. In a patent the last full stop before a list of percentages is very often the one in
"(wt. %)". So the "sentence" began at "%) of ..." and the subject, which stands before the
abbreviation, was thrown away. The checker then said the statement's words were not there, and
rejected a statement that a reader would accept at once. The code's own comment called a short
sentence "the safe direction". It is safe against letting a wrong statement through. It is not
safe against rejecting a right one, and nobody had measured that side.

**Where.** `src/patentflow/pipeline/verification.py`. In version 3: `quote_context` (line 265),
which cut at every match of `_SENTENCE_END` (line 259, the pattern `[.!?]\s+`). In version 4:
`_ABBREVIATION` (line 305), `_sentence_ends` (line 313) and `quote_context` (line 326).

**How it was reproduced.** With made-up text, not with a benchmark item:

```python
from patentflow.pipeline.verification import normalize, quote_context
p = normalize("A filler alloy is described. The cobalt based filler alloy comprises in weight "
              "percentage (wt. %) of (3.0-5.0)% Cr, (1.5-2.5)% Ti, and cobalt to balance.")
quote_context(p, normalize("(1.5-2.5)% Ti"))
# version 3: '%) of (3.0-5.0)% cr, (1.5-2.5)% ti, and cobalt to balance.'
```

**The failing tests.** In `tests/test_verification.py`:
`test_b_an_abbreviation_does_not_end_the_sentence_around_the_quote` (the context began at
"%) of"), `test_b_the_subject_before_an_abbreviation_reaches_the_verdict` (the verdict was
`unsupported`) and `test_b_each_listed_abbreviation_is_not_a_sentence_end`, once per abbreviation.

**The fix.** `_sentence_ends` yields the same matches as before, except a full stop that comes
straight after a listed abbreviation: wt., vol., e.g., i.e., fig., figs., approx., vs., et al.,
and ca. and no. when a digit follows. The list is short on purpose. The text is lower case by
then, so "al." alone could be the element at the end of a sentence ("the remainder being Al.");
it counts only as "et al.". For the same reason "ca." and "no." count only before a digit. "c."
and "f." are not on the list, because "at 400 °C. The sheet ..." really ends a sentence;
`test_b_a_real_sentence_end_still_ends_the_context` holds those cases in place.

**What the fix did not do.** It made one statement pass that the labeller calls `partial`
(`sys-01f158ebbcdc`), and another of the ten items is still rejected for a cut of the same kind
that the list leaves alone, at "1070° C. for 10 h". Both are written up in `CHECKER-V4.md`. A fix can be correct for the
bug it was written for and still move a figure the wrong way; that is why the old and the new
checker were run side by side (`benchmarks/evalbench/compare_verifier.py`) before anything was
committed.

**Exercise.** In a Python prompt, run `import re; re.split(r"[.!?]\s+", "It was heated at 400° C. for 2 h, e.g. in air. Fig. 3 shows it.")`.
Count the pieces. How many sentences does a reader see? Which cuts are wrong? Now look at
`_ABBREVIATION` in `verification.py`: which of the wrong cuts does version 4 repair, which does
it leave, and why was the one it leaves not simply added to the list?

## 15. The page saved a reason that does not belong to the label (2026-11-26)

**What went wrong, in plain English.** A label that is not `supported` needs a reason. The
guide pairs them: `invalid_citation` means "the quote is not at the cited address", and its
reason is `quote_not_in_passage`. That reason goes with no other label. The labelling page
offered all seven reasons after any label and saved whatever was pressed. Five records in the
real label file carry a pair that does not fit (four items: `con-E038`, `sys-14cf794a7734`,
`sys-0ac5b1c26efc`, `sys-256602db1132`). The report then counts "quote not in passage" under
`partial`, which reads as a different kind of error than the one the labeller saw.

**Where.** Nothing checked the pair. `src/evalbench/schema.py`, `SupportLabelRecord._reason_rules`
checks that a reason is present, not which one. `src/evalbench/labelling.py`, function
`make_record` (line 450) passed label and reason straight to the record. `ui/evalbench_label.py`,
function `support_keys`, drew every reason key for every label.

**How it was reproduced.** On a temp dataset, with the rule switched off:
`session.record(("support", "t01"), SupportLabel.partial, reason=ErrorReason.quote_not_in_passage)`
wrote a line. No error.

**The failing tests.** `tests/test_evalbench_labelling.py`:
`test_session_refuses_a_reason_that_does_not_belong_and_writes_nothing`,
`test_page_greys_out_the_reasons_that_do_not_belong`, `test_reasons_offered_for_each_label_by_hand`;
and four in `tests/test_evalbench_reason_rule.py`. With the rule switched off, 7 fail.

**The fix.** One function says whether a pair fits: `reason_mismatch` in
`src/evalbench/schema.py` (line 125). It is used in three places. `make_record`
(`labelling.py` line 487) refuses the pair before a record exists. The page greys out the keys
that do not fit (`ui/evalbench_label.py` line 212, `reasons_for` in `labelling.py` line 100).
`evalbench validate` (`_check_reason_pairs`, `runner.py` line 180) reports a mismatched record
made after the rule as a PROBLEM.

**Why the rule is not inside the record itself.** That would be the shortest fix: three lines
in `_reason_rules`. But the label file is append-only, and it already holds five lines that
break the rule. A record that refuses to load them would make the whole file unreadable, and
"fix the old lines" is exactly what an append-only file forbids. So the old lines are listed
in one NOTE by `evalbench validate` and left as the labeller made them. The dividing line is a
time, `REASON_RULE_SINCE` in `runner.py` (line 94).

**Exercise.** Read `reason_mismatch`. It returns `None` when the reason is `None`. Write down
which records that lets through (think of a `supported` label, and of an AI-written label).
Then find the rule in `SupportLabelRecord._reason_rules` that already stops an expert from
leaving the reason out. Why is it better that each rule lives in one place only?

## 16. An expert score that looked like a result on its own (2026-11-26)

**What went wrong, in plain English.** Not a crash: a page that was true line by line and
still misleading. The report printed "accuracy 65.3%" against expert labels, and the facts
that tell a reader how far to trust those labels (the labeller missed planted faults, 16 labels
followed an AI's answer) were in another document, `LABEL-LOG.md`. A figure travels; the
document beside it does not.

**Where.** `src/evalbench/report.py`, function `section_expert`: it printed the score block
whenever the result had an expert score.

**How it was reproduced.** `evalbench run` then `evalbench report` on the real dataset: the
expert section held the figures and no word about the labels.

**The failing test.** `tests/test_evalbench_beside_score.py`,
`test_expert_figures_are_withheld_when_the_result_has_no_block` (seen to fail first with
"expert figure 95% with no controls block in the section"), and
`test_real_report_shows_no_expert_figure_alone`.

**The fix.** `evalbench run` works out three things and writes them into the result
(`beside_the_score` in `src/evalbench/label_facts.py`, line 99): what the checker does on
faults planted on purpose (no human label needed), what the labeller did on the same planted
faults, and how many labels were AI-led. `section_expert` prints them above the scores
(`beside_block`, `report.py` line 414). If the result does not carry them, the section prints
no figure at all (`report.py` line 513) and says why.

**Three older tests had to change.** They rendered an expert figure with nothing beside it,
which is what the new rule forbids. They now run with a facts file for the test dataset
(`scored` in `tests/test_evalbench_report.py`); what they assert is unchanged.

**Exercise.** `docs/evalbench/label-log-facts.json` holds lists of item ids and no counts.
The counts ("0 of 6", "16 of 72") are worked out on every run. What could go wrong if the
file held the counts instead, and somebody later corrected a label?

## 17. A check that searched the text of a schema found a word in a comment (2026-11-26)

**Cause, in plain English.** Local Qwen silently ignores a JSON schema that uses `maxLength` or
`pattern`, so the model client refuses such a schema before sending it. The first version of
that check turned the schema into text and looked for the word. But a Pydantic class's
docstring becomes the schema's `description`, and the judge's answer class had a docstring
that said "No `maxLength` and no `pattern` anywhere". The schema USED neither word as a rule;
it only MENTIONED them. A text search cannot tell using from mentioning.

**Where.** `src/evalbench/llm.py`, function `answer_schema` (the check), and
`tests/test_evalbench_judge.py`, which made the same mistake with `str(schema)`.

**How it was reproduced.** `.venv/bin/pytest tests/test_evalbench_judge.py`: the test
`test_the_answer_schema_has_nothing_that_switches_structured_output_off` failed with
"'maxLength' is contained here: ... No `maxLength` and no `pattern` anywhere".

**The failing test.** That one, seen to fail. Added after the fix:
`test_a_description_that_mentions_a_banned_word_is_not_a_banned_key`.

**The fix.** `schema_keys` in `src/evalbench/llm.py` walks the schema and collects every KEY
(the names on the left of each colon), going into nested dictionaries and lists. The check
asks whether a banned word is one of those keys. A word inside a description is a value, not
a key, so it no longer counts.

**Why it mattered more than it looks.** The check in `answer_schema` searched for the word in
double quotes, the test searched without them. So the client let the schema through and the
test refused it: two checks of one rule that disagreed. The key walk is now the only way
either of them asks the question.

**Exercise.** A field declared as `text: str = Field(max_length=10)` puts `"maxLength": 10`
into the schema. Write down what `schema_keys` returns for
`{"properties": {"text": {"type": "string", "maxLength": 10}}}`, then check it in a Python
shell.

## 18. The second try could not succeed, because it was the same request (2026-11-26)

**Cause, in plain English.** The relevance judge asks the model about one part of a document
and, when no usable answer comes back, asks once more. The first version asked the second time
with exactly the same request. The model runs at temperature 0 with a fixed seed, which means
the same request gives the same answer every time. The answer that failed was a long sentence
cut off at the token limit, so the JSON never closed. Asked again the same way, it was cut off
at the same word. A retry that changes nothing is not a retry.

**Where.** `src/evalbench/relevance_judge.py`, function `_ask`, the loop
`for _ in range(2):` (now `for room in (max_tokens, max_tokens * 3):`).

**How it was reproduced.** It showed in the real run: `var/evalbench/relevance_judge/failures.jsonl`
held one document with "the answer does not fit RelevanceAnswer" and the first 200 characters
of an answer that stops mid-sentence. In a test it is reproduced with a scripted model that
fails on its first request only.

**The failing test.** `tests/test_evalbench_relevance_judge.py`,
`test_an_answer_cut_off_is_asked_again_with_more_room_not_the_same_way_twice`. Seen to fail
with `[250, 250]`: both requests had 250 tokens of room.

**The fix.** The second try gets three times the room (750 tokens). Only if that fails too is
the part cut in two. The support judge already did this (`judge.py`, `judge_item`); the new
judge had not copied it.

**What it did not change.** No rule about what a grade means. Pairs judged before the fix were
not judged again; the document that had failed was judged on the next start of the run, which
skips what is finished.

**Exercise.** Why would the same retry be reasonable for a model running at temperature 0.8?
What would you log to tell "cut off at the limit" apart from "the server was down"?

## 19. A run of hours kept everything in memory until its last line (2026-11-26)

**Cause, in plain English.** `run_recorded` ran every question of every repeat, built one big
dictionary at the very end and returned it, and only then did the command line write a file.
With the mock model a run takes under a second, so nobody noticed. With the real model one
question took 216 seconds, which makes the full run (12 questions, 3 repeats) about two hours.
For those two hours nothing was on the disk and nothing was printed. If the process had died
in the last question, every finished repeat would have been lost, and while it ran there was
no way to tell "working" from "stuck".

**Where.** `src/evalbench/recorded.py`, function `run_recorded` (the result was assembled
after the `for number in range(1, repeats + 1):` loop), and `src/evalbench/cli.py`, function
`cmd_run_recorded` (one `write_result` call after `run_recorded` returned).

**How it was reproduced.** By reading the code before the first real run, then with a test:
a spy on `write_result` counts how many repeats are in the file each time it is written.

**The failing test.** `tests/test_evalbench_recorded.py`,
`test_the_cli_writes_the_file_after_each_repeat` (seen to fail: the file was written once,
with 3 repeats, where `[1, 2, 3]` was expected) and
`test_progress_is_handed_out_after_every_question_and_every_repeat`.

**The fix.** `run_recorded` takes two callbacks. `on_question(repeat, entry)` is called after
every question; the command line prints one line and flushes it. `on_repeat(result)` is called
after every repeat with a full result file of the repeats done so far; the command line
writes it to the same path each time. The file says `"complete": false` until the last repeat
is in, and the report prints "UNFINISHED: 2 of 3 repeats" for such a file.

**What it did not change.** There is no resume: a run that dies is started again from repeat
1. The finished repeats in the file are still a record (each has its own manifest).

**Exercise.** `print(..., flush=True)`: what happens to a printed line when the output goes to
a file instead of a terminal and `flush` is left out? Try `python -c "import time;
print('a'); time.sleep(30)" > /tmp/out.txt &` and read the file after five seconds.

## 20. One unforeseen error would have ended the whole run (2026-11-26)

**Cause, in plain English.** The loop over the questions caught `AdapterError` only. That is
the error an adapter raises on purpose ("I cannot do this"). Any other error (a `ValueError`
from a status the adapter does not know, a `KeyError`, a validation error) would have left the
loop, left `run_recorded`, and ended the process with nothing written. A question failing is
a fact about the system under test, and the run exists to record such facts.

**Where.** `src/evalbench/recorded.py`, function `run_recorded`, the line
`except AdapterError as e:` (now `except Exception as e:`).

**How it was reproduced.** With a scripted adapter that raises `ValueError` on its first call
(class `Crashing` in the test file). Before the fix the test ended with that `ValueError`.

**The failing test.** `tests/test_evalbench_recorded.py`,
`test_an_unexpected_error_fails_one_question_and_the_run_goes_on`.

**The fix.** Every exception fails that one question. An unforeseen one is written into the
result as `unexpected ValueError: ...` and its traceback is printed to the log, so it can be
found and fixed afterwards. The repeat it happened in has no totals (same rule as before for
a failed question), and the other questions and repeats still run.

**Why catching everything is acceptable here and usually is not.** A broad `except` normally
hides bugs. Here it does the opposite of hiding: the error text goes into the result file,
the traceback into the log, and the repeat loses its totals so nobody can miss it.

**Exercise.** `KeyboardInterrupt` (Ctrl-C) is not caught by `except Exception`. Why is that
what you want here? (Look up which class `KeyboardInterrupt` inherits from.)

## 21. The pidfile named a process that had already gone (2026-11-26)

**Cause, in plain English.** The smoke test was started with
`setsid nohup python script.py & echo $! > file.pid`. `$!` is the process the shell started,
which is `setsid`. `setsid` started Python as a new process and exited at once. So the file
held the number of a process that no longer existed, while Python ran under another number.
`ps -p $(cat file.pid)` printed nothing, which reads as "the run is dead" when it was alive.
Stopping "by PID" with that file would have stopped nothing.

**Where.** Not in the repository: the shell line used to start a detached run.

**How it was reproduced.** `ps -p <pid from the file>` printed nothing; `pgrep -af
smoke_q01.py` showed the same script running under a number two higher.

**The fix.** Let the process write its own number, then turn into Python without a new
process: `setsid nohup bash -c 'echo $$ > run.pid; exec python ...' > run.log 2>&1 &`.
`$$` is the shell's own number and `exec` replaces that shell with Python, so the number
stays the same. Checked: `ps -p $(cat run.pid)` then shows the Python command.

**Exercise.** What does `exec` do differently from running a command the normal way? What
would the pidfile hold if `exec` were left out, and would `kill` on it stop Python?

## 22. A row's label carried one run's counts beside the other run's figure (2026-11-26)

**Cause, in plain English.** `evalbench compare` puts two runs on one row. The text at the
left of the row (the label) was built from run A alone, and the counts were part of that
text: "'supported' precision (37 of 37)". Run B's figure on the same row was 0.976, which is
40 of 41. So the row said "37 of 37" and showed a figure that was not 37 of 37. Nothing was
computed wrongly; a true number stood under a label that belonged to another number.

**Where.** `src/evalbench/compare.py`, function `_support_metrics` (the labels were f-strings
with the counts inside) and function `compare` (the row takes its label from the first side:
`first = ma or mb`).

**How it was reproduced.** `evalbench compare` on checker version 3 against version 4, real
dataset: the precision row read "(37 of 37)" with B at 0.976.

**The failing test.** `tests/test_evalbench_compare.py::
test_a_row_label_never_carries_the_counts_of_one_side`: a label may hold no digit, and each
side must carry its own counts. Seen failing on "accuracy against expert labels (n=5)".

**The fix.** The counts moved out of the label into the figure of each side (`Metric.hits`,
`Metric.of`), and are printed with it: "0.976 = 40 of 41 (0.874 to 0.996)". Checked on the
same two runs.

**Exercise.** A value that is shared by two things must not be built from one of them. Find
`first = ma or mb` in `compare`. Which other fields of the row are taken from `first`, and
could any of them differ between the two runs?

## 23. One recorded run became a new run after every repeat (2026-11-26)

**Cause, in plain English.** A run's id in the registry was built from the result's
`created_at`. For the reproducible tier that is fine: the result is written once. A recorded
result is written again after every repeat, and each write stamps a new `created_at`. So the
same run got a different id after repeat 1, repeat 2 and repeat 3, and the registry would
have listed three runs, two of them "unfinished" for ever.

**Why the tests did not see it.** The test ran three repeats on the tiny dataset in well
under a second. `created_at` is kept to the second, so all three writes carried the same
time and the same id. The test passed because the test was fast, not because the code was
right. A real repeat takes half an hour.

**Where.** `src/evalbench/registry.py`, function `describe_run` (the line that built `stamp`
and the `described` dictionary that is hashed into the id).

**How it was reproduced.** `evalbench runs --add var/evalbench/recorded/run-1.recorded.json`
on the real, unfinished run: the id came out as `rec-20261126T083147Z-...`. 08:31:47 is when
repeat 1 was WRITTEN; the run began at 07:58:51.

**The failing test.** `tests/test_evalbench_compare.py::
test_a_recorded_run_keeps_its_id_from_the_first_repeat_to_the_last`: it takes the three
results a run hands over, gives each a `created_at` an hour apart as a real run would, and
asks for one registry entry.

**The fix.** A recorded run's id is made from `started_at` of its first repeat's manifest,
which never changes; `created_at` is still stored, outside the id. Checked on the real run:
the id is now `rec-20261126T075851Z-4cd51c`.

**Exercise.** The tiny test passed for a reason that had nothing to do with the code under
test. Find another test in this file whose result could depend on how fast it runs. What
would you change in it so that it does not?

## 24. A new command called a function its file had never imported (2026-11-26)

**What went wrong, in plain words.** The new command `evalbench top-up-pools` crashed the
moment it was used: `NameError: name 'top_up_pools' is not defined`. The function existed
and worked. It lived in `evalbench/pools.py`, and `evalbench/cli.py` used its name without
importing it. In Python a name from another file exists in this file only after an `import`
line brings it in. Nothing checks that when the file is loaded: a function body is only
looked at when it runs, so `import evalbench.cli` succeeded and every other command worked.

**Where.** `src/evalbench/cli.py`, function `cmd_top_up_pools`, the line
`done = top_up_pools(` (line 332), and the import at line 29, which listed `build_pools`
and not `top_up_pools`.

**How it was reproduced.** `tests/test_evalbench_adapter_prooflayer.py`, test
`test_top_up_refuses_what_it_cannot_do_honestly`, calls the command the way a person would:
`cli.main(["top-up-pools", ...])`. It failed with the NameError. The five tests that called
the function directly passed, which is exactly why a test through the command was needed.

**The fix.** `top_up_pools` was added to the import line.

**Verified.** The same test passes; the command was then run on the real dataset (output in
`docs/prooflayer/EVAL.md` section 3).

**Why the linter did not catch it first.** It would have: `ruff check` reports an undefined
name (rule F821). The test simply ran before the linter did. Either one is enough; neither
was run before the first try.

**Exercise.** Open a Python prompt and type `def f(): return g()`. No error. Now call `f()`.
Why does the error come at the call and not at the `def`? What does that tell you about a
command nobody has run yet?

## 25. Every question scored 0 because the adapter spoke of chunks and the matcher of passages (2026-11-26)

**Cause, in plain English.** A recorded run counts how many of a question's required facts
the system's answer contains. Rule 1 of the matcher: the claim must cite one of the fact's
evidence passages, "same document, same passage". The benchmark names a passage like
`US20210001279A1:[0074]`. The ProofLayer engine does not know those names. It cut each
document into its own chunks and names them like `chk_90443b4ba056a0b2`. The new
`run_question` handed the chunk id over in the field `passage_id`. A chunk id can never equal
a benchmark passage id, so no claim could match any fact, whatever it said. The run printed
`recall 0.000` for eleven questions in a row. Nothing crashed. A wrong zero looks exactly
like a bad system.

**Where.** `src/evalbench/adapters/prooflayer.py`, method `ProofLayerAdapter._cited`, the
line `passage_id=evidence.chunk_id`.

**How it was reproduced.** The first recorded run of the engine's pipeline: 11 of 11
finished questions at recall 0.000, while the live output of the same pipeline showed claims
quoting the very documents the facts cite. Two runs that cannot both be right. The matcher's
first docstring line said what it compares. The run was stopped by its process number; no
result file had been written.

**The failing test.** `tests/test_evalbench_adapter_prooflayer.py::
test_a_full_question_runs_the_pipeline_and_hands_over_kept_and_dropped_claims`, the line
`assert kept.passage_id == "P1:p1"`. Seen failing with
`AssertionError: assert 'chk_90443b4ba056a0b2' == 'P1:p1'`.

**The fix.** `ProofLayerAdapter._benchmark_passage`: the quote (in the source's own
characters, found again in the chunk) is looked up in the passages of the benchmark
document, with spaces and line breaks squeezed on both sides. The passage that holds it
gives the id. A quote from the title, or one that runs across two passages, sits in no single
passage: the claim keeps its chunk id, can match nothing, and the run counts it under
`claims_without_benchmark_passage` so the loss is visible. Verified: the test passes, and the
same run then showed matches (0.250, 0.250, 0.400, 0.200 on questions 4 to 7).

**The lesson.** Two systems that both say "passage" may mean different things. And a score of
exactly zero on everything is a reason to check the plumbing before believing the score.

**Exercise.** One chunk of 1,200 characters holds three benchmark passages. The model quotes
a sentence from the second. Which id must the adapter hand over, and what would go wrong if
it handed over the id of the first passage in the chunk?

## 26. The "wrong number" fault was planted in a reference number (2026-11-26)

**What happened, in plain English.** The script that plants faults for `datasets/papers-mini-v0`
changes one number of a sentence. It was told to leave reference numbers alone, such as `[12]`.
In the first build it turned `[11, 40, 47]` into `[11, 41, 47]`. That is not a fault in what the
sentence says: the sentence says the same thing and points at a different paper. An item like
that would have been counted as "a planted fault", and a checker that rejected it would have
been praised for nothing.

**The cause.** The rule was one regular expression with a "lookbehind": a test on the ONE
character in front of the number. In front of 12 in `[12]` there is a bracket, so 12 was left
alone. In front of 40 in `[11, 40, 47]` there is a space. A lookbehind cannot ask "am I
somewhere inside a bracket?"; it can only look at a fixed number of characters.

**Where.** `src/evalbench/planted.py`, function `plant_number`, the pattern `_NUMBER`.

**How it was reproduced.** Not by a test at first: by READING the 24 number faults of the first
build before any checker was run on them. Then by one line:
`plant("number", "... adolescents [11, 40, 47] in most cases.")` returned a statement with 41.

**The failing test.** `tests/test_evalbench_planted.py::
test_number_fault_leaves_every_number_of_a_reference_list_alone`. Seen failing with
`assert Planted(statement='... [11, 41, 47] in most cases.', ...) is None`.
Three more tests in the same block failed for three more wrong faults found the same way:
"GPT-4V" read as 4 volts, "202K video clips" read as 202 kelvin, and a table caption used as a
sentence.

**The fix.** The brackets are found first, as stretches of the sentence
(`_SQUARE_BRACKETS = \[[^\]]*\]`), and a number that starts inside one is skipped. Verified:
the four tests pass, the dataset was rebuilt (250 items, down from 254), and the number faults
were read again: no reference number among them.

**The lesson.** A generator of test items is an instrument, and an instrument is checked
before it is used. Had the checker been run first, "24 of 24 number faults rejected" would have
looked fine and held two items that were not faults.

**Exercise.** `re.search(r"(?<!\[)\d+", "[7] and [8, 9]")` finds a number. Which one, and why
that one and not 7? Then write the two lines that skip every number inside square brackets
without a lookbehind.
