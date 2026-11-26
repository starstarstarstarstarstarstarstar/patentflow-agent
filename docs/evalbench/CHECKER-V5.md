# Checker version 5: a swapped name and a swapped unit

2026-11-26. The checker is the rule file `src/prooflayer/verify/rules.py` (no model). Version 4
is the old one, version 5 the new one. Datasets: `papers-mini-v0` 0.1.0 and `patent-chem-v1`
0.1.0.

Read this first. **Every figure on the papers is BY CONSTRUCTION.** A script planted each
fault. No person and no model judged an item, no label exists for the papers, and none of
these figures is accuracy. And: **both halves of the papers were made by the same planting
script.** The held-out figure shows that the rule holds on papers it was not shaped on. It
does not show that the rule catches the mistakes a real model makes. More in "Limits".

## Why it changed

`docs/prooflayer/EVAL.md` section 7 measured the checker on fifteen scientific papers. Two
kinds of planted fault passed every time: a name swapped for another name (0 of 28 rejected)
and a unit swapped for another unit (0 of 13).

The cause, in plain words:

- The word check (`terms_supported`) passes when 8 in 10 of the statement's content words
  are in the quote. A statement that copies a long sentence and changes one word still has
  9 in 10, or 19 in 20. The patent controls never showed this, because their statements are
  two or three words long and one wrong word is a large share.
- The unit check (`units_supported`) knows eleven units from battery chemistry. A unit that
  is not on the list is not a unit to it, so "12 MPa" for "12 kPa" has nothing to compare.

## The change

One new function, `exchanged_words`, and two rules that use it.

