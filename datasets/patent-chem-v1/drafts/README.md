# Draft questions: how to edit and freeze them

> **2026-11-26: these 12 questions are now frozen, without item-by-item expert review.** The owner
> ordered the freeze and did not read the questions one by one. In each question's `notes` the
> sentence "DRAFT by AI, awaiting the owner's edits." was replaced by "Written by an AI. Frozen
> 2026-11-26 on the owner's instruction without item-by-item expert review.", and
> `../questions.jsonl` is a byte-for-byte copy of `questions.jsonl` in this folder. The text below
> is the procedure as it was written for a reviewed freeze; it is kept for the next dataset
> version. Do not edit either file now: a correction is a new dataset version. The record is in
> `docs/evalbench/LABEL-LOG.md` ("Questions frozen without expert review").

**Everything in this folder is a DRAFT written by an AI and awaits the owner's edits.** Nothing
here is part of the dataset: `dataset.json` does not pin this folder, no retriever is run on these
questions, and nothing here is a label.

`questions.jsonl` holds 12 draft questions over the frozen corpus, two for each of the six CPC
subclasses (B01D, B01J, C01B, C01G, C02F, C25B). Each has 2 to 5 required facts, and each fact
names one passage of the corpus and a quote copied from it. The questions ask what is disclosed
(materials, conditions, values). None asks whether anything is patentable.

## Read them

The file has one question per line, which is hard to read. Print it instead:

    .venv/bin/python benchmarks/evalbench/question_drafts.py show
    .venv/bin/python benchmarks/evalbench/question_drafts.py show --only pcv1-q03

## Edit them

Open `questions.jsonl` in an editor with word wrap on. Each line is one JSON object.

- **Change a question or a statement:** edit the text between the quotation marks.
- **Drop a fact:** delete its `{...}` block from `required_facts` (mind the commas).
- **Drop a question:** delete its line. Fewer good questions beat twelve doubtful ones.
- **Change a quote:** copy the new one out of the passage, character for character. The degree
  sign in this corpus is followed by a space (`90° C.`), and a typed quote that says `90 °C`
  will be refused.
- `key_terms` and `key_values` are what the rule-based matcher will look for in a system's
  answer. Each must appear in the fact's own quote. Keep them few: the words and numbers without
  which the fact would be a different fact.
- The `notes` of each question name a trap passage (background art, a comparative example) found
  while drafting. They are hints for you, not labels.

After every edit:

    .venv/bin/python benchmarks/evalbench/question_drafts.py check

It lists each problem by question and fact: a quote that is not in its passage, a passage id that
does not exist, a key value that is not in the quote, patentability wording.

Things only you can judge, and the check cannot:

1. Is the statement a fair reading of the quote? An AI wrote both.
2. Is the fact one a good answer **must** contain, or just something that was easy to find?
3. Is the question one a searcher would really ask? Only the few documents each question cites
   were opened while drafting, and only in part, so a better answer may sit in a document that
   was never opened.

## Freeze them

When a question is yours, delete the words `DRAFT by AI, awaiting the owner's edits.` from its
`notes`. That deletion is your sign-off, one question at a time. Then:

    .venv/bin/python benchmarks/evalbench/question_drafts.py freeze            # dry run
    .venv/bin/python benchmarks/evalbench/question_drafts.py freeze --confirm

The console command `evalbench freeze-questions [--confirm]` does exactly the same (one piece of
code behind both). After freezing, `evalbench build-pools` builds the judging pools.

`freeze` refuses while any question still says DRAFT, while `check` reports a problem, or if
`../questions.jsonl` already exists. On success it copies this file to `../questions.jsonl` and
pins it in `dataset.json`. Commit both.

Freeze **before** any retriever is run on the corpus (SPEC.md, decision 4). After freezing, the
questions do not change: a judging pool remembers the question text it was built for, and a
changed question makes its pool worthless. A correction after freezing is a new dataset version.

## Build the pools (after freezing)

A full pool comes from three retrievers. Two of them need things that exist only on your machine:

    ~/.lmstudio/bin/lms load qwen/qwen3.5-9b --context-length 16384 --gpu max
    PATENTFLOW_LLM_BACKEND=openai_compatible PATENTFLOW_LLM_MAX_TOKENS=6000 .venv/bin/evalbench build-pools
    ~/.lmstudio/bin/lms unload qwen/qwen3.5-9b
    .venv/bin/evalbench validate

- `keyword_planned_terms` asks the local model once per question for search terms and records
  them in `../pools/plans/<question id>.json` (about 6 seconds a question). Later runs read the file.
- `vector_search` embeds every passage of the corpus the first time (measured once: 24 minutes
  on the processor while the machine was busy with other jobs) and keeps the vectors under
  `var/evalbench/dense/`. Later runs read them in a few seconds.
- If either cannot run, the pool is still built, the command prints `SKIPPED` with the reason,
  and `validate` reports a `partial pool (N of 3 retrievers)`. A pool that is built is never
  rebuilt, so read the output BEFORE committing: delete `../pools/` and build again if you
  wanted all three.
- If LM Studio cannot load the model (seen 2026-11-26: another job held the graphics card),
  any server that speaks the same protocol will do, for example llama.cpp on the processor
  with the same model file, thinking switched off:
  `llama-server -m <Qwen3.5-9B-Q4_K_M.gguf> -c 16384 -ngl 0 --port 8611 --alias qwen/qwen3.5-9b --reasoning off`,
  then add `PATENTFLOW_LLM_BASE_URL=http://127.0.0.1:8611/v1 PATENTFLOW_LLM_TIMEOUT_S=600` to
  the build command. Measured that day: 50 to 102 seconds a question.
- To see what each retriever would add without touching this folder:
  `.venv/bin/python benchmarks/evalbench/pool_overlap.py /tmp/some-empty-folder`.
