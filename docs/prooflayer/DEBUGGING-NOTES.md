# ProofLayer debugging notes

One entry per meaningful bug met while building ProofLayer: what went wrong in plain words,
where, how it was reproduced, the test that failed, the fix, and a short exercise.
Newest entry last. The notes for EvalBench are in `docs/evalbench/DEBUGGING-NOTES.md`.

---

## 1. A copy of a checked object was not checked (2026-11-26)

**What went wrong, in plain words.** The data model is built on a promise: an object that
exists has passed its rules. A span holds at least one character. A claim marked `supported`
has a quote that was found. Code that receives such an object does not check again.

Pydantic checks the rules when an object is BUILT. It also offers a shortcut for "the same
object with one field different": `thing.model_copy(update={...})`. That shortcut does not
run the rules. It copies the object and writes the new values straight in. So one line could
produce a span that ends before it starts, or an answer marked `supported` whose claims are
not, and every piece of code downstream would trust it.

It was caught before it caused a wrong result. The first draft of the module's docstring
said that making the models read-only (`frozen=True`) closed this door. Checking that
sentence before leaving it in showed it was false: `frozen=True` stops `span.char_end = 2`,
and does nothing about `model_copy`.

**Where.** `src/prooflayer/models.py`, class `Model`, method `model_copy` (line 60). Before
the fix the class had no such method and inherited Pydantic's.

**How it was reproduced.** Calling Pydantic's version directly on a ProofLayer span:

```python
from pydantic import BaseModel
from prooflayer.models import SourceSpan

span = SourceSpan(document_id="d", page_number=1, char_start=4, char_end=10)
bad = BaseModel.model_copy(span, update={"char_end": 2})
print(repr(bad), "| length", bad.char_end - bad.char_start)
```

Output on 2026-11-26:

```
SourceSpan(document_id='d', page_number=1, char_start=4, char_end=2, bbox=None) | length -2
```

A span of length minus two, with no error.

**The failing test.** `tests/test_prooflayer_models.py::test_a_changed_copy_is_checked_again`.
Run with the fix taken out, it fails with `Failed: DID NOT RAISE ValidationError`.

**The fix.** `Model.model_copy` now makes the copy as before and, when anything was changed,
rebuilds the object from its plain data with `model_validate`, which runs every rule. A copy
with nothing changed is returned as it is. Every ProofLayer model inherits from `Model`, so
all of them get it. The cost is one extra pass over the object's data for each changed copy.
For a `Document` with hundreds of pages that is slow, so do not change a document by copying
it in a loop; build the new pages and construct one new `Document`.

**What the fix caught at once.** A test written minutes later made "page 2" by copying page 1
with `update={"page_number": 2}`. The copy was refused: the blocks inside still said page 1.
The test was wrong, the model was right, and without the fix the test would have gone on
with a page that contradicted itself.

**A second, smaller lesson from the same test.** The first version of the test expected the
message "at least one character" for `char_end=0` and got a different one: "Input should be
greater than or equal to 1". Pydantic checks each field's own limits (`Field(ge=1)`) BEFORE
it runs the rules that look at several fields together (`@model_validator(mode="after")`).
When the first kind fails, the second kind never runs. A test that matches on an error
message has to know which of the two will speak first.

**Exercise.** In a Python prompt, build `SourceSpan(document_id="d", page_number=1,
char_start=4, char_end=10)`. Try three things and note which raise an error:
(a) `span.char_end = 2`, (b) `span.model_copy(update={"char_end": 2})`,
(c) `span.model_copy(update={"char_end": 20})`. Then answer: why is (c) allowed, and what
would have to exist for the model to know whether offset 20 is still inside the page?
(Hint: look at what `Document.span_text` needs that a `SourceSpan` alone does not have.)

---

## 2. A constant changed on a module that only passes it on changes nothing (2026-11-26)

