# Decisions

One entry per decision that someone could reasonably have made the other way. Each says what
problem it solves, what the simpler choice was, and why this one was taken. Newest last.
A decision is changed by writing a new entry that names the old one, not by editing history.

## 1. Experiment tracking: a JSONL index, no MLflow (2026-11-26)

**The problem.** After a few weeks there are many result files and nobody remembers which
one was made with which checker, which model and which commit. Two runs have to be found
again and held side by side.

**What was built.** `var/evalbench/runs/index.jsonl`: one line of JSON per run (id, tier,
dataset version and checksum, adapter, configuration, model facts, git commit, path and
sha256 of the result file). Every `evalbench run` appends a line and keeps its own copy of
the result under `var/evalbench/runs/<id>.json`. `evalbench runs` lists them, `evalbench
compare RUN_A RUN_B` compares two. Code: `src/evalbench/registry.py` (about 230 lines, no new
dependency), `src/evalbench/compare.py`. How to use it: `docs/evalbench/EXPERIMENTS.md`.

**The choice not taken: MLflow** (or Weights & Biases, or any tracking server). Reasons:

1. Size. On 2026-11-26 the registry holds 5 runs. A reproducible run takes 4 seconds and a
   recorded run about 2 hours, so this project makes tens of runs a year, not thousands. A
   text file of that size (under 4 KB today) is read whole each time and can be read by eye.
2. What a tracker stores is not what this project needs to keep safe. MLflow logs metrics as
   bare name and number. Here a number is only allowed to exist with what it was measured
   against (`expert`, `by construction`, `provisional AI`) and its limits. The result file
   already carries all of that, so the registry copies NO score: it only says where the
   result is. A test checks that the index contains no accuracy or recall.
3. The comparison this project needs is not the one a tracker draws. A tracker shows two
   numbers next to each other. `evalbench compare` has to say whether the difference is
   larger than the noise, with a rule that depends on the kind of figure (repeats of a
   model run, the same items judged twice, the same questions). That is our code either way.
4. Cost of the dependency. MLflow brings a server or a local database, a web UI and its own
   list of packages (not counted here). A clean clone must run `evalbench run` with no service
   (SPEC decision 9), and CI would have to install all of it to test one append.
5. Nothing is lost by waiting. The index is plain JSON lines with a schema name
   (`evalbench.registry/1`). If the project ever makes hundreds of runs, a ten-line script
   can load the same lines into MLflow or a database.

**What this choice costs.** No web page to browse runs (there is `evalbench runs` and the
comparison section of the HTML report). No charts over time. No locking: two runs that end
in the same millisecond could interleave their lines; with one person and one machine that
has not been made safe, only noted. The registry lives under `var/`, which git ignores, so
it is the record of one machine, not of the project.

**When to change it.** More than a few hundred runs, more than one machine writing runs, or
a need for charts over time. None holds today.

## 2. The registry keeps its own copy of every result (2026-11-26)

**The problem.** `evalbench run` writes to the same default path every time. The second run
overwrites the file that the first run's registry line points at.

**Simpler choice.** Register the path that was written and nothing more. It fails on the
second run: the list then names runs whose results no longer exist.

**Taken.** `register` copies the result to `<id>.json` beside the index and registers the
copy with its sha256. `find` refuses a run whose file has changed since, instead of quietly
comparing something else. Cost: each result is on the disk twice (a reproducible result is
about 90 KB; the recorded result of 2026-11-26 was 24 KB after one repeat).

## 3. ProofLayer ships as an extra of the same package, and the extra starts with one line (2026-11-26)

**The problem.** The engine needs packages the rest of the repo does not (a PDF library, a
database layer, an OCR engine, a workflow library). Someone who only wants EvalBench should
not have to install them, and a clean clone that installs the engine must get all of them.

**Simpler choices.** (a) Put everything in the core dependency list: one command, but every
user of the harness installs a PDF library and a database driver. (b) Make ProofLayer its
own package with its own `pyproject.toml`: the cleanest boundary, and a second build, a
second version number and a second install line for one person to keep in step.

**Taken.** One package, one optional group: `pip install -e ".[prooflayer]"`. The group holds
only what `src/prooflayer/` imports beyond the core list. Today that is one line, `numpy`.
A package is added by the step that first imports it, with its own entry here.
`tests/test_prooflayer_imports.py::test_everything_the_engine_imports_is_declared_in_pyproject`
reads every import in the engine and fails if one is not declared, so the list cannot fall
behind the code. CI installs `.[dev,prooflayer]`.

**Why numpy, and why now.** The `Embedder` and `VectorIndex` interfaces pass vectors around.
The simpler type was a list of lists of floats, with no dependency. But every part that will
sit behind those interfaces already speaks arrays: the ONNX runtime returns one, a vector
stored as bytes in SQLite is one array call away, and comparing a query with ten thousand
chunk vectors is one matrix product in numpy against a Python loop of millions of steps.
numpy was already installed here through pandas (a core dependency). It is declared anyway,
because the engine imports it by name and must not depend on what pandas happens to need.

**What this costs.** The boundary between engine and application is held by a test, not by
packaging. If ProofLayer is ever published on its own, it has to be split out then.

## 4. Every position is a page number and two character offsets (2026-11-26)

**The problem.** "Exact source citations" needs a definition of "where". PatentFlow cites a
passage id plus a quote: the quote is then searched for in the passage. That works for one
application whose passages never change. An engine that reads PDFs needs a place that a
viewer can highlight and a machine can check without searching.

**Simpler choice.** Keep passage ids: a chunk id and a quote. Nothing to compute, but a
citation then means "somewhere in these 1,500 characters", a chunk that is re-cut by a new
chunker orphans every citation, and a page viewer has nothing to draw.

**Taken.** One ruler: `Page.text`. A block, a chunk span and an evidence span are each a page
number and `[char_start, char_end)` into that text. Boxes ride along for display and are
never used to decide anything. `Chunk.locate` converts a position inside a chunk into a
position on the page, so a quote found in a chunk gets its place for free. Checking a
citation is `page.text[start:end] == quote`.

**What this costs.** (1) The page text is frozen at ingest. A better parser later means new
offsets, so chunks and stored answers of that document are rebuilt, not patched.
(2) Chunk text must be exactly the page text at its spans (joined by one newline): a chunker
may not tidy whitespace or re-join hyphenated words. Cleaning belongs in the parser, before
the page text is fixed. (3) A source with no pages (plain text, XML) is stored as one page,
which is a small fiction. (4) Offsets count Python characters (code points). A front end in
JavaScript counts differently for characters outside the basic plane (some symbols, emoji);
the step that draws highlights must convert.

## 5. Interfaces are Protocols, not base classes (2026-11-26)

**The problem.** Eleven parts (parser, OCR, chunker, embedder, two indexes, retriever,
reranker, generator, verifier, store) must be swappable: a real one in the service, a
ten-line stand-in in a test.

