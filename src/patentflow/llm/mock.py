"""Deterministic offline model for tests, CI and the no-GPU demo.

It answers the same prompts as a real model (it reads the TASK tag and the JSON payload), so
the full pipeline, prompt construction and output validation run unchanged. Its extraction is
rule-based (regexes for temperatures, times, capacities, concentrations, sizes, atmospheres
and a small materials lexicon), which makes runs reproducible but far less capable than an
LLM. It never sees anything except the payload, so it cannot invent documents.
"""

from __future__ import annotations

import json
import re

from patentflow.llm.base import LLMClient, LLMResponse
from patentflow.llm.prompts import payload_of, task_of

STOP = {
    "a",
    "an",
    "the",
    "of",
    "in",
    "on",
    "for",
    "to",
    "and",
    "or",
    "with",
    "by",
    "from",
    "as",
    "at",
    "into",
    "about",
    "relating",
    "related",
    "recent",
    "research",
    "identify",
    "summarize",
    "notable",
    "disclosed",
    "recurring",
    "technical",
    "approaches",
    "patent",
    "patents",
    "publications",
    "publication",
    "materials",
    "material",
    "using",
    "use",
    "based",
    "new",
    "novel",
    "method",
    "methods",
    "their",
    "its",
    "is",
    "are",
    "be",
    "this",
    "that",
    "these",
    "those",
    "what",
    "which",
    "how",
}

DOMAIN_EXPANSIONS: dict[str, list[str]] = {
    "sodium-ion": ["sodium-ion", "sodium ion", "Na-ion"],
    "anode": ["anode", "negative electrode", "negative-electrode"],
    "cathode": ["cathode", "positive electrode"],
    "hard carbon": ["hard carbon"],
    "solid-state": ["solid-state", "solid electrolyte"],
    "carbon capture": ["carbon capture", "CO2 capture", "sorbent", "adsorbent"],
    "hydrogen": ["hydrogen evolution", "water electrolysis", "electrocatalyst"],
}
SODIUM_ANODE_EXTRAS = ["hard carbon", "sodium titanate", "anode material", "carbon composite"]

NUM = r"[−-]?\d[\d,]*(?:\.\d+)?"
RANGE = rf"{NUM}(?:\s*(?:-|–|to)\s*{NUM})?"
PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "condition",
        "Temperature",
        re.compile(rf"{NUM}\s*°\s*C\.?(?:\s*(?:to|-|–)\s*{NUM}\s*°\s*C\.?)?"),
    ),
    ("condition", "Duration", re.compile(rf"\b{NUM}\s*h\b(?:\s*to\s*{NUM}\s*h\b)?")),
    (
        "condition",
        "Atmosphere",
        re.compile(
            r"\b(?:nitrogen|argon|inert gas)\s+atmosphere\b|\bunder\s+(?:nitrogen|argon)\b",
            re.IGNORECASE,
        ),
    ),
    ("performance", "Capacity", re.compile(rf"(?:more than\s+)?{RANGE}\s*mAh/g")),
    (
        "composition",
        "Concentration",
        re.compile(rf"{RANGE}\s*wt\s*%(?:\s*to\s*{NUM}\s*wt\s*%)?(?:\s*[A-Z][A-Za-z0-9 ]{{0,8}})?"),
    ),
    (
        "composition",
        "Concentration",
        re.compile(
            rf"not less than\s+{NUM}\s*mol/L\s+and not more than\s+{NUM}\s*mol/L|{RANGE}\s*mol/L"
        ),
    ),
    (
        "structure",
        "Dimension",
        re.compile(
            rf"{NUM}\s*(?:nm|μm|µm)\s*(?:or less|or more)?(?:\s*(?:and|to)\s*{NUM}\s*(?:nm|μm|µm)(?:\s*or less)?)?|{NUM}\s*(?:nm|μm|µm)\s*to\s*{NUM}\s*(?:nm|μm|µm)"
        ),
    ),
]
MATERIALS = [
    "hard carbon",
    "sodium titanate",
    "carbon nanofibres",
    "carbon networks",
    "graphite",
    "silicon particles",
    "lignin-derived hard carbon",
    "X/hard carbon composite",
    "aluminum or aluminum alloy",
    "nanocomposite",
    "H 2 O 2",
]
FORMULA = re.compile(r"\b(?:[A-Z][a-z]?\d*(?:[+\-]x)?){2,}\b")
OPERATIONS = [
    "calcination",
    "lyophilizing",
    "heated",
    "pyrolysis",
    "carbonization",
    "pressed",
    "sintering",
    "annealing",
]


def _plan(payload: dict) -> dict:
    q = payload["question"]
    ql = q.lower()
    terms: list[str] = []
    concepts: list[str] = []
    synonyms: dict[str, list[str]] = {}
    for key, exp in DOMAIN_EXPANSIONS.items():
        if key.replace("-", " ") in ql.replace("-", " "):
            concepts.append(key)
            synonyms[key] = exp
            terms += exp
    words = [w for w in re.findall(r"[a-zA-Z][a-zA-Z0-9\-]+", ql) if w not in STOP and len(w) > 2]
    if not terms:
        terms = words[:8]
        concepts = words[:4]
    required: list[str] = []
    if "sodium-ion" in concepts:
        required = ["sodium"]
        if "anode" in concepts:
            terms += SODIUM_ANODE_EXTRAS
    return {
        "objective": q,
        "concepts": concepts,
        "search_terms": list(dict.fromkeys(terms)),
        "required_terms": required,
        "synonyms": synonyms,
        "extraction_targets": [
            "material",
            "composition",
            "process",
            "condition",
            "performance",
            "structure",
        ],
        "rationale": "Deterministic keyword expansion (mock planner).",
    }