**What went wrong, in plain words.** The support checker's rules moved from PatentFlow's file
into the engine (`src/prooflayer/verify/rules.py`). PatentFlow's file kept the old names by
importing them: `from prooflayer.verify.rules import CONTEXT_CHARS, FRAMING_WORDS, ...`.

`benchmarks/evalbench/compare_verifier.py` finds out which rule a verdict depends on by
switching one rule off: it runs a COPY of the checker's source as a module and overwrites a
constant in the copy (`CONTEXT_CHARS = 300`, `FRAMING_WORDS = frozenset()`). After the move
the copy was a copy of PatentFlow's file, which only holds a second NAME for each constant.
Overwriting that name pointed it at a new value and left the engine's own name alone. The rule
functions live in the engine and read the engine's names. So nothing was switched off.

Nothing crashed. The script ended with exit code 0 and printed a full report in which every
changed item was "not attributed" and the row for a 300-character window showed the figures
of the 600-character window. A wrong table that looks like a right one is the worst kind of
failure for a measuring script.

**Where.** `benchmarks/evalbench/compare_verifier.py`: `new_source()` (which file is copied),
`with_rules_off()` and `windows()` (where the constant is overwritten). The rule that makes it
so is Python's: a function looks its global names up in the module it was DEFINED in, not in
the module it was imported into.

**How it was reproduced.** The moved code with the unchanged script, against the output saved
before the move (the diff is shortened here):

```
$ .venv/bin/python benchmarks/evalbench/compare_verifier.py > after.txt; echo $?
0
$ diff before.txt after.txt
<     sys-a849ef0ffdb6 (label supported): partial -> supported [B window]
>     sys-a849ef0ffdb6 (label supported): partial -> supported [not attributed]
<     A framing words: 1
<     B abbreviations: 9
<     B window: 8
>     not attributed: 15
$ .venv/bin/python benchmarks/evalbench/compare_verifier.py --windows | diff windows_before.txt -
<   300 | 20 of 20 | 18 of 20 | 4 of 12 | 1 of 3 | 17 of 35
>   300 | 20 of 20 | 18 of 20 | 5 of 12 | 1 of 3 | 22 of 35
```

**The failing tests.** `tests/test_verification_moved.py`:
`test_switching_the_framing_words_off_moves_a_verdict` and
`test_a_smaller_context_window_moves_a_verdict`. Each builds one made-up item whose verdict
must move when the rule is switched off. Before this step no test ran the script's switches at
all, which is why only a saved copy of the output could show the damage.

**The fix.** The script now copies the ENGINE's file and sets the constant on that copy
(`live_checker(source, CONTEXT_CHARS=300)`), then puts PatentFlow's `check_fact_with` around
it. `live_checker` refuses a constant name the rule file does not have, so a renamed constant
stops the script instead of silently switching nothing. The trap itself is kept visible by
`test_a_constant_set_on_the_old_path_changes_nothing`.

**Verified.** The 50 lines of output equal the output before the move except line 2 (the name
and sha256 of the file read); `--windows` is identical.

**Exercise.** In a Python shell: `from patentflow.pipeline import verification as v` and
`from prooflayer.verify import rules as r`. Check `v.CONTEXT_CHARS is r.CONTEXT_CHARS`. Now set
`v.CONTEXT_CHARS = 10` and look at `r.CONTEXT_CHARS`. Which of the two does
`v.quote_context(...)` read, and why? (Hint: `v.quote_context.__module__`.)

---

## 3. `@dataclass` crashed in a module that is not registered (2026-11-26)

**What went wrong, in plain words.** The first version of the engine's rule file returned its
result as a `@dataclass`. Imported normally it worked. Run the way `compare_verifier.py` runs
it, as a copy of the source that is executed into a fresh module object, it crashed while the
file was still being read.

The cause: the file starts with `from __future__ import annotations`, which keeps every type
hint as a piece of text. To decide whether a field is a special one, `@dataclass` then looks
the class's module up in `sys.modules`, the list of modules Python has imported. The copy was
never put in that list, so the lookup returned `None` and the next line used it as a module.