**Simpler choice.** Abstract base classes (`abc.ABC`), which is what PatentFlow's `LLMClient`
and EvalBench's `Adapter` already use. A class that forgets a method fails the moment it is
created, which is a real advantage.

**Taken.** `typing.Protocol`. A class fits by having the methods; it inherits nothing. Two
reasons. First, one object often plays several parts: the SQLite store will be the store,
the keyword index and the vector index at once, because their writes share a transaction.
Second, PatentFlow's existing classes can be made to fit an engine interface by adding a
method, without importing an engine base class into every file.

**What this costs.** Nothing checks a Protocol when a class is defined. `isinstance` against
a `@runtime_checkable` Protocol checks only that the method NAMES exist, not arguments or
return types. So the safety comes from tests that run each implementation
(`tests/test_prooflayer_interfaces.py` does it for the stand-ins), not from the type itself.
No static type checker (mypy, pyright) runs in this repo today; adding one would recover
most of what the base classes gave. Not done in this step.

## 6. An answer cannot be built in a state that overstates its support (2026-11-26)

**The problem.** The failure this whole project is about is a fluent answer whose sources do
not back it. A status field that any code can set to `supported` does not prevent that; it
only records what the code hoped.

**Simpler choice.** Plain fields and a convention: "the pipeline sets the status correctly".
One forgotten branch, and an unchecked claim is displayed like a checked one.

**Taken.** The rules live in the models and run on construction (`src/prooflayer/models.py`):

- A fifth status, `unverified`, is the default for a new claim. PatentFlow and the EvalBench
  labels have four statuses; the engine keeps those four spelt the same and adds this one, so
  "nobody checked" has its own name.
- A claim with a verdict must name the verifier that gave it. `supported` and `partial` need
  at least one quote that was located in the source.
- An answer either abstains (no text, no claims, a reason) or has at least one claim, and its
  status is the worst status among its claims. Asking for a better one raises an error.
- Models are read-only, and a changed copy is validated again (ProofLayer debugging note 1).

**What this costs.** Less freedom: an application that wants to show free text with no claim
behind it cannot use `Answer` for that, on purpose. And the rules are only as good as the
verifier behind them: `supported` means "the named checker passed it". How often that
checker agrees with the expert labels is a measured figure with stated limits; it is in
`docs/evalbench/LABEL-LOG.md` and is not repeated here without them. The model makes it
impossible to skip the check; it does not make the check right.

## 7. A claim with several quotes: the best single quote decides (2026-11-26)

**The problem.** PatentFlow's facts carry one quote. The engine's `Claim` may carry several,
and the rule-based checker has to say what that means before any generator produces one.

**Simpler choice.** There are two simple rules. (a) Check each quote alone and take the best
verdict. (b) Join all quotes and check the statement against the lot.

**Taken.** (a), in `src/prooflayer/verify/rule_verifier.py`. Every figure measured for this
checker is on one-quote items, and on those (a) is exactly the measured behaviour. (b) is a
new, looser rule: a statement would pass with its number in one quote and its unit in
another, taken from different sentences that may be about different things. Nobody has
measured how often that is right.

**What this costs.** A true statement that needs two separate quotes is `unsupported`. The
generator (build step 12) therefore has to be told to give one quote that carries the whole
statement, or to split the statement. If that turns out to reject too much, (b) is a checker
change like any other: a version bump and old against new on the benchmark.

## 8. One judge prompt, kept in the engine; the second opinion may only lower a verdict (2026-11-26)

**The problem.** The owner asked for the EvalBench judge to be available in the engine as an
optional second opinion. The engine may not import EvalBench, and EvalBench may import a
system only inside `evalbench/adapters/`.

**Simpler choice.** Copy the prompt into the engine. Two copies of one prompt drift apart,
and a figure measured for one gets quoted for the other.

**Taken.** The prompt, the answer shape and the address check live once, in
`src/prooflayer/verify/judge.py`. EvalBench imports them in
`src/evalbench/adapters/prooflayer_judge.py` and keeps what makes its judge a measurement:
the label records, the calibration, the pass rule. The bytes sent to the model are pinned by
sha256 in `tests/test_prooflayer_judge.py`, because the 200 published judge labels were made
with them.

In the engine the judge is narrow on purpose, since it failed its calibration (kappa 0.562,
0.70 needed):

- it is off unless an application builds a `JudgeVerifier`;
- it is asked only about claims the rules call `supported`, and can only drop them to
  `partial`. This is the rule PatentFlow's `apply_judge` already had;
- no usable answer in two tries also means `partial`. The application asked for two opinions
  and got one, and "held for a person" is the safe reading. The price: with the model server
  down, every passing claim is held, which is loud and visible;
- any exception from the model client counts as "no answer", and its text goes into the
  claim's `model_judge` check. The engine cannot know which error class a client raises.

**What this costs.** EvalBench now imports the engine for its judge, so the harness and one
system share a prompt. EvalBench's judge must not be used to grade a pipeline that runs the
second opinion with the same model. And the measured effect of switching the judge on leans
towards a loss (`docs/prooflayer/EVAL.md`, entry 2), which is why it is off by default.

## 9. PDF parsing with PyMuPDF, and what its licence means (2026-11-26)

**The problem.** The engine needs, for every piece of text in a PDF, the page and the box it
sits in, and it needs tables as rows and cells. Without the box there is nothing to draw
around a citation.

**Simpler choice.** `pypdf` reads text from a PDF in pure Python, but it gives no boxes for
blocks and has no table finder. `pdfplumber` gives both and is slower; it was the closest
alternative.

**Taken.** PyMuPDF (CONTRACT decision D3): `page.get_text("dict")` for blocks, lines, fonts
and boxes, `page.find_tables()` for tables, `page.get_pixmap()` to draw a page for OCR. It is
pinned to `pymupdf>=2.2,<3`, the only version the tests ran against, because what
`find_tables` returns differs between versions (in 2.2 a ruling line 1 point thick becomes a
column of empty cells, and cell boxes are clipped to the text).

**What this costs.**

- **Licence.** PyMuPDF is offered under the GNU AGPL 3.0 or a paid licence from Artifex.
  Under the AGPL, whoever lets other people use a program that includes it over a network
  must offer them the program's source. For this project (source meant to be public) that
  is acceptable. A closed service built on the engine would need the paid licence or
  another parser. All of PyMuPDF is behind one class (`PdfParser`), so a second parser can
  be written against the same `Parser` interface.
- **NOT VERIFIED:** pip installs `pymupdf-layout` and `pymupdf4llm` (both 2.2) as
  dependencies of PyMuPDF 2.2. Their package metadata states no licence. The engine does
  not import either. Their terms should be read before anything is published as a service.
- The engine now trusts PyMuPDF's idea of a "block", which is not always a paragraph
  (`docs/prooflayer/INGEST-LIMITS.md`).

