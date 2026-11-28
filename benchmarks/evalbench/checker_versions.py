"""The checker as it was on the day a frozen file was made.

Two files of the dataset were made from what the rule-based checker said at the time:

- `sampling/support_draw.json`: the 160 system outputs were drawn in strata defined by the
  checker's verdict (`draw_support_items.py`);
- `sampling/recheck_1.json`: the recheck list holds the items whose label differed from the
  checker's verdict (`build_recheck.py`).

Both were made with checker version 3. When the checker changes, its verdicts change, and a
script that asks the CURRENT checker can no longer rebuild those files. Redrawing is not an
option: it would change the items and orphan every label. So the scripts ask the checker of the
day instead, and that checker is kept here as a file:

    frozen/verification_v3.py   an exact copy of src/patentflow/pipeline/verification.py as it
                                was in git commit 685a9c5 (verifier version 3)
    frozen/rules_v4.py          an exact copy of src/prooflayer/verify/rules.py as it was in
                                git commit 8607e43 (verifier version 4), kept so that version 4
                                can be run beside version 5 (docs/evalbench/CHECKER-V5.md)
    frozen/rules_v5.py          an exact copy of src/prooflayer/verify/rules.py as it was in
                                git commit 60b542d (verifier version 5), kept so that version 5
                                can be run beside version 6 (benchmarks/VERIFIER-V6.md)
    frozen/rules_v6.py          an exact copy of src/prooflayer/verify/rules.py as it was in
                                git commit f1aaf7d (verifier version 6), kept so that version 6
                                can be run beside version 7 (docs/evalbench/GATE-V1.md)
    frozen/rules_v7.py          an exact copy of src/prooflayer/verify/rules.py as it was in
                                git commit 6570f50 (verifier version 7, the file gate 1 locked),
                                kept so that version 7 can be run beside version 8
                                (docs/evalbench/GATE-V2.md)

The two copies are not the same kind of file. Version 3 is a whole PatentFlow module: it has
its own `check_fact`. Version 4 is the engine's rule file, which works on plain strings
(`check_support`) and knows nothing about patents; `frozen()` puts PatentFlow's `check_fact`
around it (`around_rules`), exactly as the live checker has it around the live rules.

A copy is never edited. `frozen()` checks its sha256 before running it and stops if one
character differs. A copy in the repository, and not `git show <commit>`, because a shallow
clone (what CI checks out) has no history, and a commit hash does not survive a rebase.

The live checker is NOT loaded from here. The benchmark judges with
`patentflow.pipeline.verification`, through the adapter.
"""

from __future__ import annotations

import hashlib
import types
from pathlib import Path

from evalbench.schema import SupportItem
from patentflow.pipeline.verification import check_fact_with
from patentflow.schemas import ExtractedFact, FactCategory, Passage, PatentDocument

HERE = Path(__file__).resolve().parent
# version -> (file, sha256 of the file, what the file is)
#   "module": a whole checker with its own `check_fact`
#   "rules":  the engine's rule file; `check_fact` has to be put around it
FROZEN = {
    3: (
        HERE / "frozen" / "verification_v3.py",
        "3c888ee1dae10477229d623661affbc70b5a382d4e9a5e0d0518e001b203e46d",
        "module",
    ),
    4: (
        HERE / "frozen" / "rules_v4.py",
        "b36534cf32355e2815d5f1535ccdb0c619f20f8609627fc147a34933cae67e2f",
        "rules",
    ),
    5: (
        HERE / "frozen" / "rules_v5.py",
        "b6e84da134cb81e5d3163aacf379017b5419022e529a8666d50523044f5721af",
        "rules",
    ),
    6: (
        HERE / "frozen" / "rules_v6.py",
        "92286cdb3af240de250f14d8009f2c66034d92164f7c55219714e3895665bc54",
        "rules",
    ),
    7: (
        HERE / "frozen" / "rules_v7.py",
        "0bd6ed23e30083d059c78e1ee0c815f716b094239e971d04ce0c834f4f234639",
        "rules",
    ),
}


def module_from_source(name: str, source: str) -> types.ModuleType:
    """Run a copy of the checker's source as its own module object.

    Two copies share nothing: changing a constant of one leaves the other alone.
    """
    module = types.ModuleType(name)
    module.__file__ = name
    exec(compile(source, name, "exec"), module.__dict__)  # noqa: S102 - our own file
    return module


def around_rules(rules: types.ModuleType) -> types.SimpleNamespace:
    """A checker made from a copy of the engine's rule file: PatentFlow's part put around it.

    The rule file judges three plain strings. `judge` below needs `check_fact`, which takes a
    fact and its documents. `check_fact_with` is that outer part, and it uses whichever rule
    module it is handed. What comes back has the three names the scripts read.
    """

    def check_fact(fact, documents, statement=None, extra_label_words=frozenset()):
        return check_fact_with(rules, fact, documents, statement, extra_label_words)

    return types.SimpleNamespace(
        check_fact=check_fact,
        VERIFIER_VERSION=rules.VERIFIER_VERSION,
        CONTEXT_CHARS=rules.CONTEXT_CHARS,
    )


def frozen_source(version: int) -> str:
    if version not in FROZEN:
        raise SystemExit(f"no frozen copy of checker version {version}")
    path, wanted, _ = FROZEN[version]
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != wanted:
        raise SystemExit(f"{path} was edited: it must stay the exact copy it was frozen as")
    return data.decode("utf-8")


def frozen(version: int) -> types.ModuleType | types.SimpleNamespace:
    """The checker of that version: something with `check_fact` and `VERIFIER_VERSION`."""
    module = module_from_source(f"checker_v{version}", frozen_source(version))
    if version != module.VERIFIER_VERSION:
        raise SystemExit(f"the frozen file for version {version} says {module.VERIFIER_VERSION}")
    return around_rules(module) if FROZEN[version][2] == "rules" else module


def judge(checker: types.ModuleType, item: SupportItem):
    """One support item, judged by `checker.check_fact`. Returns PatentFlow's Verification.

    The fact and the one-passage document are built exactly as
    `evalbench.adapters.patentflow.PatentFlowAdapter.judge_support` builds them, so a verdict
    from here is the verdict a benchmark run with that checker would give.
    `tests/test_evalbench_adapter_patentflow.py` checks the two against each other.
    """
    documents: dict[str, PatentDocument] = {}
    if item.passage_text is not None:
        documents[item.doc_id] = PatentDocument(
            publication_number=item.doc_id,
            title="",
            provider="evalbench_item",
            passages=[
                Passage(
                    passage_id=item.passage_id,
                    publication_number=item.doc_id,
                    section="description",
                    text=item.passage_text,
                )
            ],
        )
    fact = ExtractedFact.model_construct(
        fact_id=item.item_id,
        publication_number=item.doc_id,
        passage_id=item.passage_id,
        category=FactCategory.other,
        statement=item.statement,
        quote=item.quote,
        value=None,
        unit=None,
        extractor="evalbench",
    )
    return checker.check_fact(fact, documents)
