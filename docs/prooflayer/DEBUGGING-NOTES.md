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