## 10. OCR with RapidOCR on ONNX Runtime, imported only when needed (2026-11-26)

**The problem.** A scanned page is a picture. Its text has to be read from the picture or
the page is lost.

**Simpler choice.** No OCR: report the page as unreadable. That is in fact what happens when
no engine is given, and the document's metadata says so. `tesseract` is the usual free
engine, but it is a system program, not a pip package, and it is not installed here.

**Taken.** `rapidocr-onnxruntime` (CONTRACT decision D3, Apache 2.0). Its models come inside
the pip package, so nothing is downloaded at run time, and it runs on ONNX Runtime, which
the project already uses for embeddings. It sits behind the `OcrEngine` interface and is
imported inside `RapidOcrEngine._load()`, the first time a page needs it.

**What this costs.** It pulls in `opencv-python`, `shapely` and `pyclipper` (about 100 MB
installed). `opencv-python` needs a system graphics library that a bare server may lack; in
that case the import fails, `ocr_unavailable_reason()` says why, and the one test that needs
the real engine skips. pip picks version 1.2.3 on Python 3.13 and 1.4.4 on 3.11 and 3.12;
only 1.2.3 was run. Accuracy on real scans has not been measured.

## 11. The page text is built by the parser, and a line-end hyphen is removed only on evidence (2026-11-26)

**The problem.** A PDF stores printed lines, not paragraphs. To get searchable text the
lines of a block have to be joined, and a word broken at a line end ("effi-" / "cient") has
to be mended or a search for "efficient" misses it. But some line-end hyphens belong to the
word ("high-" / "entropy").