**Where.** `src/prooflayer/verify/rules.py`, class `RuleResult`. The crash itself is inside
Python: `dataclasses.py`, `_is_type`, `ns = sys.modules.get(cls.__module__).__dict__`.

**How it was reproduced.**

```
$ .venv/bin/python benchmarks/evalbench/compare_verifier.py
  File "rules_new", line 377, in <module>
  File "/usr/lib64/python3.13/dataclasses.py", line 757, in _is_type
    ns = sys.modules.get(cls.__module__).__dict__
AttributeError: 'NoneType' object has no attribute '__dict__'
```

**The failing tests.** The same two tests as note 2: they run a copy of the rule file.

**The fix.** `RuleResult` is a `typing.NamedTuple`. It needs no lookup in `sys.modules`, it has
named fields like a dataclass, and it cannot be changed after it is built. The other way out
was to register every copy in `sys.modules`; that was not taken, because the point of a copy
is that it shares nothing with the real module.

**Verified.** `compare_verifier.py` runs again and its output matches (note 2).

**Exercise.** Why did the frozen copy of checker version 3
(`benchmarks/evalbench/frozen/verification_v3.py`) never hit this, although it is run the
same way? (Hint: search it for `@dataclass`. Where do the classes it returns come from?)

## 4. Two PDFs made by the same code are not the same file (2026-11-26)

**What went wrong, in plain words.** A test parsed a PDF twice and compared the two results.
It built the PDF with `text_pdf()` once for each parse. The results differed, although the
parser had done nothing wrong: the two PDFs were two different files. PyMuPDF writes a fresh
random identifier (`/ID`) into every file it saves, so the bytes differ, so the checksum
differs, so every id derived from the checksum differs.

**Where.** `tests/test_prooflayer_ingest.py`,
`test_title_falls_back_to_the_first_big_heading_and_ids_repeat`. The fault was in the test.

**How it was reproduced.**

```
>>> a, b = text_pdf(), text_pdf()
>>> len(a), len(b), a == b
(1885, 1885, False)
```

**The failing test.** The one named above: `{'sha256': '9254...'} != {'sha256': '565a...'}`.

**The fix.** Build the file once (`data = text_pdf()`) and parse those same bytes twice.

**Verified.** The test passes; it still proves what it is for (same bytes in, same ids out).

**Exercise.** `Document.document_id` is made from the checksum of the file's bytes. A user
uploads the same report twice, once saved from their PDF viewer with "save as". Will the
engine see one document or two? What would it take to see one?

## 5. One block from the PDF library held text of both columns (2026-11-26)

**What went wrong, in plain words.** On a two-column page the parser returned
"Right one. ... Left one. ..." as a single paragraph. The reading-order code was never
asked: PyMuPDF had already glued a line of the right column and a line of the left column
into ONE block. It builds blocks from the order in which text is stored in the file, and in
that file the two lines were stored one after the other at nearly the same height.

**Where.** `src/prooflayer/ingest/pdf.py`, `_text_blocks`: it used each PyMuPDF block as it
came. The reading-order rules in `layout.py` work on whole blocks, so they could not help.

**How it was reproduced.** `tests/prooflayer_pdfs.py::two_column_pdf` writes the pieces of a
two-column page into the file in a scrambled order. Printing what PyMuPDF returns:

```
BLOCK [72.0, 118.0, 517.9, 133.7]
   LINE [320.0, 118.0, 517.9, 131.7] ['Right one. Pellets were pressed at 200 MPa.']
   LINE [72.0, 120.0, 276.0, 133.7] ['Left one. The powder was milled for six hours.']
```

**The failing test.** `test_two_columns_come_out_in_reading_order` failed with
`'Right one. Pellets were pressed at 200 MPa. Left one. The powder was milled for six hours.' != 'Left one. ...'`.

