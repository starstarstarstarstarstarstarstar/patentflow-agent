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

1. Size. On 2026-11-26 the registry holds 4 runs. A reproducible run takes 4 seconds and a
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
