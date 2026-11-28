"""Stage 5: synthesis of verified facts into themes, comparisons and cited summaries."""

from __future__ import annotations

import logging
import re
from collections import Counter

from patentflow.llm.base import LLMClient, LLMError
from patentflow.llm.prompts import SummaryOutput, summary_prompt
from patentflow.schemas import (
    CitedSentence,
    FactCategory,
    ResearchRun,
    Synthesis,
    Theme,
    WithheldSentence,
)
from prooflayer.verify.sentences import check_sentence

log = logging.getLogger(__name__)

# Domain-neutral headings by fact type. Every fact lands in exactly one of these.
CATEGORY_THEMES: dict[FactCategory, str] = {
    FactCategory.material: "Materials and compositions",
    FactCategory.composition: "Materials and compositions",
    FactCategory.process: "Processes and methods",
    FactCategory.condition: "Process conditions",
    FactCategory.performance: "Properties and performance",
    FactCategory.structure: "Structures and devices",
    FactCategory.other: "Other disclosures",
    FactCategory.rejection: "Rejections and their grounds",
    FactCategory.prior_art: "References the examiner relied on",
    FactCategory.argument: "Applicant's arguments",
    FactCategory.amendment: "Claim amendments",
    FactCategory.allowance: "Allowance",
    FactCategory.procedural: "Procedural steps",
}
# A plan concept becomes its own heading only if it separates facts: it must match at least
# MIN_CONCEPT_FACTS facts and at most MAX_CONCEPT_SHARE of them ("substrate" matches everything).
MIN_CONCEPT_FACTS = 2
MAX_CONCEPT_SHARE = 0.8
MAX_CONCEPT_THEMES = 5


def concept_keywords(plan) -> dict[str, list[str]]:
    """Heading -> keywords, taken from the run's own plan (concepts plus their synonyms)."""
    if plan is None:
        return {}
    names = list(dict.fromkeys([*plan.concepts, *plan.synonyms.keys()]))
    out: dict[str, list[str]] = {}
    for name in names:
        kws = [k.strip().lower() for k in [name, *plan.synonyms.get(name, [])] if k.strip()]
        if kws:
            out[name[:1].upper() + name[1:]] = kws
    return out