**The fix, and the fix of the fix.** `layout.split_side_by_side` cuts a block before anything
else looks at it. The first version cut wherever two lines of a block stood more than 8
points apart sideways. The made-up test passed. Then three real papers were parsed and the
rule turned out far too eager: it cut "II." from "COMPUTATIONAL METHODOLOGIES" in a heading,
and formulas from their parts (49, 13 and 273 cuts on the three papers; headings stopped
being found). The rule now cuts only when some lines end left of the middle of the page, the
others start right of it, and none crosses the middle. Cuts on the same papers: 12, 0, 22.

**Verified.** `test_a_block_that_runs_across_two_columns_is_cut_in_two`,
`test_a_gap_that_is_not_at_the_middle_of_the_page_cuts_nothing`, and the two-column test,
which also checks `metadata["blocks_cut_side_by_side"] == 1`.

**The lesson.** A test on a file you made yourself shows that the code does what you meant.
It does not show that what you meant is right for real files. Both kinds of check were
needed here, and they disagreed.

**Exercise.** A page has three columns. Which lines does `split_side_by_side` put together,
and what does the reader get? (`docs/prooflayer/INGEST-LIMITS.md` says it is not handled;
work out what "not handled" looks like.)

## 6. A rule made looser for one page broke another (2026-11-26)

**What went wrong, in plain words.** A page of references came back from PyMuPDF as two
blocks, one per column. The two-column test asked for at least two blocks on each side, so
the page was not seen as two-column. The rule was loosened to "at least one block on each
side". A test written earlier in the same step then failed: a page with two lines on the left and one
short thing on the right at the same height was now "two columns", and the short thing was
read last.

**Where.** `src/prooflayer/ingest/layout.py`, `is_two_column`.

**How it was reproduced.** The test suite did it:
`test_one_column_reads_top_to_bottom_and_a_shared_line_left_to_right` gave
`['a', 'c', 'b'] == ['a', 'b', 'c']`.

**The fix.** A side is a column when it has two blocks, or one block of 200 characters or
more. The references page has 2,830 characters in one block; the short thing has one.

**Verified.** Both tests pass: the old one and
`test_two_columns_of_one_block_each_are_still_two_columns`.

**Exercise.** The number 200 was chosen, not measured. Describe a page on which it gives the
wrong answer in each direction.

## 7. A rule that drops crumbs also dropped one-word headings (2026-11-26)

**What went wrong, in plain words.** The chunker leaves out blocks of fewer than 4
characters, because a formula in a PDF breaks into hundreds of one-symbol blocks. A heading
such as "Aim" or "Use" has 3 characters. It was thrown away with the crumbs, so the
paragraphs under it were filed under the heading before, or under none.

**Where.** `src/prooflayer/chunk/structure.py`, function `skip_reason`, the line
`if block.kind is not BlockKind.table and len(block.text.strip()) < MIN_BLOCK_CHARS`.
"Not a table" let headings through to the length test.

**How it was reproduced.** Two tests with made documents failed on the first run:
`test_a_heading_of_the_same_or_a_higher_level_closes_the_ones_below` gave
`[['One A', 'Detail'], ['One B']]` where `[['One', 'One A', 'Detail'], ['One', 'One B'],
['Two']]` was worked out by hand ("One" and "Two" have 3 characters), and
`test_no_overlap_is_carried_across_a_heading` gave `[[]]` for headings "A" and "B".

**The failing test, kept.** `test_a_heading_of_one_short_word_is_still_a_heading`.

**The fix.** The length test now applies to ordinary text only:
`if block.kind is BlockKind.text and ...`. Headings and tables are never dropped for being
short.

**Verified.** The three tests pass. The three sample papers have no heading shorter than 4
characters (counted: 0 of their 35 heading blocks), so the fix changes nothing there and is
shown on made documents only.

