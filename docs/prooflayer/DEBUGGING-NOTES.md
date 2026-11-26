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
