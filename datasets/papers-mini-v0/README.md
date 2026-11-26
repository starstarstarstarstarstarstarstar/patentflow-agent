# papers-mini-v0: a second kind of document for EvalBench

Fifteen open-access scientific papers from arXiv, read by the ProofLayer parser, with support
items whose right answer is known **by construction**. It exists to show that the engine and the
benchmark are not tied to patents. It is small and it is version 0 on purpose.

**No person labelled anything here, and no model did.** There is no expert figure for this
dataset and there never was one. Results on it are in `docs/prooflayer/EVAL.md`, section 7.

## What is in the folder

| File | What it is |
|---|---|
| `corpus.jsonl.gz` | 15 documents, 945 passages. One passage is one chunk of the parsed PDF. |
| `support_items.jsonl` | 250 items: a statement, a quote, and the passage the quote was cut from. |
| `construction.jsonl` | For each item: clean or fault, the kind of fault, what was changed, its pair. |
| `construction_facts.json` | The same split as lists of ids, in the form `evalbench run --label-facts` reads. |
| `sources.json` | Per paper: arXiv id, version, licence, URLs, title, authors, checksum of the PDF. |
| `SOURCES.md` | The same for a person, with the attribution CC BY asks for and what was changed. |
| `build_info.json` | Parser and chunker versions, and per paper what the parser reported. |
| `sampling/dev_papers_1.json` | Which 8 papers are development data and which 7 are held out, and the rule that decided (added 2026-11-26; items and version unchanged). |
| `dataset.json` | The manifest: a checksum for every file above. |

The PDFs are not here. `benchmarks/papers/fetch_papers.py fetch` downloads them.

## How an item is made

A script (`benchmarks/papers/build_dataset.py`) finds sentences in the body of each paper and
keeps two per paper for each kind of fault. Which two is decided by a checksum of the sentence.
Each kept sentence gives a pair of items with the same quote:

- **clean**: the statement is the sentence itself, word for word. The quote backs it.
- **fault**: the statement is the sentence with ONE planted change. The quote does not back it.

| Kind of fault | What the script changes | Items |
|---|---|---|
| `number` | one number becomes another with the same count of digits (30 becomes 31) | 24 |
| `unit` | the unit after a number becomes another unit (nm becomes μm, % becomes ppm) | 13 |
| `entity` | one name with two capitals becomes another name from the same paper (DFT becomes GGA) | 28 |
| `negation` | "is" becomes "is not", or "are not" becomes "are" | 30 |
| `added_condition` | a clause is added at the end that the quote never states (15 with a number in it, 15 without) | 30 |

125 clean items and 125 fault items. A paper with no unit in its body gives no `unit` item, which
is why the kinds are not equal in size.

The item ids (`pm0-0001`) say nothing about clean or fault. The split is in `construction.jsonl`.

## Run it

```bash
.venv/bin/evalbench validate --dataset datasets/papers-mini-v0
.venv/bin/evalbench run --dataset datasets/papers-mini-v0 \
    --label-facts datasets/papers-mini-v0/construction_facts.json \
    --adapter evalbench.adapters.prooflayer:ProofLayerAdapter --out var/evalbench/papers-prooflayer.json
.venv/bin/python benchmarks/papers/papers_table.py var/evalbench/papers-*.json
```

The two halves. A rule for the checker may be shaped on the development papers only. The
held-out papers are scored once, when the rule is finished and committed. The script prints
counts and has no option that prints a held-out item. What was done with the split so far:
`docs/evalbench/CHECKER-V5.md`.

```bash
.venv/bin/python benchmarks/papers/split_papers.py --check
.venv/bin/python benchmarks/papers/score_split.py --checker 4
.venv/bin/python benchmarks/papers/score_split.py --checker live --half dev
```

Both halves were made by the same planting script. A figure on the held-out half shows that
a rule holds across papers, not across the kinds of mistake a real model makes.

Build it again from the PDFs, and check that the same files come out:

```bash
.venv/bin/python -I benchmarks/papers/fetch_papers.py fetch
.venv/bin/python benchmarks/papers/build_dataset.py --check
```

## What this dataset does not measure (read before quoting a number)

1. **The clean items are as easy as an item can be.** The statement repeats the quote. Passing
   them shows that the checker does not trip over the text of a paper (odd characters, reference
   numbers, formula debris). It does not show that the checker accepts a fair paraphrase.
2. **The faults are of five scripted kinds.** A real wrong claim can be wrong in ways no script
   here makes: a quote from the background section, a claim that is too general, the right number
   attached to the wrong thing. The 72 expert labels on the patent dataset hold such cases; this
   dataset does not.
3. **A planted fault is a fault in what the STATEMENT says against its quote, nothing more.**
   Many fault statements read oddly ("only for pressures above 3 GPa" on a mathematics paper).
   That is fine for the test and useless as a sample of what a model writes.
4. **The quote is whatever the parser produced.** If the parser read two columns in the wrong
   order, the quote is wrong in the same way and the item still "works". So this dataset says
   nothing about the quality of the parse. What the parser got wrong is in
   `docs/prooflayer/INGEST-LIMITS.md`, section 6.
5. **Some quotes are not body sentences.** Reading the 125 pairs once (an AI read them, no person
   did) found entries of a reference list and a sentence of front matter among them, in papers
   where the parser found no "References" heading. They are still valid pairs. They are not what
   a careful person would have picked.
6. **Fifteen papers, chosen by a rule and not at random**, from one week of arXiv, in four
   subject areas. Nothing here says how any system does on "scientific papers" in general.
7. **Third-party material.** A paper under CC BY can still hold a figure or a long quotation that
   belongs to somebody else. Only text is taken, and no check was made for quoted third-party text.
8. **No questions, no retrieval pools.** This version has support items only, so EvalBench's
   retrieval and answer scores do not run on it.

## Licence of this folder

The text of each paper stays under that paper's own licence (`SOURCES.md`). The item files and
the scripts are this project's.
