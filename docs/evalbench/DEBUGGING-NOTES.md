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