**Exercise.** The same rule still drops a TEXT block that says "Yes" or "No." Find a kind
of document where that loses an answer, and say what the chunker could look at besides the
length to tell a real short line from a crumb of a formula.

## 8. A helper file next to the script could not be imported under `python -I` (2026-11-26)

**What went wrong, in plain words.** `pg_rank_variants.py` imports helpers from
`chunk_samples.py`, which sits in the same folder. It failed with
`ModuleNotFoundError: No module named 'chunk_samples'`.

**Where.** `benchmarks/prooflayer/pg_rank_variants.py`, the import near the top.

**Cause.** Python normally puts the folder of the script it runs at the front of its import
path. The flag `-I` ("isolated") switches that off. The scripts that read the sample PDFs
are run with `-I` on purpose: those PDFs are other people's files, and without `-I` a file
named like a standard module, planted next to them, could be imported instead of the real one.

**How it was reproduced.** `.venv/bin/python -I benchmarks/prooflayer/pg_rank_variants.py
data/samples/*/*.pdf` gave the error every time; the same command without `-I` did not.

**The fix.** The script adds its own folder to the import path in one visible line:
`sys.path.insert(0, str(Path(__file__).resolve().parent))`. That folder holds only this
repository's code.

**Verified.** The command above runs and prints the ranking table.

**Exercise.** Run `python -I -c "import sys; print(sys.path[0])"` and the same without
`-I`. What is the first entry in each case, and why is the second one a risk when the
current folder holds files you downloaded?

## 9. A test compared against the wrong string (2026-11-26)

**What went wrong, in plain words.** A new assertion in
`test_split_text_prefers_a_sentence_end_then_a_space_then_cuts_hard` cut a second example
text with `split_text`, then sliced the FIRST example with the offsets that came back. The
test failed although the code was right.

**Where.** `tests/test_prooflayer_chunk.py`, in that test: `[text[a:b] for a, b in
split_text('He said "no." ' + ...)]` used `text`, the variable of the example above it.

**How it was reproduced.** The test run printed the first example's words where the second
example's were expected.

**The fix.** The second example got its own variable, `early`, and is sliced with its own
offsets. In the same test the first hand-worked value was also wrong and was corrected, not
the code: a sentence end in the first half of the reach is deliberately not taken as a cut.

**Verified.** The test passes, and the rule it describes is written in the docstring of
`split_text`.

**Exercise.** A failing test has two possible causes: the code or the test. What did the
error message show here that pointed at the test and not at `split_text`?

## 10. A scripted model reply broke a limit the real model can never break (2026-11-26)

**What went wrong, in plain words.** A new test of the agent told the pretend planner to
return three search queries. The planner's output model allows two. The test did not fail on
its own assertion; it crashed inside the pretend model with a Pydantic `ValidationError`
("List should have at most 2 items after validation, not 3").

**Where.** `tests/test_prooflayer_agent.py`,
`test_each_plan_query_gets_its_own_passages_and_its_own_draft`: the script
`plans=[{"queries": [a, b, c]}]`. The limit is `PlanDraft.queries` in
`src/prooflayer/agent/planner.py` (`Field(max_length=MAX_PLAN_QUERIES)`, which is 2).

**Why the code was right and the test wrong.** With the real model the limit is sent along as
`maxItems` in the JSON schema, and the server cannot produce a third item. The scripted model
skips the server, so the same limit is enforced one step later, when the reply is turned into
a `PlanDraft`. The limit did its job; the test asked for something the system forbids.

**How it was reproduced.** `.venv/bin/pytest tests/test_prooflayer_agent.py -x`: the
traceback ends in `ScriptedModel.complete` at `answer_model.model_validate(reply)`, not in an
`assert` line of the test.

**The fix.** The script returns two queries (one of them the question itself, to show that a
repeat is dropped). No code changed.

**What would happen with a real server that ignored the schema.** The engine's client turns a
reply that does not fit the model into `LLMError(kind="output")`, the `plan` node catches
that, searches with the question alone and writes a warning.
`test_a_failed_plan_falls_back_to_the_question` holds this.