def _context_op(text: str, start: int) -> str | None:
    window = text[max(0, start - 60) : start].lower()
    found = [op for op in OPERATIONS if op in window]
    return found[-1] if found else None


_SENT_END = re.compile(r"(?<=[.;])\s+(?=[A-Z(])")


def quote_for(text: str, start: int, end: int, max_len: int = 300) -> str:
    """Shortest sentence of `text` covering [start, end); whole text when it is short."""
    text_s = text.strip()
    if len(text_s) <= max_len:
        return text_s
    bounds = [0] + [m.end() for m in _SENT_END.finditer(text)] + [len(text)]
    for a, b in zip(bounds, bounds[1:]):
        if a <= start and end <= b:
            return text[a:b].strip()
    return text_s


def _extract(payload: dict) -> dict:
    facts = []
    for p in payload["passages"]:
        pid, text = p["passage_id"], p["text"]
        seen_spans: list[tuple[int, int]] = []
        for category, label, pat in PATTERNS:
            for m in pat.finditer(text):
                s, e = m.span()
                if any(a <= s < b or a < e <= b for a, b in seen_spans):
                    continue
                seen_spans.append((s, e))
                value = m.group(0).strip()
                op = _context_op(text, s)
                what = f"{label} ({op})" if op else label
                facts.append(
                    {
                        "passage_id": pid,
                        "category": category,
                        "statement": f"{what}: {value}",
                        "quote": quote_for(text, s, e),
                        "value": value,
                        "unit": None,
                    }
                )
        low = text.lower()
        for mat in MATERIALS:
            i = low.find(mat.lower())
            if i >= 0:
                facts.append(
                    {
                        "passage_id": pid,
                        "category": "material",
                        "statement": f"Material: {text[i : i + len(mat)]}",
                        "quote": quote_for(text, i, i + len(mat)),
                        "value": None,
                        "unit": None,
                    }
                )
        for m in FORMULA.finditer(text):
            if any(ch.isdigit() for ch in m.group(0)):
                facts.append(
                    {
                        "passage_id": pid,
                        "category": "composition",
                        "statement": f"Chemical formula: {m.group(0)}",
                        "quote": quote_for(text, *m.span()),
                        "value": m.group(0),
                        "unit": None,
                    }
                )
    return {"facts": facts}


_PROSECUTION_RULES = [
    ("rejection", re.compile(r"[^.]*\brejected\b[^.]*\.")),
    ("allowance", re.compile(r"[^.]*\ballow(?:ed|able)\b[^.]*\.")),
    ("amendment", re.compile(r"[^.]*\b(?:amended|cancell?ed)\b[^.]*\.")),
    ("procedural", re.compile(r"[^.]*\bterminal disclaimers?\b[^.]*\.")),
]


def _extract_prosecution(payload: dict) -> dict:
    """One fact per sentence that names a rejection, allowance, amendment or disclaimer."""
    facts = []
    for p in payload["passages"]:
        taken: set[str] = set()
        for category, pat in _PROSECUTION_RULES:
            for m in pat.finditer(p["text"]):
                sentence = m.group(0).strip()
                if len(sentence) < 12 or sentence in taken:
                    continue
                taken.add(sentence)
                facts.append(
                    {
                        "passage_id": p["passage_id"],
                        "category": category,
                        "statement": sentence[:590],
                        "quote": sentence,
                    }
                )
    return {"facts": facts}


def _summarize(payload: dict) -> dict:
    facts = payload["facts"]
    if not facts:
        return {"sentences": []}
    pubs = sorted({f["publication_number"] for f in facts})
    first = facts[0]
    sentences = [
        {
            "text": f"{len(pubs)} publication(s) ({', '.join(pubs)}) contain verified disclosures "
            f"on {payload['theme']}.",
            "fact_ids": [f["fact_id"] for f in facts],
        },
        {
            "text": f"For example, {first['publication_number']} states: {first['statement'].rstrip('.')}.",
            "fact_ids": [first["fact_id"]],
        },
    ]
    return {"sentences": sentences}


class MockLLM(LLMClient):
    name = "mock"
    model = "deterministic-rules-v1"

    def _complete(
        self, system: str, user: str, *, max_tokens=None, temperature=None, json_schema=None
    ) -> LLMResponse:
        task = task_of(system)
        payload = payload_of(user)
        if task == "plan":
            out = _plan(payload)
        elif task == "extract":
            out = _extract(payload)
        elif task == "extract_prosecution":
            out = _extract_prosecution(payload)
        elif task == "summarize":
            out = _summarize(payload)
        elif task == "judge":
            out = {"verdict": "supported", "reason": "mock judge defers to deterministic checks"}
        else:
            out = {}
        text = json.dumps(out, ensure_ascii=False)
        return LLMResponse(
            text=text, prompt_tokens=len(user) // 4, completion_tokens=len(text) // 4
        )