**The idea.** Line the statement up with the quote word by word, the way a diff tool lines up
two versions of a file (`difflib.SequenceMatcher` from Python's standard library). The result
is a list of steps: these words are equal, these were added, these were dropped, these were
replaced. Added and dropped words are what the older rules already weigh. Version 5 looks at
one kind of step only: **exactly one word replaced by exactly one word.**

**Rule E, a name for a name.** Both words are written like names: a capital letter after the
first letter (DFT, BaZrS3, GaN, mAh) or a digit in the word (T5, Na2Ti3O7). The check
`names_supported` fails and the verdict is `unsupported`.

**Rule F, the word after the same number.** The replaced word stands right after a number,
and that number is the same in both texts: "12 kPa" and "12 MPa", "30 minutes" and
"30 seconds", "95%" and "95 ppm". The word after a number says what the number counts. No
list of units is used: the place after a number is what makes the word a unit. The check
`units_supported` fails with a detail such as `after the number 12 the quote has 'kPa', the
statement has 'MPa'`, and the verdict is `unsupported`.

Why `unsupported` and not `partial`: it is the verdict a changed number already gets. The
quote says something about one thing, the statement says it about another.

**What is not taken for an exchange** (each has a test on made-up text):

- A name the statement ADDS, for example as its subject ("The NMC cathode kept ..." for a
  quote that starts at "kept"). Nothing is replaced. The rule for the sentence around the
  quote decides about it, as before. This is the reason for the line-up: "every name of the
  statement must be in the quote" would have rejected these.
- Two names side by side in another order ("LFP and NMC" for "NMC and LFP"). With more
  words between the two names it is different: see "What it cost".
- Two spellings of one word: capitals (PVdF, PVDF), a hyphen (GPT-4, GPT4), and one word
  that begins with the other when the shorter has at least two characters (CNT and CNTs,
  min and minutes).
- A degree sign printed apart from its letter ("900° C." and "900 °C").
- The small words after a number ("from 5 to 10" and "between 5 and 10").
- A changed number. That is the business of `numbers_supported`.

`VERIFIER_VERSION` is 5. Every result now carries one more check, `names_supported`, at the
end of the list. Nothing else in the checker changed: the eleven units, the 8 in 10 share and
the four rules of version 4 are as they were.

## How it was done

The order matters more than the rule, so here it is with the commits.

1. **The split, first** (commit `da87302`). The fifteen papers were cut in two by a rule that
   reads no item and no result: sort the document ids as text, even places are development,
   odd places are held out. 8 development papers (134 items), 7 held-out papers (116 items).
   The file is `datasets/papers-mini-v0/sampling/dev_papers_1.json`, written by
   `benchmarks/papers/split_papers.py`.
2. **The "before" counts** with a frozen copy of version 4, on both halves. Counts only.
3. **Failing tests first**, on made-up sentences (`tests/test_verification.py`, section
   "verifier version 5"): a swapped name, a swapped unit the list does not know, a swapped
   unit written as a word, percent turned into ppm. All four were run and seen to fail
   (`supported` where `unsupported` was asked for) before any rule was written.
4. **The rule**, then the development half, the patent controls, the expert figure and the
   200 patent items. Then the commit (`8f64326`).
5. **The held-out half, once**, after that commit. `benchmarks/papers/score_split.py` wrote
   the record `benchmarks/papers/results/held_out_v5.json` (it names the commit and the
   checksum of the rule file) and refuses to score that half a second time. The rule file has
   not been edited since.

No held-out item, statement, quote or check result was read or printed at any point, before
or after. The script has no option that prints one.

**Something the reader should know about step 4.** The rule was written from the description
of the gap in `EVAL.md` and from the planting script (`src/evalbench/planted.py`), which was
read before any item. It caught 7 of 7 and 16 of 16 on the development half on its first run
and was not adjusted afterwards. So the development half did not shape the rule. What shaped
it was knowing how the faults are made: the script replaces exactly one word, and the rule
looks for exactly one replaced word. Read the tables below with that in mind.

## The papers: before and after, each half

Version 4 on both halves:

```
.venv/bin/python benchmarks/papers/score_split.py --checker 4
```

```
papers-mini-v0, by construction (planted faults). No label, not accuracy.

Checker version 4 (frozen copy), development half (134 items)
  clean items passed       67 of 67
  planted faults rejected  43 of 67
    number           12 of 12   (unsupported 12)
    unit             0 of 7   (supported 7)
    entity           0 of 16   (supported 16)
    negation         16 of 16   (partial 1, unsupported 15)
    added_condition  15 of 16   (partial 7, supported 1, unsupported 8)

Checker version 4 (frozen copy), held-out half (116 items)
  clean items passed       58 of 58
  planted faults rejected  36 of 58
    number           12 of 12   (unsupported 12)
    unit             0 of 6   (supported 6)
    entity           0 of 12   (supported 12)
    negation         14 of 14   (partial 1, unsupported 13)
    added_condition  10 of 14   (partial 3, supported 4, unsupported 7)
```

Version 5 on the development half:

```
.venv/bin/python benchmarks/papers/score_split.py --checker live --half dev
```

```
papers-mini-v0, by construction (planted faults). No label, not accuracy.

Checker version 5 (the rules on disk), development half (134 items)
  clean items passed       67 of 67
  planted faults rejected  66 of 67
    number           12 of 12   (unsupported 12)
    unit             7 of 7   (unsupported 7)
    entity           16 of 16   (unsupported 16)
    negation         16 of 16   (partial 1, unsupported 15)
    added_condition  15 of 16   (partial 7, supported 1, unsupported 8)
```

Version 5 on the held-out half, **scored once** (2026-11-26, commit `8f64326`):

```
.venv/bin/python benchmarks/papers/score_split.py --checker live --half held --once
```

```
Checker version 5 (the rules on disk), held-out half, SCORED ONCE
  clean items passed       58 of 58
  planted faults rejected  54 of 58
    number           12 of 12   (unsupported 12)
    unit             6 of 6   (unsupported 6)
    entity           12 of 12   (unsupported 12)
    negation         14 of 14   (partial 1, unsupported 13)
    added_condition  10 of 14   (partial 3, supported 4, unsupported 7)

written: benchmarks/papers/results/held_out_v5.json
```

Side by side. "Rejected" means any verdict other than `supported`.

| | development, v4 | development, v5 | held out, v4 | held out, v5 (once) |
|---|---|---|---|---|
| clean items passed | 67 of 67 | 67 of 67 | 58 of 58 | 58 of 58 |
| planted faults rejected | 43 of 67 | 66 of 67 | 36 of 58 | 54 of 58 |
| &nbsp;&nbsp;number | 12 of 12 | 12 of 12 | 12 of 12 | 12 of 12 |
| &nbsp;&nbsp;unit | 0 of 7 | 7 of 7 | 0 of 6 | 6 of 6 |
| &nbsp;&nbsp;entity (a name) | 0 of 16 | 16 of 16 | 0 of 12 | 12 of 12 |
| &nbsp;&nbsp;negation | 16 of 16 | 16 of 16 | 14 of 14 | 14 of 14 |
| &nbsp;&nbsp;added_condition | 15 of 16 | 15 of 16 | 10 of 14 | 10 of 14 |

**How to read the held-out column.** 6 of 6 and 12 of 12 are small numbers: a rule that
missed one unit fault in six would still look good. And the two halves are not independent
in the way that matters most: the same script planted both. The column says the rule is not
tied to the eight development papers. It says nothing about a different kind of mistake.

After the single held-out scoring, the three adapters were run on all 250 items
(`evalbench run`, the commands of `EVAL.md` section 7). This adds no new information about
the rule: it is the two halves added up, and it checks that PatentFlow on its old path,
PatentFlow on the engine and ProofLayer reach the same rule code. All three: clean 125 of
125; planted faults rejected 120 of 125 (number 24 of 24, unit 13 of 13, entity 28 of 28,
negation 30 of 30, added condition 25 of 30); the same items passed and failed in all three.

## The patent items: nothing moved

Version 5 was not shaped on the patent dataset. There it had one job: leave every verdict as
it was. That was checked while the rule was written, so this section is a check and not
evidence of a gain.

```
.venv/bin/python benchmarks/evalbench/compare_verifier.py --old 4
```

Output on 2026-11-26:

```
Old checker: frozen copy rules_v4.py, verifier version 4
New checker: src/prooflayer/verify/rules.py on disk (sha256 b6e84da134cb), verifier version 5, context window 600
Dataset: patent-chem-v1; a pass is the verdict `supported`; intervals are Wilson 95%
Note: the rules new since version 4 (E, F) were shaped on the papers dataset, not here. On this dataset they
had to leave every verdict as it was, and that was looked at while they were written: this table is a check, not evidence.

1. Constructed items, by construction (no human label involved)
                                                 old                          new
  clean items passed                             20 of 20                     20 of 20
  planted faults rejected                        18 of 20                     18 of 20
  verdict changed: 0
  planted faults LOST by the new checker: 0
  planted faults passed by both: con-E036, con-E037

2a. Expert-labelled system outputs from the 7 documents version 4 was designed on
                                                 old                          new
  items with an expert label (n)                 15                           15
  labeller calls `supported`                     12                           12
    of those, the checker passes                 5 of 12 (0.193 to 0.680)     5 of 12 (0.193 to 0.680)
  checker passes, labeller does NOT say supported 1 of 3 (0.061 to 0.792)      1 of 3 (0.061 to 0.792)
    PASSED AGAINST THE LABEL sys-01f158ebbcdc (label partial): old supported -> new supported [also passed by the old checker]
  verdict changed: 0

2b. Expert-labelled system outputs from all other documents
                                                 old                          new
  items with an expert label (n)                 17                           17
  labeller calls `supported`                     13                           13
    of those, the checker passes                 13 of 13 (0.772 to 1.000)    13 of 13 (0.772 to 1.000)
  checker passes, labeller does NOT say supported 0 of 4 (0.000 to 0.490)      0 of 4 (0.000 to 0.490)
  verdict changed: 0

3. System outputs with no expert label (counts only: nobody has read these)
  items: 128; verdict changed: 0
  of the changed items, 0 are from development documents and 0 from other documents
  changed items by the rule the new verdict depends on (an item can count twice):
  old verdicts: partial 15, supported 80, unsupported 33
  new verdicts: partial 15, supported 80, unsupported 33

4. Rules C and D on all 200 items, whether or not the verdict moved
  C negation from the sentence: fired on 1
  D formula from the sentence: fired on 0

5. Rules E and F on all 200 items, whether or not the verdict moved
  E exchanged name: fired on 1 con-E028
  F word after a number: fired on 2 con-E025 con-E030
```

In words:

- **Constructed controls.** 20 of 20 clean items pass and 18 of 20 planted faults are
  rejected, before and after. The two misses are the same two (`con-E036`, `con-E037`).
- **Verdicts changed from version 4 to version 5: 0 of 200.** The 160 system outputs are
  99 `supported`, 18 `partial`, 43 `unsupported` under both.
- **The expert figure is unchanged.** `evalbench run` on `patent-chem-v1`, before and after:
  `expert n=72 accuracy=0.653` (47 of 72), `supported` precision 40 of 41, recall 40 of 50.
  The whole `citation_verification` block of the two result files is the same.
- **Where the new rules fire at all:** on three planted faults that were `unsupported`
  already (`con-E025` and `con-E030` by rule F, `con-E028` by rule E). On the 160 real system
  outputs they fire 0 times.

That last line cuts both ways. Version 5 costs nothing on real PatentFlow output, and it
also shows nothing there: none of the 160 statements copies its quote with one name or unit
exchanged. Whether a model makes that mistake often is not known from this data.

## What it cost

- **Clean paper items newly rejected: 0** (0 of 67 development, 0 of 58 held out).
- **Patent items whose verdict changed: 0 of 200.**
- **Number, negation and added-condition rejections on the papers: unchanged** in both halves.
- **A spelled-out unit for a one-letter unit is rejected.** Quote "stirred for 2 h",
  statement "stirred for 2 hours": `unsupported`. One letter is too little to go on ("m"
  begins "mm", "min" and "mol"). Version 4 already rejected the same pair the other way
  round. Pinned by `test_f_known_cost_one_letter_is_not_taken_for_a_spelled_out_unit`. Made-up
  text; not seen in any benchmark item.
- **Two abbreviations of one thing are two names.** "NCM cathode" for "NMC cathode":
  `unsupported`. A rule that compares letters cannot know they are one material. Pinned by
  `test_e_known_cost_two_abbreviations_of_one_material_are_taken_for_two_names`. Made-up text.
- **Any word after the same number counts,** not only a unit. "3 samples" for "3 batches" is
  rejected like "3 mm" for "3 cm". That is meant (the number now counts something else), and
  it will also reject a harmless synonym in that place.
- **Two names that trade places are rejected when words stand between them.** That is right
  when the order carries the meaning: "the LFP cell outperforms the NMC cell" for a quote that
  says the opposite is `unsupported`
  (`test_e_two_names_that_trade_roles_are_caught`). It is wrong when the order means nothing:
  "the LFP cathode and the NMC cathode were cycled" for "the NMC cathode and the LFP cathode
  were cycled" is rejected too. The line-up cannot tell a list from a comparison. Pinned by
  `test_e_known_cost_a_list_in_another_order_with_words_between_is_rejected`. Made-up text; found
  after the held-out scoring, while checking a sentence of this page, and the rule was not
  changed.
- **One more check in every result.** A result has seven checks where it had six (eight with
  `citation_exists` in front). Code that counted checks would notice; the tests that did were
  updated.

One pinned cost of version 4 got smaller. Rule D let a formula pass that was swapped for its
neighbour in the same sentence. When the wrong formula stands in the very place of the right
one, rule E now rejects it
(`test_d_a_formula_swapped_for_its_neighbour_in_the_same_place_is_caught_since_version_5`).
When it is put in front as a subject, it still passes
(`test_d_known_cost_a_formula_from_the_sentence_put_in_as_the_subject_still_passes`).

## What is still not fixed

- **Added condition: 25 of 30, as before** (15 of 16 development, 10 of 14 held out). A
  clause of four or five words with no number stays under the 2 in 10 allowance of a long
  sentence. Version 5 does not look at added words.
- **An ordinary word swapped for another passes.** "silicon" for "germanium", "increases" for
  "decreases". By rules alone such a swap cannot be told from a synonym ("film" for
  "layer"). Pinned by `test_e_known_limit_an_ordinary_word_exchanged_for_another_still_passes`.
- **A name written like an ordinary word passes.** "Infrared" for "Raman", one surname for
  another. Pinned by `test_e_known_limit_a_name_written_like_an_ordinary_word_still_passes`.
- **Two words exchanged in a row pass.** "GGA values" for "DFT results". Pinned by
  `test_e_known_limit_two_words_exchanged_in_a_row_still_pass`.
- **A swap in a statement that does not follow its quote passes or fails as before.** The
  rules need the same words on both sides of the exchanged one. A statement in the model's
  own words gives the line-up nothing to hold on to.
- **A one-letter unit against a longer unit that begins with it** is rejected (good for "m"
  and "mm"), but so is "h" and "hours" (the cost above). There is no table of which pairs
  are the same unit.
- The two patent controls `con-E036` and `con-E037` still pass. Not looked into, on purpose.

## Limits

- **One planting script made both halves.** The held-out figure shows the rule holds across
  PAPERS. It does not show it holds across the kinds of mistake a real model makes. The
  script replaces exactly one word; the rule looks for exactly one replaced word.
- **By construction only.** No label exists for the papers and none may be added. 13 of 13
  and 28 of 28 are not accuracy and not an expert figure.
- **Small numbers.** 6 unit faults and 12 name faults in the held-out half.
- **The rule was written knowing the generator** (see "How it was done"). The development
  half confirmed it; it did not shape it.
- **No real model output of this shape was measured.** On the 160 patent system outputs the
  new rules fire 0 times. No recorded PatentFlow or ProofLayer run was scored again with
  version 5.
- **The clean items are the easiest test there is**: each repeats its quote word for word.
  "0 clean items rejected" says nothing about a fair paraphrase, and the costs listed above
  are exactly paraphrases.
- **Fifteen papers**, chosen by a rule, not at random.

## Frozen files, and what still says version 4

- `benchmarks/evalbench/frozen/rules_v4.py` is the rule file as it was in commit `8607e43`,
  loaded and checksum-checked by `benchmarks/evalbench/checker_versions.py` (`frozen(4)`).
  `tests/test_verification_moved.py` checks that it still gives the dump of all 200 patent
  items recorded for version 4, and says item by item what version 5 changed in that dump.
- `compare_verifier.py --old 4` compares version 4 with the rules on disk.
  `compare_verifier.py --new 4` compares version 3 with version 4 and prints the table of
  `CHECKER-V4.md` again (line 2 names the frozen file).
- Results recorded with version 4 keep saying version 4 and were not scored again: the
  recorded runs under `var/evalbench/recorded/` (not in the repository) and their write-ups,
  the curl run printed in
  `docs/prooflayer/API.md` (`"verifier": "rules/4"`, six rule checks), and every figure in
  `docs/prooflayer/EVAL.md` sections 1 to 6. `evalbench validate` does not call a recorded
  run stale for the rules version; it looks at the dataset.
- The papers dataset: its items, corpus and version are unchanged. `dataset.json` pins one
  more file, the split.
- `tests/test_papers_split.py` holds the split to its rule, pins the development counts of
  both versions, reads the held-out figures from the record file only, and checks that
  `score_split.py` refuses to print a held-out item or to score that half a second time.

## Reproduce

```bash
.venv/bin/python benchmarks/papers/split_papers.py --check            # the split is what the rule gives
.venv/bin/python benchmarks/papers/score_split.py --checker 4          # version 4, both halves
.venv/bin/python benchmarks/papers/score_split.py --checker live --half dev
cat benchmarks/papers/results/held_out_v5.json                         # the held-out record
.venv/bin/python benchmarks/evalbench/compare_verifier.py --old 4      # the patent items
.venv/bin/evalbench run --dataset datasets/patent-chem-v1 --adapter patentflow --out var/evalbench/v5/patent.json
.venv/bin/pytest tests/test_verification.py tests/test_verification_moved.py tests/test_prooflayer_verify.py
```

`score_split.py --checker live --half held --once` will not score the held-out half again:
the record exists. To score a later version of the rules, that version needs its own record,
and a held-out half that has been looked at this way once is weaker evidence the second time.

## Figures that moved

| Where | Version 4 | Version 5 |
|---|---|---|
| Papers, all 250 items: planted faults rejected | 79 of 125 | 120 of 125 |
| same, unit | 0 of 13 | 13 of 13 |
| same, entity | 0 of 28 | 28 of 28 |
| same, held-out half only, unit | 0 of 6 | 6 of 6 (scored once) |
| same, held-out half only, entity | 0 of 12 | 12 of 12 (scored once) |

Figures that did not move: papers clean 125 of 125, number 24 of 24, negation 30 of 30,
added condition 25 of 30; patent controls 20 of 20 and 18 of 20; expert n = 72, 47 of 72,
40 of 41, 40 of 50; the 160 system outputs 99 / 18 / 43.
