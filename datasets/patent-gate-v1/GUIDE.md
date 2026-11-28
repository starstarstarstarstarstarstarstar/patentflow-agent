# Labelling guide: patent-gate-v1

Version: 1.1 (version 1.0 of `datasets/patent-chem-v1/GUIDE.md`, adopted by the owner on 2026-11-25, plus one
owner ruling of 2026-11-28 on spliced quotes, marked below. Nothing else differs.)

> **In force from 2026-11-25.** An AI wrote the first version of this guide. On 2026-11-25 the
> owner, who is the expert labeller, adopted the worked calls below and settled the five open
> questions; each is recorded where it applies as an **Owner ruling**. The worked calls are
> examples of how to apply the rules, not benchmark labels. This version stays fixed while labels
> are collected under it.

A label is an information judgment: does this quote support this statement; does this document
disclose what was asked. It is never a judgment about patentability, and it is the labeller's
own reading, not a determination by any office.

## 1. Support items

You see a **statement**, the **quote** offered as its evidence, and the **cited passage**. Judge
only what is on the screen. Do not look the document up and do not use what you know about the
technology to fill a gap; do use it to read the words correctly.

Ask two things, in this order.

1. **Is the quote in the cited passage?** Differences in spacing, line breaks and curly or
   straight quotation marks do not count. A changed word, number or unit does.
   - **Owner ruling (2026-11-28): spliced quotes.** A quote may be pieces of the passage joined together, with or
     without "…", when all four hold: every piece is copied word for word; the pieces come from this one passage;
     they are in the passage's order; and the part left out does not limit what the statement says (no "not",
     "except", "only", "without", "comparative" or "conventional" is left out, and no bound, unit or condition of a
     value the statement gives). Then the quote counts as in the passage, and question 2 is judged on the quote as
     joined. When the part left out does limit the statement, the label is `invalid_citation`, reason
     `quote_not_in_passage`. Leaving out another alternative ("preferably 50 °C or more, more preferably 80 °C or
     more" cut to "preferably 50 °C or more") does not limit it.
2. **Does the quote, read where it stands in the passage, back the whole statement?** The passage
   tells you what the quote is about (its subject, whose work it describes). The quote itself has
   to carry what the statement asserts: the value, the material, the condition.

| Label | Meaning |
|---|---|
| `supported` | The quote is in the passage and backs everything the statement says. |
| `partial` | The quote is in the passage and backs part of the statement; the rest goes further than the quote, or is less exact. |
| `unsupported` | The quote is in the passage but does not back the statement's main point, or says the opposite. |
| `invalid_citation` | The quote is not in the cited passage, or there is no passage at that address. |

Every label other than `supported` takes exactly one reason: the first that applies, top to bottom.

| Reason | Use it when |
|---|---|
| `quote_not_in_passage` | The quote is not there. Always goes with `invalid_citation`. |
| `negation` | The passage denies, excludes or limits what the statement affirms (or the reverse). |
| `background_art` | The quote describes earlier work, a conventional method or a comparative example, and the statement presents it as this application's own teaching. |
| `wrong_entity` | The value or property is real but belongs to a different thing than the statement says, or the thing is real but the statement gives it a role it does not have (a reagent called a component). |
| `wrong_number` | A number, range, unit or bound in the statement differs from the quote. |
| `over_generalised` | The statement claims more than the quote: wider scope ("may" becomes "is", one example becomes a rule) or an extra condition the quote does not carry. |
| `other` | None of the above. A note is required. |

### One hard case per reason

Passages and quotes are copied from `corpus.jsonl.gz`. The statements were written for this
guide; they are not benchmark items.

**A. Negation.**
- Passage: `US20210016231A1:claim1`
- Quote: "wherein the gas separation layer comprises a fluorinated ionomer having non-silver ionic groups and a perfluorinated polymer backbone"
- Statement: "The gas separation layer comprises a fluorinated ionomer with silver ionic groups."
- Call: `unsupported`, `negation`. The "non-" is easy to miss; the statement says the opposite.

**B. Background art.**
- Passage: `US20210017040A1:[0006]`
- Quote: "However, in such method, the pH value is 12 to 14 at a reference liquid temperature of 25° C., much higher than 10."
- Statement: "The precursor is precipitated at a pH of 12 to 14."
- Call: `unsupported`, `background_art`. The passage describes an earlier patent's method and
  criticises it. "In the earlier method, the pH is 12 to 14" would be `supported`.
- **Owner ruling (2026-11-25):** a statement that does not say whose teaching it reports is read as
  "this application teaches".

**C. A bare range (boundary of `wrong_number`).**
- Passage: `US20210001285A1:[0010]`
- Quote: "700 to 1,200° C."
- Statement 1: "Rapid calcination is conducted at 700 to 1,200 °C."
- Call: `supported`. The sentence around the quote says what the range belongs to, and the
  range itself is in the quote.
- Statement 2: "Rapid calcination is conducted at 1,200 °C."
- Call: `partial`, `wrong_number`. One end of a range is given as the value.
- **Owner ruling (2026-11-25):** the passage may supply the subject of a bare-range quote. The
  quote still has to carry the range itself.

**D. An added condition (`over_generalised`).**
- Passage: `US20210001285A1:[0010]`
- Quote: "700 to 1,200° C."
- Statement: "Rapid calcination is conducted at 700 to 1,200 °C for 10 seconds to 5 minutes."
- Call: `partial`, `over_generalised`. The duration is in the passage but not in the quote. A
  true statement can still be only partly supported by its quote.
- **Owner ruling (2026-11-25):** an extra condition stays under `over_generalised`. It gets no
  reason of its own.

**E. A wrong entity.**
- Passage: `US20210017040A1:[0054]`
- Quote: "the pH is at a range of 9.5-12.5 when precipitating hydroxides and at a range of 7-10 when precipitating carbonates"
- Statement: "Carbonates are precipitated at a pH of 9.5-12.5."
- Call: `unsupported`, `wrong_entity`. The range is real; it belongs to the hydroxides.

**F. A reagent called a material (`wrong_entity`).**
- Passage: `US20210001279A1:[0105]`
- Quote: "0.5% by weight of trimesoyl chloride (TMC)"
- Statement: "The polyamide active layer contains 0.5% by weight of trimesoyl chloride."
- Call: `unsupported`, `wrong_entity`. The substance and the number are right; what it is said to
  be is wrong: it is a reagent in the coating solution, not a component of the finished layer.
- **Owner ruling (2026-11-25):** a right substance in a wrong role is `wrong_entity`, not `other`.

**G. A quote that is not in the passage.**
- Passage: `US20210001279A1:[0105]`
- Quote (altered on purpose): "the result was dried for 10 minutes at 90° C."
- Statement: "The membrane is dried for 10 minutes at 90 °C."
- Call: `invalid_citation`, `quote_not_in_passage`. The passage says 5 minutes. Do not go on
  to judge the statement.

## 2. Relevance of a document to a question

You see a question and one document. Grade the document, not a passage.

| Grade | Meaning |
|---|---|
| 2 | The document itself discloses at least one specific answer to the question: a named material, a condition or a value. |
| 1 | On the topic of the question, but it gives none of what was asked. |
| 0 | Not on the topic. |

**The 1-versus-2 boundary.** Draft question `pcv1-q01` asks which monomers, concentrations and
drying conditions are disclosed for forming the polyamide layer of a reverse osmosis membrane.

- `US20210001279A1` names the amine and the acid chloride and gives a concentration and a drying
  step (see `US20210001279A1:[0105]`). Grade: 2.
- `US20210008501A1` is about a reverse osmosis membrane element and a water purifier. It is on
  topic, but its text never mentions interfacial polymerization, a polyamide or a monomer.
  Grade: 1.
- Test: could a required fact of this question be quoted from this document? If yes, 2. If the
  document only shares the subject, 1.
- **Owner ruling (2026-11-25):** a document whose only answer sits in its account of earlier work is
  grade 1, to match reason `background_art`.

## 3. When you are unsure

- Choose the label you would defend and write what made you hesitate in the note. Do not skip the
  item, and do not use `partial` as a safe middle: it is a finding.
- Do not revise earlier labels to match a later thought. A plain slip is corrected with a new
  record; the old one stays.
- A doubt that keeps coming back goes in a note for the next guide version. The guide is not
  edited while labels are being collected.
- One fifth of the items come back blind after at least seven days. That retest measures how far
  your own reading drifts, so a first-pass label has to be honest, not perfect.