**Verified.** 24 tests in the file pass. Two rules were also broken on purpose to see tests
fail: the decide rule (`if made and not failed` cut to `if made`: 9 tests failed) and the
"never read a chunk twice" filter in `retrieve` (1 test failed).

**Exercise.** The traceback's last frame was in the test's helper class, not in
`src/prooflayer/`. Before reading any engine code, what does that alone tell you about where
the mistake probably is?

## 11. The API page promised one error body and the server sent another (2026-11-26)

**In plain words.** FastAPI writes the page that describes an API (`/openapi.json`, shown at
`/docs`) from the code. For every route that takes input it adds, by itself, "a 422 reply
looks like `HTTPValidationError`", which is FastAPI's own shape. This API replaces that reply
with its own error body (`install_error_handlers` in `src/prooflayer/api/errors.py`). The
replacement changed what the server SENDS but not what the page SAYS. A client written from
the page would have looked for `detail` and found `error`.

**Where.** `src/prooflayer/api/app.py`, `create_app`: nothing corrected the generated page.

**How it was reproduced.** `test_the_openapi_page_describes_every_route` in
`tests/test_prooflayer_api.py` reads the page and checks every documented error reply for the
name `ErrorBody`. It failed with `GET /v1/documents: the 422 response does not name the error
body`.

**The fix.** `create_app` wraps `app.openapi`: after FastAPI has built the page, every 422
entry is pointed at `ErrorBody` and the two unused FastAPI shapes are removed. The test also
checks that `HTTPValidationError` is gone. Verified: the 49 tests of the file pass, and the
live `/openapi.json` lists 422 with `ErrorBody` on all 11 routes that take input.

**Exercise.** The server's behaviour was right the whole time and a test of the behaviour
(`test_search_input_limits`) passed. What kind of test catches a wrong DESCRIPTION of
behaviour, and why can a test of the behaviour itself never catch it?

## 12. An import that worked but was not declared (2026-11-26)

**In plain words.** `src/prooflayer/api/` imported `starlette` directly. It worked, because
Starlette is installed whenever FastAPI is. But `pyproject.toml` did not list it, and the
project's rule is that the engine lists everything it imports: a package that is only there
because another package brought it can vanish when that other package changes.

**Where.** `src/prooflayer/api/app.py` and `errors.py` (the `from starlette...` lines).

**How it was reproduced.** The full test run: `tests/test_prooflayer_imports.py`,
`test_everything_the_engine_imports_is_declared_in_pyproject`, failed with
`imported by src/prooflayer but not in pyproject.toml: {'starlette': ['starlette']}`. The 49
new API tests alone were green; only the whole suite showed it.

**The fix.** `starlette` was added to the `[prooflayer]` extra with a comment
(`docs/DECISIONS.md` entry 21). Verified: the 5 tests of that file pass.

**Exercise.** Why is "run only the tests of the file I changed" not enough before a commit?
Name the test in this project that looks at ALL files of the engine at once.

## 13. A pidfile written before its folder existed (2026-11-26, a shell mistake, no code)

**In plain words.** The server was started with `mkdir -p DIR && nohup python ... & echo $! >
DIR/server.pid`. The `&` puts everything before it into the background, the `mkdir` included.
So the `echo` ran at once, before the folder was made, and failed with "No such file or
directory". The server itself started fine, with no pidfile.

**The fix.** The pid was read from the listening port (`ss -ltnp`), written to the pidfile,
and the server was later stopped with `kill` on that pid. The right order is two commands:
make the folder first, then start the server and write `$!`.

**Exercise.** In `A && B & C`, which of A, B and C has finished when C starts?


## 14. A document with no text cannot be an engine document (2026-11-26, caught by a test)

