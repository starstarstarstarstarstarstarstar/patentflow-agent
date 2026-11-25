"""Checks that a set of question items really points at the corpus it claims to.

A question item lists required facts, and each fact names a passage and a quote that prove it.
Nothing in the schema can know whether that passage exists or whether the quote is in it: that
needs the corpus. This module is the one place that looks, so the draft test, the freeze command
and any later tool all apply the same rules.

The checks return a list of plain-English problems instead of raising on the first one, because
a person fixing a hand-edited file wants to see every mistake in one go.
"""

from __future__ import annotations

from collections.abc import Iterable

from evalbench.schema import CorpusDocument, QuestionItem

# Word stems that turn "what does the document disclose?" into a legal conclusion. The benchmark
# asks about information only (SPEC.md, decision 8), so a question or a required fact that uses
# one of these is refused.
PATENTABILITY_STEMS = (
    "patentab",
    "novelty",
    "obvious",
    "anticipat",
    "inventive step",
    "infring",
    "allowab",
)


def passage_index(corpus: Iterable[CorpusDocument]) -> dict[str, tuple[str, str]]:
    """Map every passage id to (the document it belongs to, its text)."""
    index: dict[str, tuple[str, str]] = {}
    for doc in corpus:
        for passage in doc.passages:
            index[passage.passage_id] = (doc.doc_id, passage.text)
    return index


def legal_wording(text: str) -> list[str]:
    """The patentability stems found in `text`, in the order of PATENTABILITY_STEMS."""
    lowered = text.lower()
    return [stem for stem in PATENTABILITY_STEMS if stem in lowered]


def check_questions(
    questions: Iterable[QuestionItem],
    corpus: Iterable[CorpusDocument],
    *,
    corpus_id: str,
) -> list[str]:
    """Every problem found in `questions` when held against `corpus`. Empty list = all good.

    Rules:
    1. item ids are unique, and every question names this corpus;
    2. a question has at least one required fact (without one, fact recall cannot be scored);
    3. neither the question nor a fact statement uses patentability wording;
    4. every piece of evidence names a passage that exists, in the document it says it is in,
       and its quote is in that passage character for character;
    5. every key term (ignoring upper and lower case) and every key value (exactly) appears in
       at least one of the fact's own quotes, so the matcher never looks for something the
       evidence does not say.
    """
    index = passage_index(corpus)
    problems: list[str] = []
    seen: set[str] = set()

    for q in questions:
        if q.item_id in seen:
            problems.append(f"{q.item_id}: item_id is used more than once")
        seen.add(q.item_id)
        if q.corpus_id != corpus_id:
            problems.append(f"{q.item_id}: corpus_id is '{q.corpus_id}', expected '{corpus_id}'")
        if not q.required_facts:
            problems.append(f"{q.item_id}: has no required fact")
        for stem in legal_wording(q.question):
            problems.append(f"{q.item_id}: the question uses patentability wording ('{stem}')")

        for fact in q.required_facts:
            where = f"{q.item_id}/{fact.fact_id}"
            for stem in legal_wording(fact.statement):
                problems.append(f"{where}: the statement uses patentability wording ('{stem}')")

            for ev in fact.evidence:
                found = index.get(ev.passage_id)
                if found is None:
                    problems.append(f"{where}: passage {ev.passage_id} is not in the corpus")
                    continue
                doc_id, text = found
                if doc_id != ev.doc_id:
                    problems.append(
                        f"{where}: passage {ev.passage_id} belongs to {doc_id}, not {ev.doc_id}"
                    )
                # `in` on two strings is an exact, case-sensitive substring test: one changed
                # character, or one extra space, and the quote is "not in the passage".
                if ev.quote not in text:
                    problems.append(f"{where}: the quote is not in passage {ev.passage_id}")

            quotes = [ev.quote for ev in fact.evidence]
            for term in fact.key_terms:
                if not any(term.lower() in quote.lower() for quote in quotes):
                    problems.append(f"{where}: key term '{term}' is in none of its quotes")
            for value in fact.key_values:
                if not any(value in quote for quote in quotes):
                    problems.append(f"{where}: key value '{value}' is in none of its quotes")

    return problems