**Simpler choices.** Keep every hyphen (never wrong about the page, bad for search: in one
sample paper 86 of 121 line-end hyphens join into a word the paper spells elsewhere). Or remove every hyphen (what
MuPDF's own dehyphenate flag does; it invents "highentropy").

**Taken.** The hyphen is removed only when the joined word occurs somewhere else in the same
document. Otherwise it stays. So the page text never holds a word the document does not
itself spell. The counts go into `Document.metadata`.

**What this costs.** The page text is not a byte-for-byte copy of the file: it is the
parser's reading of it, and every offset points into that reading. This was already the rule
(entry 4); the hyphen step makes it more visible. A parser change that alters joining is a
new parser version (`pymupdf/2`), and stored chunks must be rebuilt. The effect on search
quality has not been measured; that belongs to the step that first runs retrieval over PDFs
(D10).

## 12. Storage: SQLAlchemy Core for both databases, Alembic for PostgreSQL only (2026-11-26)

**The problem.** Documents, chunks and answers have to be kept in SQLite (tests, local use)
and in PostgreSQL (the service), and must behave the same in both (CONTRACT decision D2).

**Simpler choices.** Python's own `sqlite3` module and hand-written SQL: no new package, but
then PostgreSQL needs a second, separate implementation, and "they behave the same" rests on
two code paths staying in step by hand. Or SQLite only: no service database at all.

**Taken.** Three packages, added to the `[prooflayer]` extra:

- `sqlalchemy` 2 (MIT). The tables are described once (`store/schema.py`) and the save, load,
  replace and delete code is written once (`store/base.py`). Only the "Core" part is used:
  tables and SQL statements. The ORM part (Python classes mapped to rows) is not, because
  the data model already exists as Pydantic models and a second set of classes for the same
  things would have to be kept in step with it.
- `alembic` (MIT), for PostgreSQL migrations. A service database outlives the code that made
  it, so changes of layout have to be recorded steps that can be replayed. Migration `0001`
  is written by hand and spells every column out; a test compares it with `schema.py`.
- `psycopg` 3 with its binary wheel (LGPL), the driver SQLAlchemy uses to talk to PostgreSQL.

What differs between the databases (keyword index, vector column) is about 100 lines in each
of `store/sqlite.py` and `store/postgres.py`.

**Not taken.** The `pgvector` Python package. It only teaches SQLAlchemy the column type. A
vector is sent as text (`[0.1,0.2,...]`) and cast in SQL instead; a test shows that nine
significant digits bring every float32 back unchanged. One package fewer.

**What this costs.** SQLite gets no migrations: a file of another layout version is refused
and has to be rebuilt by ingesting again. Fine for a local file, and said in the error.
The PostgreSQL half of the tests needs a running container; without it they skip with the
reason. `psycopg[binary]` ships its own copy of libpq, which a production image may prefer
to replace with the system library.

## 13. A document id is made from the collection and the file's bytes (2026-11-26)

**The problem.** The spec left open whether the same file in two collections is one document
or two. With the id made from the bytes alone it is one, and the database's primary key
means the second save REPLACES the first.

**Simpler choice.** Keep bytes only. Good for de-duplication inside one collection.

**Taken.** `ids.document_id_for(collection, digest)`: collection and sha256. In the web
service a collection will belong to one user. With bytes-only ids, a second user uploading
the same PDF would overwrite the first user's row, change its collection, and take the
document out of the first user's searches. That is a data-loss and privacy fault that should
not depend on anyone remembering to check. The three parsers now call the one function.
The same file put twice into the same collection still gives the same id: that is what
keeps ingest safe to repeat.

**What this costs.** The same PDF in ten collections is stored ten times. Document ids made
by step 09's parsers changed (nothing had stored one).

## 14. The store hands out two index objects; it is not itself the indexes (2026-11-26)

**The problem.** The spec of step 07 expected one class to fit `Store`, `KeywordIndex` and
`VectorIndex` at once. Both index interfaces have methods named `add` and `search` with
different arguments. A class cannot have two methods of one name.

**Simpler choice.** Change the interfaces (rename to `add_keywords`, `add_vectors`). That
ripples through the stand-ins and every later step for no gain.

**Taken.** `store.keyword_index` and `store.vector_index`: two small objects that share the
store's database connection. `save_document` writes the keyword entries in the same
transaction as the rows, so the reason for wanting one class (rows and index entries change
together) is kept. Vectors are added afterwards through `vector_index.add`, because working
them out needs an embedding model the store knows nothing about. The interfaces did not
change. `KeywordIndex.add` on a real store re-indexes chunks that are already stored and
refuses chunks that are not.

**What this costs.** A chunk can be in the store without a vector (between save and embed,
or after a failed embedding run). A caller that needs both must check; `store.counts()`
shows the two numbers side by side.

## 15. PostgreSQL keyword ranking: `ts_rank`, chosen by a count, and it is not BM25 (2026-11-26)

**The problem.** Decision D4 says keyword search is BM25. SQLite's FTS5 has BM25. PostgreSQL
has no BM25 without an extension that is not in the standard image.

**Simpler choice.** Take the usual recommendation, `ts_rank_cd`, and move on. That was done
first. On 202 phrases copied out of stored chunks it brought the right chunk back first 98
times (SQLite's BM25: 190).

**Taken.** `ts_rank` with normalization 1: 180 of 202 first, 197 of 202 in the first 5
(`benchmarks/prooflayer/pg_rank_variants.py`; table in `docs/prooflayer/STORE.md`). Both
back ends search for "any of the query words". An extension with real BM25 was not added:
it would mean a custom database image for a gain nobody has measured.

**What this costs.** The two back ends rank differently, so a retrieval result on one is not
a result for the other. The choice was made on a check by construction over three papers,
with the query cut from the answer; it is a sanity check, not evidence about real questions.
`ts_rank` knows nothing about how rare a word is. The retrieval step must run both back
ends through EvalBench before either is called good (D10).

## 16. One embedding model for PatentFlow and the engine; a small cross-encoder as optional reranker (2026-11-26)

**The problem.** Search by meaning needs a model that turns text into vectors, and the engine
needs a way to reorder a short list of found chunks by reading question and chunk together.
PatentFlow already ran BAAI/bge-small-en-v1.5 from an ONNX file in
`patentflow/artsearch/vectors.py`.

**Simpler choice.** Leave PatentFlow's copy where it is and write a second one in the engine.
Two copies of the same arithmetic drift apart, and then two parts of one product give
different vectors for the same text.

**Taken.** The code lives once, in `prooflayer/retrieve/embedder.py` (`OnnxEmbedder`).
PatentFlow's `QueryEncoder` is a subclass that adds nothing but its old default argument. A
test holds the old code, copied line for line, against the new on three texts: the largest
difference in any number is at most 0.000001. The engine's extra gains `onnxruntime` and
`tokenizers`, the two packages the `artsearch` extra already listed; both are imported only
when a model object is made, so the rest of the engine works without them.

The reranker is cross-encoder/ms-marco-MiniLM-L-6-v2 (about 90 MB, ONNX, runs on the
processor), fetched once by `benchmarks/prooflayer/fetch_reranker.py`. It is OFF by default
and nothing downloads it implicitly: `reranker_status()` prints `INSTALLED` or
`NOT INSTALLED` with the reason. Sentence-transformers and PyTorch were not added: the two
small packages run both models.

**What this costs.** The reranker was trained on web search questions (MS MARCO), not on
patents or papers. Whether it helps here is a measurement, and the measurement is in
`docs/prooflayer/EVAL.md`. The model files come from Hugging Face and are not in the
repository, so a clean clone has keyword search only until they are fetched; the tests of the
real models skip with that reason.

## 17. A later system's unjudged documents are appended to the pools, never merged in (2026-11-26)

**The problem.** EvalBench SPEC decision 4: a system that surfaces unjudged documents is not
scored against others until they are judged. The engine's retrievers return documents the
three original retrievers never proposed. The pools are pinned files that judgments hang on.

**Simpler choice.** Rebuild the pools from all seven retrievers. That reshuffles every pool
and rewrites entries that already carry a judgment.

**Taken.** `evalbench top-up-pools` appends the new documents to the end of each pool file,
leaves every existing byte alone, writes what it did under `top_ups` in `pools/index.json`,
and pins the files again. The dataset version is not changed: no question, no corpus document
and no existing pool entry changed.

**What this costs.** A document that was already pooled does not record that a later
retriever also proposed it (only the count per retriever is kept). The appended documents
were judged in later sittings, after the first 225; the judge is the same model with the
same prompt, but a person comparing the sittings should know they were separate.

## 18. The model client: the helpers moved to the engine, PatentFlow's client class stays for now (2026-11-26)

**The problem.** D5 wants one OpenAI-compatible client. PatentFlow already has one
(`patentflow.llm.openai_compat.OpenAICompatibleClient`), and the engine may not import
PatentFlow. The ProofLayer spec said the whole of `llm/base.py` and `llm/openai_compat.py`
would move in step 12.

**Simpler choice.** Write a second client in the engine and leave PatentFlow alone. That
leaves two copies of the JSON repair, of the "thinking" filter and of the schema fix, and a
bug fixed in one would stay in the other.

**The full move, and why not now.** PatentFlow's client is a class tree: `LLMClient` with
`complete_json` (which retries a bad reply with the error added to the prompt), the HTTP
client and `MockLLM` under it, and the whole pipeline calling `complete_json`. The engine's
client has another shape, the one `JudgeVerifier` already expects:
`complete(system, user, answer_model, max_tokens)` returns an object. Replacing PatentFlow's
class changes how every PatentFlow model call retries, which can change what a run produces.
That needs a recorded run before and after, and it belongs to step 15 (PatentFlow on the
engine, measured).

**Taken.** The parts with no behaviour of their own moved: `LLMError`, `LLMResponse`,
`strip_thinking`, `extract_json_object`, `grammar_safe_schema` are now in
`prooflayer/generate/client.py`, and PatentFlow imports them back under the old names.
`tests/test_llm.py` passes unchanged. The engine got its own `OpenAICompatibleClient`.
So today there is one copy of every helper and two client classes.

**Two choices inside the engine's client.**
- A reply that does not parse is NOT retried. The request goes out with temperature 0 and a
  fixed seed, so the same request gets the same reply (met in step 03). PatentFlow's loop
  changes the prompt before it retries; the engine's client raises a clear error instead and
  leaves the decision to the caller. Fewer hidden model calls, and a failure is visible.
- It strips the same four schema keywords PatentFlow strips (`maxLength`, `minLength`,
  `pattern`, `format`) instead of refusing them as EvalBench's client does. The engine's own
  output models carry none; stripping keeps a caller's model usable.

**What this costs.** Two client classes until step 15. `LLMError.kind` gained `"timeout"`;
PatentFlow's own class still reports a timeout as `"transport"`.

## 19. What the plain pipeline keeps, marks, drops and refuses (2026-11-26)

**The problem.** After checking, a claim is `supported`, `partial`, `unsupported` or
`invalid_citation`. Something has to decide which of them reach the reader, and what "I
cannot answer" means.

**Simpler choice.** Keep only `supported`. On the 72 expert labels the checker calls 10 of
50 expert-supported statements something less (`docs/prooflayer/VERIFY.md`), so that rule
throws away real answers.

**Taken.**
- `supported`: kept. `partial`: kept and MARKED in the text, and the answer's own support
  becomes `partial` (the `Answer` model already forces an answer to be as weak as its weakest
  claim). `keep_partial=False` drops them. `unsupported` and `invalid_citation`: dropped into
  `Answer.dropped` with the failed checks.
- The answer text is joined by code from the kept statements. The model does not write it.
- Abstain reasons, one meaning each: `no_evidence` = nothing retrieved, the model is not
  called; `out_of_scope` = the model read the passages and said they do not answer;
  `insufficient_support` = claims were made and none survived; `model_error` = the model
  failed.
- A model failure becomes an answer that abstains, not an exception. In EvalBench the adapter
  turns that back into a FAILED question, so a server that was down is never scored as "the
  system found nothing".

**What this costs.** Whether keeping `partial` claims helps or hurts a reader has not been
measured. The text is a list of sentences, not prose. `out_of_scope` rests on the model's
word alone: nothing checks a refusal.

## 20. The agent workflow is a LangGraph graph; the plain pipeline stays as the baseline (2026-11-26)

**The problem.** The plain pipeline (entry 19) searches once and asks the model once. It
cannot react to its own result: when the checker refuses a claim, the claim is dropped and
that is the end. Build step 13 adds a workflow that plans its searches and may search again,
at most 2 extra rounds. That is a small state machine with one loop in it, and a loop needs
a bound, a record of each step, and tests for each way out.

**What the plain pipeline already gives.** Everything that makes an answer trustworthy:
retrieval, the draft with quotes, the rule checker, keep or mark or drop, the four reasons to
abstain, the answer text joined by code. It is about forty lines, has no dependency beyond
the engine, takes one model call, and is the easiest thing in the project to read and to
debug. None of that is replaced. `prooflayer.agent` calls the same generator, the same
checker and the pipeline's own `split_claims` and `compose_text`.

**Simpler choice.** A `for` loop around the pipeline: about thirty more lines, no new
package. For THIS graph (8 nodes, one branch) that loop would do the same work. This is said
plainly: LangGraph is not needed to make the workflow run.

**Taken: LangGraph** (`langgraph` 1.2.24). Installing it here brought 18 packages in all,
among them `langchain-core` and `langsmith`. The six LangGraph and LangChain packages state
MIT in their own metadata; the licences of the other twelve were NOT checked. Reasons, in
order of weight:
1. The owner's brief names it ("agentic workflows using LangGraph or a justified
   alternative") and the queue fixed it as decision D6. A portfolio that claims the tool
   should use the tool on a real task, with a baseline beside it that shows what it bought.
2. The workflow is written as what it is: named nodes, edges, and ONE conditional edge after
   `decide`. LangGraph draws the diagram in `docs/prooflayer/AGENT.md` from the graph, and a
   test compares the drawn nodes with the documented ones.
3. A step limit that the framework enforces (`recursion_limit`): a broken decide rule ends in
   an error, not in an endless run against the model.
4. Room for what later steps may need without a rewrite: checkpoints (stop, resume, wait for
   a person), and streaming of node results to a front end. NOT used today.

**What was kept out of LangGraph on purpose.**
- No LangChain model wrapper, retriever or prompt class. The nodes call the engine's own
  interfaces, so the graph is the only thing the framework owns.
- The decide rule is a plain function (`decide_next`: five numbers in, a decision out) and is
  tested without a graph.
- The record of a run is the engine's own `AgentTrace` (Pydantic, JSON), written by one
  wrapper around every node. It does not depend on LangGraph's checkpoint format, and
  `prooflayer.agent.replay` runs a stored trace again without a model.
- Only `prooflayer.agent` imports LangGraph. The plain pipeline, the stores and the API work
  without it.

**What this costs.** Eighteen more packages behind the `[prooflayer]` extra for a loop that
thirty lines could write. The state is a `TypedDict`, which Python does not check at run time: a
mistyped key shows up as a missing value, not as an error (the Pydantic models inside the
state are still checked). LangGraph moves fast: only 1.2.24 was run, and the extra is pinned
below 2. Whether the workflow is BETTER than the baseline is a separate question, answered
with numbers in `docs/prooflayer/EVAL.md` section 5, including where it is not.

## 21. The engine's HTTP API: raw-body upload, ingest in a background task, one error body (2026-11-26)

**The problem.** Build step 14 puts the engine behind HTTP so that something other than Python
can use it, and so that the web service (step 17 on) has a tested set of calls to build on.
Four choices had to be made. No new package was installed for any of them.

**Upload: the bytes as the request body, not a form.** A browser form sends a file as
`multipart/form-data`, and FastAPI reads that only with the extra package `python-multipart`.
The simpler choice needs no package: the file IS the body (`curl --data-binary @paper.pdf`),
and the name, collection and title travel in the query string. A program calls this as easily
as a form. A plain HTML form cannot; the web service's upload page will send the body with
JavaScript, or step 18 adds the package there, where a browser is the client.

**The file type comes from the first bytes.** A name and a `Content-Type` header are whatever
the sender typed. `detect_media_type` looks at the bytes, in the same order as the engine's
`parser_for`: `%PDF-` is a PDF; known binary signatures, a zero byte or bytes that are not
UTF-8 are refused (415); what starts with `<` is XML; the rest is text. What it does not do:
it does not prove a PDF is well formed (the parser finds that out, and the ingest ends
`failed`), and it does not limit the number of pages.

**Ingest runs in a background task of the server process, and its record is in memory.** The
alternative that was not taken is a job table and a worker process. That is decision D7 and it
belongs to the web service, which has PostgreSQL; building it here would be infrastructure this
step does not use. The price is stated in `docs/prooflayer/API.md`: a restart forgets the
ingest records and loses an ingest that was running, and only one server process may run.
`wait=true` does the work before answering, for a caller that prefers one call.

**One error body, and an abstention is not an error.** Every status of 400 or above carries
`{"error": {"code", "message", "details", "request_id"}}`, including FastAPI's own validation
errors and unknown paths, so a client needs one error parser. An answer that abstains is
returned with 200, also when the cause is the model server (`abstain_reason: model_error`):
the engine's pipeline treats that as an answer, saves it, and the API does not turn it into
something else. The cost: a client that wants "model down" as an outage must read the field.

**Starlette is declared.** `prooflayer.api` imports three names straight from Starlette, the
library FastAPI is built on (always installed with it). `tests/test_prooflayer_imports.py`
failed until `starlette` was added to the `[prooflayer]` extra: what is imported is declared.
Only fastapi 0.163.2, starlette 1.10.0 and uvicorn 0.54.0 were run.

**What it costs.** There is no sign-in, so the API must stay on 127.0.0.1. Agent traces are
files in the data folder, not rows in the database, so two servers on one database would not
share them. `GET /v1/documents` reads every summary and cuts the page out in Python.

## 22. PatentFlow on the engine: a bridge module, two switches, the old path kept (2026-11-26)

**The problem.** Build step 15 makes PatentFlow the first application on the engine. PatentFlow
has its own classes (`PatentDocument`, `Passage`, `ExtractedFact`, `Verification`), and its
reports, review page and saved runs are built on them. The engine has others (`Document`,
`Chunk`, `Claim`, `Evidence`). No new package was installed.

**A bridge, not a rewrite.** The simpler-looking choice was to change PatentFlow's pipeline to
use the engine's classes directly. That touches every report and every saved run, and it
cannot be switched off. Instead one module, `src/patentflow/engine_bridge.py`, converts in
both directions, and the pipeline has three `if self.engine_on:` branches. The old code is
all still there, so the two paths can be run side by side and compared, which is what the
brief asks for.

**Two settings instead of one.** `PATENTFLOW_ENGINE_RETRIEVAL` (the name
`docs/prooflayer/SPEC.md` section 7 gave it) switches passage choice, storage and checking.
`PATENTFLOW_ENGINE_LLM` switches the model client. One setting for everything would have been
simpler, but the client changes the request that is sent (a seed, a strict flag) and can
change what the model answers; with one switch a worse result could not be traced to its
cause. Two switches cost one extra line of settings and allowed the arms in
`docs/prooflayer/EVAL.md` section 6.

**Passages are ranked in a throw-away index of their own document.** The engine store has one
keyword index for everything in it, and BM25 weighs a word by how rare it is in the whole
index. Ranking a document's passages there would make a run depend on what other runs had
saved before. So the bridge builds an in-memory store for the one document, ranks, and drops
it. The persistent store is for keeping documents and their character positions. The cost:
the document is converted twice (once to rank, once to save).

**Keyword retriever, not hybrid.** Hybrid search needs a vector for every passage of every
document a run reads, made during the run. Step 11 needed about 15 minutes of processor time to embed the whole corpus, for
a gain nobody has measured on passage choice. The keyword retriever is the like-for-like
replacement of what PatentFlow did, so it was built first. Hybrid is listed as not tried.

**The checker goes through the engine's `RuleVerifier`, with a way back.** On the engine path a
fact becomes a `Claim` and the verdict is copied into a `Verification`. The rule code is the
same as on the old path (entry 7), so the verdict must be the same: 200 of 200 benchmark items
agree. The engine's models refuse an empty quote when built; for such a fact the bridge calls
the old `check_fact`, so one odd fact cannot fail a run.

**What it costs.** Two code paths to keep working until the old one is retired. The place of
each quote (the reason for storing documents in the engine) is held in memory during a run and
is not yet written into the saved run or shown in the report.

**The defaults.** Both settings default to `on`, by a rule written down before the results:
a setting becomes the default only if the checker's verdicts are the same on all 200 benchmark
items and every recorded arm with the setting on matches at least as many required facts as
the old path with no failed question. Four arms on 4 questions matched 7 of 17 each
(`docs/prooflayer/EVAL.md` section 6). That is weak evidence: one question lost a fact,
another gained one, 41 fewer claims were reported and nobody judged them. The default goes
back to `off` if a larger run comes out lower.

## 23. Passwords: argon2id through `argon2-cffi` (2026-11-26)

**The problem.** The web service stores passwords (decision D8). A stolen `users` table must
not give the passwords away, so they are stored through a hash that is slow and needs memory
on purpose.

**The simpler choice.** Python has `hashlib.scrypt` built in, with no package to install. It
was not taken: D8 names argon2, and with scrypt the salt, the cost settings and the storage
format would be this project's own code, which is where such code goes wrong.

**Taken.** `argon2-cffi` (25.1.0 run here), in a new optional group `cloud`. Its
`PasswordHasher` makes the salt, writes the settings into the hash, compares in constant time
and says when an old hash should be remade (`check_needs_rehash`, used at sign-in). Defaults:
64 MiB, 3 passes, 4 lanes. The settings refuse anything below 19 MiB and 2 passes, the lowest
setting OWASP lists. The tests run at that floor to stay quick; it is still real argon2id.

**What it costs.** Four packages (`argon2-cffi`, its bindings, `cffi`, `pycparser`) and
64 MiB of memory for the length of each sign-in. How long one hash takes at the default
setting was not measured here.

## 24. Tokens: random strings looked up in the database, not JWTs; the refresh token in a cookie (2026-11-26)

**The problem.** D8 asks for a short-lived access token and a refresh token, with rotation
and sign-out.

**The usual choice.** A JWT: a signed token the server can check without the database. It was
not taken. This service reads the database on every request anyway, because signing out, an
admin switching an account off and a change of role must take effect at once and a signed
token stays valid until it runs out. Once that lookup exists, the signature adds a package,
a signing secret to keep and rotate, and a family of mistakes (algorithm confusion, a weak
secret), and takes nothing away.

**Taken.** Both tokens are 32 random bytes with a prefix (`pla_`, `plr_`). The table holds
their SHA-256 only. One query per request joins token, session and user and checks expiry,
session not ended, account active (`CloudDb.principal_for`). The service holds no secret
except the database URL. A refresh token works once; a second use ends the session, with
no grace period (one was tried and removed: `docs/cloud/DEBUGGING-NOTES.md` note 3). A
session ends 30 days after sign-in however often it is refreshed.

**The refresh token travels in a cookie** (`HttpOnly`, `Secure`, `SameSite=strict`,
`Path=/v1/auth`) and never in a response body, so a script injected into the front end cannot
read it. The access token is in the body and the front end keeps it in memory. A cookie is
sent by the browser on its own, so the two routes that act on it refuse a foreign `Origin`.

**What it costs.** One indexed read per request (not timed). Another service cannot check a
token without asking this database; there is no other service. A client that is not a browser
must keep a cookie.

## 25. Rate limits: counters in PostgreSQL, fixed windows (2026-11-26)

**The problem.** Sign-in must be slowed per account and per address, and `ask` per user and
per address.

**The simpler choice.** A dictionary in the server's memory. It is wrong as soon as there are
two server processes (each has its own count) and it forgets on restart. The usual answer is
Redis, which the contract rules out (D7) and which this load does not need.

**Taken.** One table, `rate_counters`, and one statement per counted request:
`INSERT ... ON CONFLICT DO UPDATE SET count = count + 1 RETURNING count`. The two limited
routes are the two expensive ones (an argon2 hash, a model call), so one small write beside
them is not what limits them. A window is a fixed slice of time (60 seconds by default).

**What it costs, and what it does not do.** Up to twice the allowance can pass across the
edge of two windows. The address is the connection's peer (see `docs/cloud/SPEC.md` section
5 for proxies). The write was not timed and nothing was load tested.

## 26. The job queue: one PostgreSQL table, claimed with `FOR UPDATE SKIP LOCKED`, writes fenced by a token (2026-11-26)

**The problem.** Ingest and asking take seconds to minutes and cannot run inside a web request.
Work has to be recorded, done by another process, retried when it fails, and found again when
that process dies. D7 already said: a table in PostgreSQL, no Redis, no Celery. This entry
records the choices inside that.

**The simpler choices, and why not.** (a) A background task inside the web process (what the
engine's own API does): the record is lost on restart and it cannot be a second process.
(b) "Select a queued row, then update it": two workers select the same row before either
updates it; the test `test_control_a_claim_without_a_lock_gives_one_job_to_both` does exactly
that and shows the job started twice. (c) Holding the row lock for the whole job: simple and
crash-safe (a dead connection frees the lock), but it keeps a transaction open for minutes,
and the job's progress cannot be seen from outside it.

**Taken.** One statement claims a job (`db.py`, `claim_statement`): the inner SELECT locks the
row with `FOR UPDATE SKIP LOCKED`, the outer UPDATE marks it `running`. The claim commits at
once. From then on the job is protected by a random `lock_token` made at the claim: every
write by the worker carries it. The try is counted at the claim. A sweeper takes back
`running` jobs with no sign of life.

**What it costs.** Because the lock is not held while the job runs, a dead worker is found by
a time limit and not at once, and a job that is merely slow can be taken for dead. The token
makes that safe (the slow worker's result is refused) but the work is done twice. Polling: an
idle worker asks once a second. `LISTEN/NOTIFY` would remove the wait and was left out: nothing
measured says a second matters here.

## 27. The circuit breaker is our own small class, not a library (2026-11-26)

**The problem.** With the model server down, every job would spend its timeout and its retries
to learn what the last job already knew.

**The simpler choice.** Nothing: rely on the client's timeout and retry. That is correct and
slow; with a 120 s timeout a queue of ten questions would take minutes to fail.

**The other choice.** A library (`pybreaker`, `tenacity`'s stop conditions). A new dependency
for about forty lines, and those lines are worth reading for somebody learning what a breaker
is: three states, one counter, one clock.

**Taken.** `prooflayer_cloud/model_client.py`: `CircuitBreaker` (closed, open, half open) and
`GuardedClient`, which wraps the engine's client and has the same shape. It lives in the web
service, not in the engine: the engine's client already has the timeout and the retry, and a
breaker is about many calls over time, which only a long-running process has.

**What it does not do.** Its memory is one process. It counts calls, not requests: the engine's
client retries inside one call, so 3 failed calls can be 9 requests.

## 28. Uploads: the raw body, a file on local disk named by its checksum (2026-11-26)

**The problem.** A file has to arrive, be checked, be kept where the worker finds it, and never
be reachable by a path the sender chose.

**The simpler choice.** The bytes in a database column. One place for everything, and no file
to lose; but 25 MiB rows make every backup and every `SELECT *` heavy, and the engine's parser
wants bytes it can read in one go either way.

**The other choice.** Object storage (S3 or a look-alike). Right for more than one machine;
a service this build does not have and may not sign up for (hard rule 5).

**Taken.** The raw request body (as in the engine's API: no multipart parser, so no new
dependency), read into memory with a cap, then written to
`<data_dir>/uploads/<owner id>/<sha256>` with mode 0600. The checksum is the name: the same
bytes twice are one file, and nothing the sender typed is part of a path. `storage.py` is the
one place that knows the layout, which is where object storage would be put in later.

**What it costs.** One machine only: the web process and the worker must see the same folder.
A file and its database row are written one after the other, not together: a crash in between
leaves a file with no row (invisible, and overwritten by the next upload of the same bytes).


## 29. The front end: React, TypeScript and Vite, with generated API types and little else (2026-11-26)

**The problem.** The service needs a page: sign in, upload, ask, and look at the evidence behind
each claim. The page must not drift from the service without anybody noticing.

**The simpler choice.** Pages made on the server by FastAPI with templates, as PatentFlow's own
UI is. No build step and no second language. But the brief asks for React and TypeScript (D1),
the evidence inspector has state that a server page would hold badly (which claim is open, where
the keyboard is), and a typed client is the point of the exercise.

**Taken.** `cloud/web/`: React 19 and Vite 7, TypeScript in strict mode, pnpm. What each new
package is for:

- `react`, `react-dom`: the page. The only two packages that end up in the bundle.
- `vite`, `@vitejs/plugin-react`, `typescript`: the dev server, the build and the type checker.
- `openapi-typescript`: makes `src/api/schema.d.ts` from the service's OpenAPI schema. The
  client's types are generated, not typed by hand; a pytest test fails when the copy of the
  schema is stale, and `tsc` fails when the client calls a route or reads a field that is gone.
- `vitest`, `jsdom`, `@testing-library/react`: unit tests that render a component without a browser.
- `playwright-core`: drives the Chromium already on this machine for the picture tour. It
  downloads no browser. Used by one script, never by the page.

**Left out on purpose.** A routing library (five screens; `src/router.tsx` is 50 lines), a state
library (the address bar and a few `useState`), a data fetching library (one `useLoad` hook), a
CSS framework (one plain CSS file), a component library, a linter beyond `tsc`. Each can be
added when a screen needs it. A generated client (functions, not only types) was left out too:
the client here has rules of its own (one refresh at a time, the token in memory) that a
generated one would have to be wrapped for anyway.

**What it costs.** A second toolchain (Node, pnpm) beside Python, and about 180 packages in
`node_modules` for development. Polling instead of a push channel: a request a second for each
unfinished job. No linter means style is not checked. The hand-made router knows nothing about
scroll position or nested routes.

## 30. The evaluation dashboard reads EvalBench's files with EvalBench's own reader (2026-11-26)

**The problem.** The service has to show an administrator what the evaluation runs say: the
expert score with its limits, the controls, the provisional figures, retrieval, time and cost,
and two runs side by side. It must never show a number that the result file does not hold.

**The simpler choice.** Read the JSON files in the service with code of its own. That keeps a
rule step 17 wrote down and tested: "the service imports neither `patentflow` nor `evalbench`".
But two things would then exist twice. First, the knowledge of where each figure sits in a
result file, which `evalbench.compare.metrics_of` already has for both tiers. Second, the
comparison: whether a difference between two runs is bigger than the noise is worked out by
`evalbench.compare.compare` (a bootstrap over questions, the exact McNemar test, the ranges of
the repeats). A second copy in the service is a second place where a number can come out
differently. A dashboard with no reading at all would show two numbers side by side and leave
the reader to decide that 9 is more than 5, which is the mistake `evalbench compare` exists to
prevent.

**Taken.** One file of the service, `src/prooflayer_cloud/dashboard.py`, imports
`evalbench.compare`, `evalbench.registry`, `evalbench.io`, `evalbench.report` (two constants)
and `evalbench.runner` (one error class). It holds no arithmetic: a test reads its source and
fails on any arithmetic operator, on `round`, `sum`, `min`, `max`, and on an import of `math` or
`statistics`. Another test checks that every number in a response is a number in the result file.

**What this changes.** The rule of step 17 now has one exception, and the test that held it
was edited to say so: `dashboard.py` may import `evalbench`, every other file of the service
imports neither, and no file imports `patentflow`. A new test loads the service in a fresh
process and checks that `patentflow` is not loaded. No new package: `evalbench` is in this
repository and in the same wheel.

**The price.** The service's container (step 22) carries the `evalbench` package, and loading
the service loads EvalBench's reader (0.12 s on this machine, measured once). A change to the
layout of a result file must be followed in `evalbench.compare`, as before, and nowhere else.

**What would change the decision.** If the service were ever shipped without the evaluation
code, the three routes would move to a small service of their own, or EvalBench would write a
"what to show" file beside each result and the service would read only that.

## 31. Tracing: the OpenTelemetry API in the engine, the SDK in the service, the usage table fed by an exporter (2026-11-26)

**The problem.** When an answer is slow, wrong or expensive, somebody has to see where the time
and the tokens went: the search, each model call with its retries, the checking. And the
operator has to see what each user's use cost per day, without the service claiming a cost it
does not know.

**The simpler choice.** Time each step with `time.perf_counter()` and write a log line, and add
up the tokens in the worker. That gives numbers, but no nesting (which model call belonged to
which job), no shared id between a request, its log lines and its job, and nothing a standard
trace viewer can read. The engine's model client already kept running totals (`calls`,
`prompt_tokens`); they say what a client used in its life, not what one call used.

**Taken.** Three packages. `opentelemetry-api` in the engine (`[prooflayer]` extra): the engine
describes its work as spans (`prooflayer/tracing.py`) and does nothing else; with no SDK set up,
a span is a few function calls and records nothing, so a script that imports the engine gets no
output it did not ask for. `opentelemetry-sdk` and `opentelemetry-exporter-otlp-proto-http` in
the service (`[cloud]` extra): `prooflayer_cloud/telemetry.py` decides where finished spans go.
The console always (one JSON line a span), an OpenTelemetry collector when an endpoint is set,
Langfuse when its two keys are set (it takes the same OTLP over HTTP, so it needs no package of
its own and no account unless the operator has one). The cost and latency table is fed the same
way: `UsageExporter` is one more exporter, which writes three kinds of span to PostgreSQL.

**Why an exporter for the table, and not a line in the worker.** The numbers on the admin
screen are then the numbers in the trace, from one measurement. A second count in the worker
would be a second place where they can differ.

**Three choices inside it.** (1) The table holds one row per span (`usage_spans`), and "per user
and per day" is one `GROUP BY` query, so the percentiles are worked out from the rows and a
later question ("per model", "per route") needs no new table. (2) A price comes only from the
tracked file `prices.json`. Local inference is shown as "$0 in API charges" with the measured
seconds beside it, never as the total cost. A model that is not in the file is "unknown", never
$0. No API model is listed: this project has called none, and a price nobody looked up is not
written down. (3) The prompt, the reply and the question are never put on a span: a trace is
read by operators and may leave the machine, and those texts can hold a user's document.

**The price.** 8 packages installed for the two in the `[cloud]` extra (the SDK, the exporter,
`protobuf`, `googleapis-common-protos` and four OpenTelemetry helpers); only 1.45.2 was run. Where
spans go can be set once per process, so the tests set it for the whole test run
(`tests/tracing_fixtures.py`) and `create_app` does not set it at all: `serve` and `worker` do.
One row is written per request, in batches by a background thread; the health check is left out.
Langfuse was NOT run: its address and sign-in are from its documentation, and a test only checks
that the exporter is built with them.

## 32. Deployment: Docker Compose on one host, Caddy as the one web server (2026-11-26)

**The problem.** The service, the worker, PostgreSQL and the built front end have to start together, in
the right order, the same way on a laptop, in CI and on a server, and a server needs HTTPS.

**The simpler choice** was a shell script that starts four processes, as the tours in `benchmarks/cloud/`
do. It needs Python, Node and PostgreSQL installed on every machine in matching versions, and it gives no
isolation between the parts.

**What was chosen.** Three images (`deploy/app.Dockerfile` with the targets `service` and `worker`,
`deploy/web.Dockerfile`) and one compose file. Compose is already on the machine with Docker; it is not a
new service. One new piece of software runs: **Caddy**, as the web server in the `web` image. It was
chosen over nginx for one reason: given a domain name it obtains and renews the TLS certificate by
itself, so the production host needs no certificate job. It also serves the files and passes `/v1/*` on,
which is all the development server did. Kubernetes and a hosted platform were not chosen
(`docs/cloud/DEPLOY.md` section 6): one host, one worker, nothing to schedule.

**What it costs.** Images of 1.3 GB and 1.8 GB (one package list for both, not split). A second proxy
would be needed if anything else had to share ports 80 and 443 on the host. TLS through Caddy was never
run: no deployment was made.

## 33. Browser tests: `@playwright/test`, beside the `playwright-core` already there (2026-11-26)

**The problem.** The end-to-end tests need assertions that wait, a list of named tests with a pass or
fail each, and an exit code CI can read.

**The simpler choice** was another plain script on `playwright-core`, like `cloud/web/scripts/tour.mjs`.
A tour takes pictures and stops at the first surprise; it has no test names and no report.

**What was chosen.** `@playwright/test` 1.65.1, a development dependency of `cloud/web` only, the same
version as the `playwright-core` that was installed, so it drives the same browsers. It is the test
runner made by the same project; nothing else was added. The tests start nothing themselves: they need
the containers up (`bash deploy/stack.sh up --e2e`).

**What it costs.** It wants its own browser build (1255 for this version); CI downloads it, and this
machine ran the tests with the Chromium it already had (`E2E_CHROME`).

## 34. The version 2 judge prompt lives in EvalBench, not in the engine (2026-11-26)

Entry 8 says there is one judge prompt and it is kept in the engine. Version 2 of the support
judge (`src/evalbench/judge_v2.py`) departs from that: its prompt and its five yes-or-no
questions live in EvalBench. The reason is that the engine's optional second opinion
(`prooflayer.verify.judge`) was measured with version 1, and its figures in
`docs/prooflayer/EVAL.md` section 2 are about version 1. Moving version 2 into the engine
would change what those figures describe without a new measurement. The simpler choice, one
prompt in one place, comes back when version 2 is tried as the engine's second opinion and
measured. That has not been done.


## 35. Checker version 8 is the official checker; its figure comes from the owner's existing labels (2026-11-28)

**The decision.** `src/prooflayer/verify/rules.py` version 8 (version 7 plus rule A: a statement that
adds words in front of the whole quote is `partial`) is the checker every run uses and every report
quotes. Version 7 stays frozen in `benchmarks/evalbench/frozen/rules_v7.py` for comparison only.

**Why.** On the owner's 150 gate 1 labels, with gate 1's formulas and test pool
(`benchmarks/gate_v2/v8_on_owner_labels.py`): wrong facts let through 6.0% (upper 12.9%, FAIL) for
version 7 and 0.0% (0 of 106, upper 4.3%, PASS PROVISIONAL) for version 8; true facts released 95.3%
for both. Gate 2 cannot run: the owner labels no more, and the AI labeller failed calibration
(kappa 0.27, `benchmarks/ai_labeler/calibration.json`).

**What it costs.** Rule A was written after seeing gate 1's 6 wrong facts, so 0 of 6 is a best case.
On the 72 patent-chem labels it never saw, it held back 1 wrong and 5 true facts. The bound (4.3%)
is above the 2% limit. No later measurement will ask the owner for labels.
