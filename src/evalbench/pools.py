"""Freezing questions and building the judging pools.

Two steps, in this order, and the order is the point (docs/evalbench/SPEC.md, decision 4):

1. `freeze_questions` copies the reviewed drafts to `questions.jsonl` and pins that file in
   the manifest. From then on the questions cannot drift towards what a system happened to find.
2. `build_pools` asks each retriever for its top documents per frozen question, merges them
   into one pool per question and shuffles it. The expert grades the pool blind.

A pool remembers a hash of the question text it was built for. If the question is edited
afterwards, the hash no longer fits and the pool is *stale*: the labelling page stops showing
it and `evalbench validate` reports it. A stale pool is never silently used.

Files written, all inside the dataset folder (the labelling page reads exactly these):

    questions.jsonl            frozen QuestionItems
    pools/<question id>.jsonl  one PoolEntry per pooled document, in shuffled order
    pools/index.json           per pool: the question hash, k, the seed, the retrievers that
                               contributed, and the ones that were skipped with the reason

A pool is meant to come from every retriever the adapter plans (three for PatentFlow). When
one could not run, the pool is still built, but it is a *partial pool* and every place that
shows it says so: a pool from fewer retrievers finds fewer of the relevant documents, so a
score measured against it flatters the retrievers that did run.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from evalbench.adapters.base import Adapter, RetrieverSkipped, check_ranking
from evalbench.io import (
    file_entry,
    load_manifest,
    read_jsonl,
    save_manifest,
    sha256_file,
)
from evalbench.labelling import (
    POOLS_DIR,
    POOLS_INDEX,
    QUESTIONS_FILE,
    RELEVANCE_LABELS_FILE,
    question_hash,
)
from evalbench.questions import check_questions
from evalbench.sampling import hash_order
from evalbench.schema import (
    CorpusDocument,
    DatasetManifest,
    Nomination,
    PoolEntry,
    QuestionItem,
    RelevanceLabelRecord,
)

CORPUS_FILE = "corpus.jsonl.gz"
DRAFT_QUESTIONS = "drafts/questions.jsonl"
# The word every AI-drafted question carries in `notes`. Deleting it from a question is how
# the owner says "I have read this one and it is mine now".
DRAFT_MARKER = "DRAFT"
DEFAULT_K = 10
# The pool file order is a hash order under this seed (see evalbench.sampling): the same
# documents always come out in the same order, on any machine.
POOL_SEED = "pools/shuffle/1"
POOLS_SCHEMA = "evalbench.pools/1"


class PoolError(ValueError):
    """Pools cannot be built or read as asked. The message says why."""


# ---------------------------------------------------------------------------------------
# Manifest helper
# ---------------------------------------------------------------------------------------


def pin_files(dataset: Path, relative_paths: Sequence[str]) -> None:
    """Add (or refresh) the checksum of the named files in dataset.json. Others are untouched."""
    old = load_manifest(dataset)
    files = dict(old.files)
    for rel in relative_paths:
        files[rel] = file_entry(dataset / rel)
    # The manifest model is frozen (it cannot be edited in place), so build a new one.
    save_manifest(dataset, DatasetManifest(**{**old.model_dump(), "files": files}))


# ---------------------------------------------------------------------------------------
# Freezing
# ---------------------------------------------------------------------------------------


def still_marked(questions: Sequence[QuestionItem]) -> list[str]:
    """Ids of the questions whose notes still say DRAFT."""
    return [q.item_id for q in questions if DRAFT_MARKER in q.notes]


def freeze_questions(dataset: Path | str, *, confirm: bool) -> tuple[int, list[str]]:
    """Validate the drafts, copy them to questions.jsonl and pin that file.

    Returns (exit code, lines to print). Exit code 0 only when the file was written.
    Refuses when: frozen questions already exist (they are never replaced); a draft has a
    problem (a quote not in its passage, patentability wording, ...); a question still says
    DRAFT in its notes (nobody has signed it off); or `confirm` is False (a dry run).
    """
    dataset = Path(dataset)
    target = dataset / QUESTIONS_FILE
    if target.exists():
        return 1, [
            f"REFUSED: {target} already exists. Frozen questions are never replaced;",
            "a change after freezing is a new dataset version (see drafts/README.md).",
        ]
    questions = read_jsonl(dataset / DRAFT_QUESTIONS, QuestionItem)
    corpus = read_jsonl(dataset / CORPUS_FILE, CorpusDocument)
    problems = check_questions(questions, corpus, corpus_id=load_manifest(dataset).name)
    if problems:
        return 1, [
            *(f"PROBLEM  {p}" for p in problems),
            "REFUSED: fix the problems above, then freeze again.",
        ]
    marked = still_marked(questions)
    if marked:
        return 1, [
            f"REFUSED: {len(marked)} questions still say {DRAFT_MARKER} in their notes:",
            "  " + " ".join(marked),
            "Review each one, delete the marker from its notes, then freeze again.",
        ]
    if not confirm:
        return 1, [
            f"{len(questions)} questions are ready. Nothing written: add --confirm to freeze."
        ]

    # Copy the bytes unchanged, so the frozen file is exactly what was checked a moment ago.
    target.write_bytes((dataset / DRAFT_QUESTIONS).read_bytes())
    pin_files(dataset, [QUESTIONS_FILE])
    return 0, [
        f"FROZEN: {target} ({len(questions)} questions), pinned in dataset.json.",
        "Commit both files before any retriever is run on the corpus.",
    ]


def questions_state(dataset: Path | str) -> tuple[str, str]:
    """("none" | "frozen" | "broken", a sentence saying why).

    Frozen means more than "the file exists": the manifest must pin it and the checksum must
    fit. A questions.jsonl that somebody edited by hand after freezing is "broken".
    """
    dataset = Path(dataset)
    path = dataset / QUESTIONS_FILE
    if not path.is_file():
        return "none", "no frozen questions (questions.jsonl does not exist)"
    entry = load_manifest(dataset).files.get(QUESTIONS_FILE)
    if entry is None:
        return (
            "broken",
            "questions.jsonl exists but the manifest does not pin it: it was not frozen",
        )
    if entry.sha256 != sha256_file(path):
        return "broken", "questions.jsonl differs from the checksum it was frozen with"
    return "frozen", "questions.jsonl is pinned and unchanged"


def frozen_questions(dataset: Path | str) -> list[QuestionItem]:
    """The frozen questions, or a PoolError when there are none or the file was tampered with."""
    state, why = questions_state(dataset)
    if state != "frozen":
        raise PoolError(f"the questions are not frozen: {why}")
    return read_jsonl(Path(dataset) / QUESTIONS_FILE, QuestionItem)


# ---------------------------------------------------------------------------------------
# Reading pools and finding stale ones
# ---------------------------------------------------------------------------------------


def read_index(dataset: Path | str) -> dict:
    path = Path(dataset) / POOLS_INDEX
    if not path.is_file():
        return {"schema": POOLS_SCHEMA, "pools": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def pool_path(dataset: Path | str, question_id: str) -> Path:
    return Path(dataset) / POOLS_DIR / f"{question_id}.jsonl"


def pool_state(dataset: Path | str, question: QuestionItem, index: dict) -> str:
    """ "missing", "stale" or "current" for one question."""
    tag = index.get("pools", {}).get(question.item_id)
    if tag is None or not pool_path(dataset, question.item_id).is_file():
        return "missing"
    if tag.get("question_sha256") != question_hash(question.question):
        return "stale"
    return "current"


def pool_coverage(tag: dict) -> tuple[int, int] | None:
    """(retrievers that ran, retrievers planned) for one pool's index entry.

    None for a pool written before the plan was recorded: how complete it is, is unknown.
    """
    planned = tag.get("planned")
    if not planned:
        return None
    ran = tag.get("retrievers", {})
    return sum(1 for name in planned if name in ran), len(planned)


def coverage_text(tag: dict) -> str:
    """The words every report uses for a pool: "partial pool (2 of 3 retrievers)"."""
    coverage = pool_coverage(tag)
    if coverage is None:
        return "pool of unknown completeness (built before the planned retrievers were recorded)"
    ran, planned = coverage
    kind = "full" if ran == planned else "partial"
    return f"{kind} pool ({ran} of {planned} retrievers)"


def is_partial(tag: dict) -> bool:
    coverage = pool_coverage(tag)
    return coverage is not None and coverage[0] < coverage[1]


def overlap(entries: Sequence[PoolEntry]) -> dict[str, dict[str, int]]:
    """Per retriever: how many documents of one pool it nominated, and how many ONLY it did.

    `alone` is the number the pool would lose without that retriever. This describes the pool;
    it says nothing about which retriever is better, because no document has been judged.
    """
    table: dict[str, dict[str, int]] = {}
    for entry in entries:
        names = {n.retriever for n in entry.nominations}
        for name in names:
            row = table.setdefault(name, {"nominated": 0, "alone": 0})
            row["nominated"] += 1
            row["alone"] += len(names) == 1
    return dict(sorted(table.items()))


@dataclass(frozen=True)
class PoolCheck:
    problems: tuple[str, ...]  # something is wrong and must be fixed
    notes: tuple[str, ...]  # a state worth knowing that is not an error (no pool built yet)
    current: tuple[str, ...]  # question ids whose pool can be used


def check_pools(
    dataset: Path | str, questions: Sequence[QuestionItem], corpus_doc_ids: set[str]
) -> PoolCheck:
    """Hold every pool against the frozen questions and the corpus."""
    dataset = Path(dataset)
    index = read_index(dataset)
    tagged = index.get("pools", {})
    problems: list[str] = []
    notes: list[str] = []
    current: list[str] = []
    known = {q.item_id for q in questions}

    for q in questions:
        qid = q.item_id
        state = pool_state(dataset, q, index)
        if state == "missing":
            notes.append(f"{qid}: no pool has been built for this question")
            continue
        if state == "stale":
            problems.append(
                f"{qid}: its pool is stale (the question text changed after the pool was built)"
            )
            continue
        entries = read_jsonl(pool_path(dataset, qid), PoolEntry)
        doc_ids = [e.doc_id for e in entries]
        bad: list[str] = []
        if any(e.question_id != qid for e in entries):
            bad.append("holds entries of another question")
        if len(doc_ids) != len(set(doc_ids)):
            bad.append("lists a document more than once")
        outside = sorted(set(doc_ids) - corpus_doc_ids)
        if outside:
            bad.append(f"names documents that are not in the corpus ({', '.join(outside[:3])})")
        if not entries:
            bad.append("is empty")
        if bad:
            problems.extend(f"{qid}: its pool {b}" for b in bad)
        else:
            current.append(qid)
            if is_partial(tagged[qid]):
                # Not an error (the pool can be judged), but it must never go unsaid.
                skipped = "; ".join(
                    f"{name}: {why}" for name, why in tagged[qid].get("skipped", {}).items()
                )
                notes.append(f"{qid}: {coverage_text(tagged[qid])}. Missing: {skipped}")

    pools_dir = dataset / POOLS_DIR
    on_disk = {p.stem for p in pools_dir.glob("*.jsonl")} if pools_dir.is_dir() else set()
    for extra in sorted((on_disk | set(tagged)) - known):
        problems.append(f"{extra}: a pool exists for a question that is not in questions.jsonl")
    return PoolCheck(tuple(problems), tuple(notes), tuple(current))


def load_pool(dataset: Path | str, question_id: str) -> list[PoolEntry]:
    return read_jsonl(pool_path(dataset, question_id), PoolEntry)


# ---------------------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------------------


def merge_rankings(
    question_id: str, rankings: dict[str, Sequence[str]], seed: str = POOL_SEED
) -> list[PoolEntry]:
    """The union of several rankings as pool entries, one per document, in shuffled order.

    `rankings` maps a retriever name to its documents, best first. A document proposed by two
    retrievers appears ONCE, carrying both nominations with the rank each gave it.
    The order is a hash order, so it says nothing about any retriever's rank.
    """
    nominations: dict[str, list[Nomination]] = {}
    for retriever in sorted(rankings):
        for rank, doc_id in enumerate(rankings[retriever], start=1):
            nominations.setdefault(doc_id, []).append(Nomination(retriever=retriever, rank=rank))
    return [
        PoolEntry(question_id=question_id, doc_id=doc_id, nominations=tuple(nominations[doc_id]))
        for doc_id in hash_order(nominations, seed, question_id)
    ]


@dataclass
class PoolBuild:
    built: dict[str, int] = field(default_factory=dict)  # question id -> documents in its pool
    kept: list[str] = field(default_factory=list)  # question ids whose current pool was left alone
    retrievers: list[str] = field(default_factory=list)
    not_built: dict[str, str] = field(default_factory=dict)
    planned: list[str] = field(default_factory=list)
    # question id -> {retriever: why it did not contribute to that question's pool}
    skipped: dict[str, dict[str, str]] = field(default_factory=dict)
    # question id -> "partial pool (2 of 3 retrievers)" / "full pool (3 of 3 retrievers)"
    coverage: dict[str, str] = field(default_factory=dict)


def build_pools(
    dataset: Path | str,
    adapter: Adapter,
    *,
    retrievers: Sequence[str] | None = None,
    k: int = DEFAULT_K,
    rebuild_stale: bool = False,
) -> PoolBuild:
    """Build the pool of every frozen question that has none (or a stale one, if allowed).

    Every retriever the adapter can run is used (or only the ones named in `retrievers`). A
    retriever that cannot run, for all questions or for one, is left out of that pool and the
    reason is written next to it in the index. A pool that is current is never rebuilt:
    judgments may already hang on it. No pool is written unless every check passes first.
    """
    dataset = Path(dataset)
    if k < 1:
        raise PoolError("k must be at least 1")
    questions = frozen_questions(dataset)

    not_built = adapter.retrievers_not_built()
    names = list(retrievers) if retrievers else list(adapter.retrievers())
    for name in names:
        if name in not_built:
            raise PoolError(f"retriever '{name}' is {not_built[name]}")
        if name not in adapter.retrievers():
            raise PoolError(f"adapter '{adapter.name}' has no retriever '{name}'")
    if not names:
        raise PoolError(f"adapter '{adapter.name}' offers no retriever")

    index = read_index(dataset)
    states = {q.item_id: pool_state(dataset, q, index) for q in questions}
    stale = [qid for qid, s in states.items() if s == "stale"]
    if stale and not rebuild_stale:
        raise PoolError(
            f"stale pools: {' '.join(stale)}. The question text changed after these pools were "
            "built. Rebuild them on purpose with --rebuild-stale."
        )
    if stale:
        # A judgment is about one question AND one document. If the question changed, the old
        # judgments answer a question that no longer exists; refuse rather than mix them.
        labels = dataset / RELEVANCE_LABELS_FILE
        judged = (
            {r.question_id for r in read_jsonl(labels, RelevanceLabelRecord)}
            if labels.is_file()
            else set()
        )
        blocked = sorted(set(stale) & judged)
        if blocked:
            raise PoolError(
                f"{' '.join(blocked)}: already has relevance judgments, so its pool cannot be "
                "rebuilt. Give the edited question a new id instead."
            )

    corpus = read_jsonl(dataset / CORPUS_FILE, CorpusDocument)
    known = {d.doc_id for d in corpus}
    # may_write=True: this is the one command during which an adapter may record a side file
    # in the dataset (PatentFlow: the search terms its model planned for a question).
    adapter.use_dataset(dataset, may_write=True)
    adapter.prepare(corpus)

    planned = list(adapter.retrievers_planned())
    result = PoolBuild(retrievers=names, not_built=dict(not_built), planned=planned)
    new_pools: dict[str, list[PoolEntry]] = {}
    ran: dict[str, dict[str, int]] = {}
    try:
        for q in questions:
            if states[q.item_id] == "current":
                result.kept.append(q.item_id)
                continue
            rankings: dict[str, Sequence[str]] = {}
            # Start from the retrievers that cannot run at all, or were not asked for.
            skipped = {
                name: not_built.get(name, "not asked for (--retriever named others)")
                for name in planned
                if name not in names
            }
            for name in names:
                try:
                    ranked = adapter.retrieve(q, name, k)
                except RetrieverSkipped as e:
                    # This retriever cannot answer THIS question. Write down why and go on;
                    # the pool is then partial and is reported as partial.
                    skipped[name] = str(e)
                    continue
                problems = check_ranking(ranked, known, k)
                if problems:
                    raise PoolError("; ".join(problems))
                rankings[name] = ranked.doc_ids
            entries = merge_rankings(q.item_id, rankings)
            if not entries:
                raise PoolError(f"{q.item_id}: no retriever returned any document")
            new_pools[q.item_id] = entries
            ran[q.item_id] = {name: len(docs) for name, docs in rankings.items()}
            result.skipped[q.item_id] = skipped
    finally:
        # A side file the adapter recorded (a plan that cost a model call) is kept and pinned
        # even if a later question fails: the next build reads it instead of asking again.
        side_files = list(adapter.files_written())
        if side_files:
            pin_files(dataset, side_files)

    # Every check has passed: only now write.
    tagged = dict(index.get("pools", {}))
    written: list[str] = []
    for q in questions:
        entries = new_pools.get(q.item_id)
        if entries is None:
            continue
        path = pool_path(dataset, q.item_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(e.model_dump(mode="json"), sort_keys=True) for e in entries]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tagged[q.item_id] = {
            "question_sha256": question_hash(q.question),
            "entries": len(entries),
            "k": k,
            "seed": POOL_SEED,
            "adapter": adapter.name,
            # Only the retrievers that really ran for this question, with their settings.
            "retrievers": {name: adapter.retriever_config(name) for name in ran[q.item_id]},
            "planned": planned,
            # How many documents each one proposed (0 = it ran and found nothing).
            "contributed": ran[q.item_id],
            "skipped": result.skipped[q.item_id],
        }
        result.coverage[q.item_id] = coverage_text(tagged[q.item_id])
        result.built[q.item_id] = len(entries)
        written.append(f"{POOLS_DIR}/{q.item_id}.jsonl")

    if written:
        index_out = {
            "schema": POOLS_SCHEMA,
            "note": (
                "A pool is the union of the top k documents of each retriever, shuffled by hash. "
                "A document outside a pool is unjudged, which means unknown, not irrelevant. "
                "A pool with an entry under 'skipped' is a partial pool."
            ),
            "not_built": dict(not_built),
            "pools": tagged,
        }
        (dataset / POOLS_INDEX).write_text(
            json.dumps(index_out, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        # Pools are part of the frozen release, so the manifest pins them (labels are not).
        pin_files(dataset, [*written, POOLS_INDEX])
    return result


# ---------------------------------------------------------------------------------------
# Topping up: a later system nominates documents nobody has judged
# ---------------------------------------------------------------------------------------


@dataclass
class TopUp:
    # question id -> the documents added to its pool, in the order they were appended
    added: dict[str, list[str]] = field(default_factory=dict)
    # question id -> {retriever: how many documents it returned}
    contributed: dict[str, dict[str, int]] = field(default_factory=dict)
    # question id -> {retriever: why it did not answer this question}
    skipped: dict[str, dict[str, str]] = field(default_factory=dict)
    retrievers: list[str] = field(default_factory=list)


def top_up_pools(
    dataset: Path | str,
    adapter: Adapter,
    *,
    retrievers: Sequence[str] | None = None,
    k: int = DEFAULT_K,
) -> TopUp:
    """Add to each current pool the top-k documents of `adapter` that are not in it yet.

    WHY this exists. SPEC decision 4: "a system that surfaces unjudged documents is not scored
    against others until [they have been] judged". A new retriever's top 10 holds documents
    the original three never proposed. They are unjudged, which means unknown. Before the new
    retriever is compared with anything, those documents are put into the pool so a judge
    can grade them.

    What it never does: it never changes or removes an existing entry (judgments hang on
    them), and it never rebuilds a pool. New entries are APPENDED, in hash order among
    themselves, so their order says nothing about any retriever's rank. Each top-up is written
    down in `pools/index.json` under the pool's `top_ups` list (adapter, retrievers and their
    settings, k, the documents added). A document that was already in the pool keeps its old
    line: the new retriever's nomination of it is counted in `contributed`, not written there.
    """
    dataset = Path(dataset)
    if k < 1:
        raise PoolError("k must be at least 1")
    questions = frozen_questions(dataset)
    not_built = adapter.retrievers_not_built()
    names = list(retrievers) if retrievers else list(adapter.retrievers())
    for name in names:
        if name in not_built:
            raise PoolError(f"retriever '{name}' is {not_built[name]}")
        if name not in adapter.retrievers():
            raise PoolError(f"adapter '{adapter.name}' has no retriever '{name}'")
    if not names:
        raise PoolError(f"adapter '{adapter.name}' offers no retriever")

    index = read_index(dataset)
    states = {q.item_id: pool_state(dataset, q, index) for q in questions}
    not_current = [qid for qid, state in states.items() if state != "current"]
    if not_current:
        # A missing pool is built with `build-pools`; a stale one answers an old question.
        raise PoolError(
            f"only a current pool can be topped up; not current: {' '.join(not_current)}"
        )

    corpus = read_jsonl(dataset / CORPUS_FILE, CorpusDocument)
    known = {d.doc_id for d in corpus}
    # may_write=False: a top-up reads recorded side files, it never has a model plan new ones.
    adapter.use_dataset(dataset, may_write=False)
    adapter.prepare(corpus)

    result = TopUp(retrievers=names)
    new_entries: dict[str, list[PoolEntry]] = {}
    for q in questions:
        in_pool = {e.doc_id for e in load_pool(dataset, q.item_id)}
        rankings: dict[str, Sequence[str]] = {}
        skipped: dict[str, str] = {}
        for name in names:
            try:
                ranked = adapter.retrieve(q, name, k)
            except RetrieverSkipped as e:
                skipped[name] = str(e)
                continue
            problems = check_ranking(ranked, known, k)
            if problems:
                raise PoolError("; ".join(problems))
            rankings[name] = ranked.doc_ids
        fresh = [e for e in merge_rankings(q.item_id, rankings) if e.doc_id not in in_pool]
        new_entries[q.item_id] = fresh
        result.added[q.item_id] = [e.doc_id for e in fresh]
        result.contributed[q.item_id] = {name: len(docs) for name, docs in rankings.items()}
        result.skipped[q.item_id] = skipped

    # Every ranking passed its checks: only now write.
    tagged = dict(index.get("pools", {}))
    written: list[str] = []
    for q in questions:
        fresh = new_entries[q.item_id]
        if not fresh:
            continue
        path = pool_path(dataset, q.item_id)
        lines = [json.dumps(e.model_dump(mode="json"), sort_keys=True) for e in fresh]
        # "a" = append: the bytes already in the file are not touched.
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        tag = dict(tagged[q.item_id])
        tag["entries"] = tag["entries"] + len(fresh)
        tag["top_ups"] = [
            *tag.get("top_ups", []),
            {
                "adapter": adapter.name,
                "k": k,
                "retrievers": {
                    name: adapter.retriever_config(name) for name in result.contributed[q.item_id]
                },
                "contributed": result.contributed[q.item_id],
                "skipped": result.skipped[q.item_id],
                "added": result.added[q.item_id],
            },
        ]
        tagged[q.item_id] = tag
        written.append(f"{POOLS_DIR}/{q.item_id}.jsonl")
    if written:
        index_out = {**index, "pools": tagged}
        (dataset / POOLS_INDEX).write_text(
            json.dumps(index_out, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        pin_files(dataset, [*written, POOLS_INDEX])
    return result