def _matches(text: str, keywords: list[str]) -> bool:
    return any(re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", text) for k in keywords)


def assign_themes(facts, docs, plan) -> dict[str, list[str]]:
    """Theme name -> fact ids. Plan-concept headings first, then one fact-type heading per fact."""
    texts = {
        f.fact_id: f"{docs[f.publication_number].title} {f.quote} {f.statement}".lower()
        for f in facts
    }
    theme_map: dict[str, list[str]] = {}
    concept_hits = []
    for name, kws in concept_keywords(plan).items():
        ids = [f.fact_id for f in facts if _matches(texts[f.fact_id], kws)]
        if len(ids) >= MIN_CONCEPT_FACTS and len(ids) <= MAX_CONCEPT_SHARE * len(facts):
            concept_hits.append((name, ids))
    for name, ids in sorted(concept_hits, key=lambda kv: -len(kv[1]))[:MAX_CONCEPT_THEMES]:
        theme_map[name] = ids
    for f in facts:
        theme_map.setdefault(CATEGORY_THEMES[f.category], []).append(f.fact_id)
    return theme_map


def validate_sentences(
    sentences: list[CitedSentence],
    allowed: dict[str, str],
    *,
    names: dict[str, str] | None = None,
    theme: str = "",
) -> tuple[list[CitedSentence], int, list[WithheldSentence]]:
    """Split summary sentences into kept, dropped and withheld.

    `allowed` maps each fact id the sentence may cite to its quote; `names` maps a fact id to its
    publication number. A sentence citing no allowed fact, or any fact outside `allowed`, is
    DROPPED (counted): it has no evidence to show. A sentence with valid citations is checked
    against the quotes it cites (`prooflayer.verify.sentences.check_sentence`); one that fails is
    WITHHELD and returned with the reasons, so the report can show it as withheld.
    """
    names = names or {}
    kept: list[CitedSentence] = []
    withheld: list[WithheldSentence] = []
    dropped = 0
    for s in sentences:
        ids = [i for i in s.fact_ids if i in allowed]
        if not ids or len(ids) != len(s.fact_ids):
            dropped += 1
            continue
        vouched = set(ids) | {names[i] for i in ids if i in names}
        r = check_sentence(
            s.text, [allowed[i] for i in ids], allowed_names=vouched, number_ok=_is_count
        )
        if r.passed:
            kept.append(CitedSentence(text=s.text, fact_ids=ids))
        else:
            withheld.append(
                WithheldSentence(theme=theme, text=s.text, fact_ids=ids, reasons=r.reasons)
            )
    return kept, dropped, withheld


def _is_count(n: str, text: str) -> bool:
    # Small integers that count documents ("3 publication(s)") are not technical claims.
    return n.isdigit() and int(n) <= 100 and f"{n} publication" in text


def synthesize(run: ResearchRun, llm: LLMClient, retries: int = 1) -> Synthesis:
    allowed_ids = set(run.report_fact_ids())
    facts = [f for f in run.facts if f.fact_id in allowed_ids]
    docs = {d.publication_number: d for d in run.documents}

    theme_map = assign_themes(facts, docs, run.plan)

    quotes = {f.fact_id: f.quote for f in facts}
    pub_of = {f.fact_id: f.publication_number for f in facts}
    themes: list[Theme] = []
    dropped_total = 0
    withheld_all: list[WithheldSentence] = []
    for name, ids in sorted(theme_map.items(), key=lambda kv: -len(kv[1])):
        fs = [f for f in facts if f.fact_id in ids]
        pubs = sorted({f.publication_number for f in fs})
        payload = [
            {
                "fact_id": f.fact_id,
                "publication_number": f.publication_number,
                "statement": f.statement,
                "quote": f.quote,
            }
            for f in fs[:40]
        ]
        system, user = summary_prompt(run.request.question, name, payload)
        sentences: list[CitedSentence] = []
        try:
            out = llm.complete_json(system, user, SummaryOutput, retries=retries)
            raw = [CitedSentence(text=s.text, fact_ids=s.fact_ids) for s in out.sentences]
            sentences, dropped, held = validate_sentences(
                raw, {i: quotes[i] for i in ids}, names=pub_of, theme=name
            )
            dropped_total += dropped
            withheld_all += held
        except LLMError as e:
            log.warning("summary for theme %r failed: %s", name, e)
        themes.append(Theme(theme=name, publication_numbers=pubs, fact_ids=ids, summary=sentences))

    n_docs = len(run.documents)
    with_text = sum(1 for d in run.documents if d.passages)
    n_sup = len(facts)
    statuses = Counter(v.status.value for v in run.verifications.values())
    n_verified = statuses.get("supported", 0)
    n_excluded = sum(1 for r in run.reviews.values() if r.decision.value == "excluded")
    prosecution = run.kind == "prosecution"
    noun = "statements about the examination" if prosecution else "technical statements"
    exec_summary = [
        CitedSentence(
            text=(
                f"{n_docs} documents were retrieved; {with_text} carried citable text. "
                f"{len(run.facts)} {noun} were extracted; {n_verified} were "
                f"verified against their source passages ({statuses.get('partial', 0)} partial, "
                f"{statuses.get('unsupported', 0)} unsupported, "
                f"{statuses.get('invalid_citation', 0)} with invalid citations)"
                + (f", and {n_excluded} were excluded by the reviewer" if n_excluded else "")
                + f". {n_sup} appear in this report."
            ),
            fact_ids=[],
        )
    ]
    for t in themes[:4]:
        exec_summary.append(
            CitedSentence(
                text=f"{t.theme}: supported by {len(t.fact_ids)} verified fact(s) across "
                f"{len(t.publication_numbers)} publication(s) "
                f"({', '.join(t.publication_numbers)}).",
                fact_ids=t.fact_ids[:12],
            )
        )

    rows = []
    for d in run.documents:
        dfacts = [f for f in facts if f.publication_number == d.publication_number]
        by_cat: dict[str, list[str]] = {}
        for f in dfacts:
            by_cat.setdefault(f.category.value, []).append(f.statement)
        rows.append(
            {
                "publication_number": d.publication_number,
                "title": d.title,
                "publication_date": d.publication_date.isoformat() if d.publication_date else None,
                "assignee": "; ".join(d.assignees) if d.assignees else None,
                "relevance": d.relevance,
                "themes": sorted(
                    {t.theme for t in themes if d.publication_number in t.publication_numbers}
                ),
                "verified_facts": len(dfacts),
                "materials": by_cat.get("material", [])[:5],
                "compositions": by_cat.get("composition", [])[:5],
                "conditions": (by_cat.get("condition", []) + by_cat.get("process", []))[:6],
                "performance": by_cat.get("performance", [])[:4],
                "structure": by_cat.get("structure", [])[:4],
            }
        )

    missing = []
    for d in run.documents:
        if not d.passages:
            missing.append(f"{d.publication_number}: no text available to cite (metadata only).")
        elif not any(
            r["verified_facts"] for r in rows if r["publication_number"] == d.publication_number
        ):
            missing.append(f"{d.publication_number}: no verified facts extracted.")
        if d.publication_date is None:
            missing.append(f"{d.publication_number}: publication date unknown.")
    targets = set(run.plan.extraction_targets if run.plan else [])
    present = {f.category.value for f in facts}
    for t in sorted(targets - present):
        missing.append(f"No verified '{t}' disclosures were found in the retrieved text.")

    from patentflow.pipeline.verification import find_conflicts

    conflicts = find_conflicts(facts)
    return Synthesis(
        executive_summary=exec_summary,
        themes=themes,
        comparison_rows=rows,
        missing_information=missing,
        conflicts=conflicts,
        uncited_sentences_dropped=dropped_total,
        withheld_sentences=withheld_all,
    )