**In plain words.** PatentFlow's offline fixture has one document that is metadata only: a
title and dates, no passage of text. PatentFlow is happy with that (the report lists it under
"missing information"). The engine is not: an engine `Document` needs at least one page, and a
page is built from blocks of text. So "save every document of the run in the engine store"
cannot be done for that one.

**Where.** `src/patentflow/engine_bridge.py`, function `to_engine`: it raises `ValueError`
when no passage has any text. `src/patentflow/pipeline/orchestrator.py`, `stage_retrieve`:
the loop that saves documents skips a document with no text instead of calling `to_engine`.

**How it showed.** The first version of the test
`test_the_offline_run_gives_the_same_facts_and_verdicts_on_both_paths` in
`tests/test_engine_bridge.py` said "the store holds as many documents as the run". It failed:
`assert 7 == 8`. The code was right (it already skipped the empty document) and the test's
expectation was wrong.

**The fix.** The test now says what is true: the store holds every document that has text,
and it also checks that the fixture really has one without (so the test cannot pass by
accident if the fixture changes).

**Exercise.** Why is it better for `to_engine` to raise an error on a document with no text
than to quietly return a document with one empty page?

## 15. The API could not start on PostgreSQL (2026-11-26, found in step 18)

**In plain words.** The engine's API can keep its data in PostgreSQL when
`PROOFLAYER_API_DATABASE_URL` is set. The few lines that open that store asked for
`PostgresStore` from the package `prooflayer.store`. That package leaves `PostgresStore` out
of its front door on purpose (it needs Alembic and a database driver, which a SQLite-only
program should not have to load); it lives in `prooflayer.store.postgres`. So the import
could not work, and the API would have stopped with `ImportError` at start-up.

**Why nothing noticed.** Every test hands a ready-made store to `create_app`. The lines that
BUILD a store from the setting had never run, in a test or live. The session card of step 14
said so in its own words: "PostgreSQL chosen by setting was NOT run live".

**Where.** `src/prooflayer/api/service.py`, `EngineService._open_store`, line 139.

**How it was found.** The web service's worker copied that import, and its first test failed:
`ImportError: cannot import name 'PostgresStore' from 'prooflayer.store'`.

**The failing test.** `tests/test_prooflayer_api.py`,
`test_the_database_setting_alone_opens_the_postgresql_store`: it builds `EngineService` from
settings alone, with a database URL. Before the fix: the `ImportError` above, at
`service.py:139`. After: passes (it needs the PostgreSQL container and skips without it).

**The fix.** `from prooflayer.store.postgres import PostgresStore`.

**Exercise.** An import inside a function runs only when the function is called. What does
that mean for a typo in it, compared with an import at the top of the file?

## 16. A check that counts words could not see one wrong word (2026-11-26, rules version 5)

**In plain words.** The checker decides whether a quote backs a statement. One of its checks
counts: how many of the statement's content words are in the quote? If 8 in 10 are, the check
passes. That allowance is there on purpose, so that a statement may sum a quote up in its own
words. But it works both ways. A statement that copies a long sentence and changes ONE word
has 13 of its 14 words in the quote, and it passes too. The one changed word can be the
whole point: "computed with GGA" where the quote says "computed with DFT". The unit check
had the same hole for a different reason: it looks for eleven units it knows by name, so
"12 MPa" for "12 kPa" gave it nothing to compare. A count cannot see WHICH word is missing,
and a list cannot see what is not on it.

**Why nothing noticed.** The planted faults of the patent dataset are short labels
("Material: hard carbon anode material", a median of 2.5 content words). One wrong word in
three is a third of the statement, far below 8 in 10, so those faults were rejected and the
controls read 18 of 20. The check was fine on short statements and blind on long ones, and
every test statement was short.

**Where.** `src/prooflayer/verify/rules.py`, function `check_support`: the line
`passed=ratio >= 0.8` of the check `terms_supported` (line 620), and the table `UNITS` at the
top of the file (line 49) with the function `units` (line 178) that reads it.

**How it was reproduced.** First by measuring: build step 16 planted 28 name swaps and 13
unit swaps in sentences of scientific papers, and the checker passed all 41
(`docs/prooflayer/EVAL.md`, section 7). Then by hand, on a made-up sentence, in two lines:

```python
from prooflayer.verify.rules import check_support
text = "The band gap of the annealed film was computed with DFT and compared with the optical measurement."
print(check_support(text.replace("DFT", "GGA"), text, text).status)
```

With rules version 4 this printed `SupportStatus.supported`.

**The failing tests.** `tests/test_verification.py`, section "verifier version 5", all on
made-up sentences: `test_e_a_swapped_name_in_a_long_statement_is_unsupported`,
`test_f_a_swapped_unit_the_list_does_not_know_is_unsupported`,
`test_f_a_swapped_unit_written_as_a_word_is_unsupported`,
`test_f_percent_turned_into_ppm_is_unsupported`. Before the fix each one failed the same way:

```
>       assert v.status == SupportStatus.unsupported
E       AssertionError: assert <SupportStatu...: 'supported'> == <SupportStatu...'unsupported'>
```

**The fix.** Not a stricter count and not a longer list. A new function, `exchanged_words`
(`rules.py`, line 476), lines the statement up with the quote word by word with
`difflib.SequenceMatcher` and returns the places where exactly one word was replaced by
exactly one word. `check_support` rejects the statement when such a word is written like a
name (rule E, the new check `names_supported`) or stands right after the same number (rule
F, reported in `units_supported`). A word the statement ADDS is not a replacement, so a
statement that names its subject where the quote does not is judged as before.

How it was measured, and why the order of the steps matters more than the rule (split the
papers first, shape on one half, score the other half once): `docs/evalbench/CHECKER-V5.md`.
What it still misses is pinned by tests whose names start with `test_e_known_limit`.

**Exercise.** `test_e_known_limit_an_ordinary_word_exchanged_for_another_still_passes` shows
that "silicon" for "germanium" still passes. Suppose you changed `_is_name` to return `True`
for every word, so that any exchanged word is rejected. Before running anything, write down
one true statement that would now be rejected. Then find the test in
`tests/test_verification_moved.py` that would tell you how many of the 200 patent items
change their verdict, and say why you would want that number before keeping the change.

## 17. A looser rule let a lone element symbol come from the sentence (2026-11-27, rules version 6)

**In plain words.** Version 6 rule I lets the element of a formula come from the sentence
around the quote: "The particles of MnO are aggregated ..." for the quote "and are aggregated
...", where "MnO" is the subject of that sentence. The first version of the rule excused ANY
element symbol of the statement that the sentence also wrote. In the made-up alloy passage of
`tests/test_verification.py` the sentence lists both "Si" and "Fe", the quote is
"0.1% <=Si<=0.5%", and the statement says "Fe at 0.1% to 0.5%". The first version excused
"Fe" because "fe" is in the sentence, and the statement passed: the range of silicon was
given to iron. That is exactly the error the element check exists to stop.

**Where.** `src/prooflayer/verify/rules.py`, function `_symbols_named_in_sentence`, used in
`check_support` where `stray_symbols` is computed.

**How it showed.** The full suite: `test_context_never_supplies_the_wrong_element` failed
(the statement came back `supported`). The new tests in `tests/test_verifier_v6.py` all passed,
because none of them had a quote that names an element of its own.

**The fix.** Three limits: the quote names no element symbol itself (when it does, the value
may belong to that element); the excused word must be a formula longer than a bare symbol
("MnO", never "Fe"); and it must stand in the sentence BEFORE the quote, where a subject
stands. Both tests pass, and the tuning fact (the MnO particles) is still released.

**Exercise.** The rule now looks only at the text before the quote. Write a made-up sentence
where the formula comes AFTER the quote ("... are aggregated, which is typical of MnO") and
say whether the statement "MnO particles are aggregated" should pass.
