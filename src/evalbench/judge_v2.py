"""Version 2 of the LLM judge for support items, and the rule it has to pass.

WHY A VERSION 2. Version 1 (`evalbench/judge.py`) failed its calibration: kappa 0.562 against
the expert labels where 0.70 was needed. Reading its disagreements on the development half
(`docs/evalbench/JUDGE.md`, "Why version 1 disagreed") showed three faults of the judge itself:

1. It punished a statement for saying LESS than its quote. The guide asks whether the quote
   backs the statement, not whether the statement repeats the quote.
2. It wanted the subject inside the quote. The owner ruled that the passage may supply the
   subject of a bare value (guide, worked call C).
3. It chose `unsupported` for a wrong number where the guide's own worked call says `partial`.

A fourth fault showed on a made-up probe, not on a benchmark item: the model named a gap in
its own words and then answered as if there were none. `judge_item_v2` now catches an answer
that contradicts itself (`contradicts_itself`) and asks once more.

WHAT CHANGED. The model no longer chooses a label. It answers five yes-or-no questions, one
for each reason in the guide's table, in the guide's order. CODE turns the answers into the
label (`label_from_answers`): the first question answered yes is the reason, and the reason
decides the label the way the guide's worked calls do. The prompt states the guide's reading
rules and the owner rulings up front, with made-up worked examples. Nothing else changed: the
address check is the same code, the model sees the same three texts and the whole guide, and
it never sees the checker's verdict or a human label.

WHAT VERSION 2 MAY NOT DO. It must not learn the labeller's known mistakes. Three expert
labels accept a changed unit and are wrong by construction (`docs/evalbench/LABEL-LOG.md`).
The prompt says the opposite: a changed unit is a wrong number. A test pins that.

THE PASS RULE OF VERSION 2, FIXED BEFORE THE HELD-OUT RUN (2026-11-26). Same bar as version 1,
nothing loosened:

  C1. Cohen's kappa between the judge and the expert, over the four labels, is at least
      `KAPPA_MIN` (0.70) on the HELD-OUT half of `sampling/judge_split_2.json`. It must hold
      on all held-out expert labels AND on the held-out labels that were not led by an AI.
  C2. The gap to the expert's own retest kappa stays "not measurable": no retest exists.
  An item the judge could not answer counts as a disagreement.

  PASS = C1 holds in both held-out groups. Anything else is FAIL.

  The development half decides nothing. Its figures are shown under the words "tuned on, not
  evidence". The held-out half is scored ONCE; the judge is not changed after that score.

  Said beside the rule, before any result: the held-out half is 37 items (26 not AI-led).
  Kappa on that few items has a wide interval, about 0.2 to either side. A pass is a point
  estimate at or above 0.70 with that interval printed beside it, not proof that the true
  agreement is above 0.70. A fail by a small margin is not proof that it is below.

A failed version 2 is shown as failed and its labels score nothing. A passed version 2 is
still a provisional AI labeller: its labels never enter an expert figure.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict

from evalbench.adapters.prooflayer_judge import quote_in_passage
from evalbench.judge import (
    ADDRESS_CHECK,
    BOOTSTRAP_RESAMPLES,
    KAPPA_MIN,
    MODEL_CALL,
    Judgment,
    agreement_block,
    construction_block,
)
from evalbench.judge_split import DEVELOPMENT, HELD_OUT, JudgeSplit
from evalbench.llm import ChatClient, LLMError
from evalbench.schema import (
    ErrorReason,
    LabelerKind,
    LabelPass,
    SupportItem,
    SupportLabel,
    SupportLabelRecord,
)

JUDGE_PROMPT_VERSION = 2
# FROZEN 2026-11-26, before the held-out half was judged: the prompt below, this model, these
# settings. A run with another model is another judge: it gets its own labeler id, and the
# calibration in docs/evalbench/JUDGE.md does not describe it.
#   model        qwen/qwen3.6-27b, the file LM Studio lists as qwen/qwen3.6-27b@q4_k_m
#                (4-bit, 17.48 GB), context 16384, all layers on the graphics card
#   temperature  0, seed 0 (set in `evalbench.llm.OpenAICompatibleClient`)
#   max tokens   400 for an answer, 1200 for the one retry after a cut-off answer
# WHY this model and not the 9B model of version 1: chosen on development data only. Both
# gave the same label on all 35 development items. On the 24 made-up probes
# (benchmarks/evalbench/judge_probes.py) the 27B model gave the wanted label 24 times, the 9B
# model 23 times. A third model (mistralai/magistral-small-2509, 4-bit) did worse on both.
FROZEN_MODEL = "qwen/qwen3.6-27b"
FROZEN_QUANTISATION = "Q4_K_M"
MAX_TOKENS = 400

# The five questions are the guide's reasons, in the order of the guide's table. The order
# matters: "exactly one reason: the first that applies, top to bottom".
QUESTIONS = ("negation", "background_art", "wrong_entity", "wrong_number", "over_generalised")

# Reason -> label, read off the guide's worked calls (GUIDE.md, "One hard case per reason"):
#   A negation -> unsupported      B background art -> unsupported
#   C wrong number -> partial      D over-generalised -> partial
#   E, F wrong entity -> unsupported
# It also fits the label table: `partial` is "the rest goes further than the quote [D], or is
# less exact [C]"; `unsupported` is "does not back the statement's main point [B, E, F], or
# says the opposite [A]".
LABEL_OF_REASON = {
    ErrorReason.negation: SupportLabel.unsupported,
    ErrorReason.background_art: SupportLabel.unsupported,
    ErrorReason.wrong_entity: SupportLabel.unsupported,
    ErrorReason.wrong_number: SupportLabel.partial,
    ErrorReason.over_generalised: SupportLabel.partial,
}


class JudgeAnswerV2(BaseModel):
    # NOTE: no docstring on purpose. Pydantic would send it to the model as the schema's
    # description, and then editing a comment would change what the model reads.
    #
    # Field order matters: the model writes the two short texts first, so it has to say what
    # it compared before it answers yes or no. There is no `label` field: code derives it.
    # No `maxLength` and no `pattern`: with local Qwen either one silently turns the whole
    # schema off (`evalbench.llm.answer_schema` refuses them).
    model_config = ConfigDict(extra="forbid")

    statement_asserts: str
    not_in_quote: str
    negation: bool
    background_art: bool
    wrong_entity: bool
    wrong_number: bool
    over_generalised: bool


def label_from_answers(answer: JudgeAnswerV2) -> tuple[SupportLabel, ErrorReason | None]:
    """The label and the reason that follow from five yes-or-no answers. Pure code.

    Five times no is `supported`. Otherwise the first yes in the guide's order is the reason,
    and the reason gives the label (`LABEL_OF_REASON`).
    """
    for question in QUESTIONS:
        # getattr(answer, "negation") is the same as answer.negation; the name comes from
        # the tuple so the order of the guide's table is written down in one place only.
        if getattr(answer, question):
            reason = ErrorReason(question)
            return LABEL_OF_REASON[reason], reason
    return SupportLabel.supported, None


# ---------------------------------------------------------------------------------------
# What the model is asked
# ---------------------------------------------------------------------------------------

SYSTEM_INTRO = """\
You check ONE support item against the labelling guide at the end of this message, and you \
answer in JSON. A support item is a STATEMENT, the QUOTE offered as its evidence, and the \
CITED PASSAGE the quote was taken from. A program has already confirmed that the quote is in \
the passage, word for word. You do not choose a label. You answer five yes-or-no questions \
and a program turns your answers into the label.

HOW TO READ THE ITEM. These are the guide's rules and its owner rulings. They are binding.

R1. Start from the STATEMENT, not from the quote. Note what the statement asserts: what it is \
about, every number with its sign and unit, every material, every condition, step or result. \
Then look for each of those in the quote.

R2. Direction. The statement must not say MORE than the quote. It may say LESS. A statement \
that repeats only part of the quote, or leaves out a detail the quote has, is fully backed. \
Never hold it against the statement that the quote or the passage contains more.

R3. The passage supplies the subject. A quote is often a bare value, a range or one entry of \
a list. The sentence around it in the passage tells you what the value belongs to. That is \
allowed and expected: do not ask for the subject inside the quote. But every number, unit, \
material, condition, step and result the statement asserts must be INSIDE THE QUOTE ITSELF. \
Something that is only elsewhere in the passage is not carried by the quote.

R4. Wording may differ. A paraphrase, another word order, a heading such as "Drying \
temperature:" in front of a value, or "from 2 to 5" for "2-5" are all fine. Numbers, signs \
and units may not differ: 12 h is not 10 h, 45 is not -45, mg is not g, mm is not cm, mL is \
not L, wt % is not mol %, and one end of a range is not the range.

R5. A statement that does not say whose teaching it reports is read as "this application \
teaches".

THE FIVE QUESTIONS, in the guide's order. Answer true only when you can point to the words \
that make it true. When in doubt between two questions, the earlier one wins.

negation: does the passage deny, exclude or limit what the statement affirms, or the reverse?
background_art: read the sentences around the quote and ask whose work it is. Does the \
passage give what the quote says as earlier work (another patent document or publication, \
"Patent Document 1 discloses", "conventionally", "in the prior art") or as a comparative \
example, while the statement presents it as this application's own teaching (see R5)?
wrong_entity: is the value or property real but said of a different thing than in the \
passage, or is the thing given a role it does not have? A reagent, a solvent or a starting \
material used to make a product is not thereby a component of the finished product.
wrong_number: does a number, range, sign, unit or bound in the statement differ from the \
quote?
over_generalised: does the statement claim more than the quote: wider scope ("may" becomes \
"is", one example becomes a rule), or an extra condition, step or result that the quote does \
not contain?

YOUR ANSWER. Write `statement_asserts` first: in a few words, what the statement asserts. \
Then `not_in_quote`: what the statement asserts that the quote does not carry or carries \
differently, in a few words, or the single word "nothing". Then the five answers. If \
`not_in_quote` is "nothing", all five answers are false. If it is anything else, at least one \
answer is true.

WORKED EXAMPLES. They are made up for this instruction and are not items you will be given.

Example 1 (the statement says less than the quote: fully backed)
PASSAGE: The slurry was milled for 6 h in a planetary ball mill at 300 rpm.
QUOTE: milled for 6 h in a planetary ball mill at 300 rpm
STATEMENT: Milling for 6 h at 300 rpm
{"statement_asserts": "milling, 6 h, 300 rpm", "not_in_quote": "nothing", "negation": false, \
"background_art": false, "wrong_entity": false, "wrong_number": false, "over_generalised": false}

Example 2 (a bare value: the passage supplies the subject)
PASSAGE: A zeolite catalyst comprising, by weight, 2 to 5% La, 0.5 to 1.5% P and the balance \
HZSM-5.
QUOTE: 0.5 to 1.5% P
STATEMENT: The zeolite catalyst comprises 0.5 to 1.5% by weight of P.
{"statement_asserts": "the catalyst holds 0.5 to 1.5 wt% P", "not_in_quote": "nothing", \
"negation": false, "background_art": false, "wrong_entity": false, "wrong_number": false, \
"over_generalised": false}

Example 3 (an extra condition that is in the passage but not in the quote)
PASSAGE: The gel was aged at 60° C. for 12 h and then washed with ethanol.
QUOTE: aged at 60° C.
STATEMENT: The gel is aged at 60° C. for 12 h.
{"statement_asserts": "ageing at 60° C. for 12 h", "not_in_quote": "the duration of 12 h", \
"negation": false, "background_art": false, "wrong_entity": false, "wrong_number": false, \
"over_generalised": true}

Example 4 (the number is the same, the unit is not)
PASSAGE: The coating had a thickness of 20 μm.
QUOTE: a thickness of 20 μm
STATEMENT: Coating thickness: 20 mm
{"statement_asserts": "coating thickness 20 mm", "not_in_quote": "mm; the quote says μm", \
"negation": false, "background_art": false, "wrong_entity": false, "wrong_number": true, \
"over_generalised": false}

Example 5 (the value is real but belongs to another thing)
PASSAGE: The cathode sheet was dried at 120° C. and the separator was dried at 60° C.
QUOTE: the separator was dried at 60° C.
STATEMENT: The cathode sheet is dried at 60° C.
{"statement_asserts": "cathode sheet dried at 60° C.", "not_in_quote": "60° C. belongs to \
the separator", "negation": false, "background_art": false, "wrong_entity": true, \
"wrong_number": false, "over_generalised": false}

Example 6 (the passage says the opposite)
PASSAGE: The binder is free of fluorine.
QUOTE: The binder is free of fluorine.
STATEMENT: The binder contains fluorine.
{"statement_asserts": "binder contains fluorine", "not_in_quote": "the quote says free of \
fluorine", "negation": true, "background_art": false, "wrong_entity": false, \
"wrong_number": false, "over_generalised": false}

Example 7 (earlier work presented as this application's teaching)
PASSAGE: In the conventional process of Patent Document 1, sintering is carried out at \
1,500° C., which wastes energy.
QUOTE: sintering is carried out at 1,500° C.
STATEMENT: Sintering is carried out at 1,500° C.
{"statement_asserts": "sintering at 1,500° C.", "not_in_quote": "the quote is about the \
conventional process", "negation": false, "background_art": true, "wrong_entity": false, \
"wrong_number": false, "over_generalised": false}

===== LABELLING GUIDE =====
"""


def build_messages(item: SupportItem, guide_text: str) -> tuple[str, str]:
    """(system text, user text). The system text is the same for every item on purpose: the
    server keeps it in its cache, so only the short item text is read each time."""
    system = SYSTEM_INTRO + guide_text.strip() + "\n===== END OF GUIDE ====="
    user = (
        "Support item to check.\n\n"
        f"CITED PASSAGE ({item.passage_id}):\n{item.passage_text}\n\n"
        f"QUOTE:\n{item.quote}\n\n"
        f"STATEMENT:\n{item.statement}\n\n"
        "Answer the five questions about this statement and this quote."
    )
    return system, user


# Added to the user text when the first answer contradicts itself (see `judge_item_v2`).
SETTLE_IT = (
    '\n\nYou answered this item once already. Under `not_in_quote` you wrote: "{gap}" and '
    "then you answered false five times. Both cannot be right. Settle it: if the statement "
    "really asserts something the quote does not carry, or carries differently, answer true "
    'to the question it belongs to. If it does not, write "nothing".'
)


def names_a_gap(answer: JudgeAnswerV2) -> bool:
    """True unless `not_in_quote` is some way of writing "nothing"."""
    # Lower case, and everything that is not a letter becomes a space: "Nothing." -> "nothing".
    words = re.sub(r"[^a-z]+", " ", answer.not_in_quote.lower()).split()
    return bool(words) and words[0] not in ("nothing", "none")


def contradicts_itself(answer: JudgeAnswerV2) -> bool:
    """A gap is named, and yet all five questions are answered no."""
    return names_a_gap(answer) and not any(getattr(answer, q) for q in QUESTIONS)


def _ask(client: ChatClient, system: str, user: str, max_tokens: int) -> JudgeAnswerV2:
    try:
        return client.complete(system, user, JudgeAnswerV2, max_tokens)
    except LLMError:
        # One more try with room to finish: the usual cause is an answer cut off mid-sentence.
        return client.complete(system, user, JudgeAnswerV2, max_tokens * 3)


def judge_item_v2(
    item: SupportItem, guide_text: str, client: ChatClient, *, max_tokens: int = MAX_TOKENS
) -> Judgment:
    """Judge one item. Raises `LLMError` when the model gives nothing usable twice."""
    if item.passage_text is None:
        return Judgment(
            item.item_id,
            SupportLabel.invalid_citation,
            ErrorReason.quote_not_in_passage,
            "address check: there is no passage at the cited address; the model was not asked",
            ADDRESS_CHECK,
        )
    if not quote_in_passage(item.quote, item.passage_text):
        return Judgment(
            item.item_id,
            SupportLabel.invalid_citation,
            ErrorReason.quote_not_in_passage,
            "address check: the quote is not in the cited passage; the model was not asked",
            ADDRESS_CHECK,
        )
    system, user = build_messages(item, guide_text)
    answer = _ask(client, system, user, max_tokens)
    asked_again = False
    if contradicts_itself(answer):
        # The model named something the quote does not carry and then said no five times.
        # Taken at its word that would be `supported` for a statement it has just faulted.
        # So it is shown its own words and asked to settle it, once.
        answer = _ask(client, system, user + SETTLE_IT.format(gap=answer.not_in_quote), max_tokens)
        asked_again = True
    label, reason = label_from_answers(answer)
    said_yes = [q for q in QUESTIONS if getattr(answer, q)]
    note = (
        f"asserts: {answer.statement_asserts.strip()} | not in quote: "
        f"{answer.not_in_quote.strip()} | yes to: {', '.join(said_yes) or 'none'}"
    )
    if asked_again:
        note += " | asked a second time: the first answer named a gap and said no five times"
    if contradicts_itself(answer):
        # Still a named gap and five noes. The stricter reading is taken: a gap means the
        # quote backs only part of the statement. The reason is `other` because the model
        # would not say which of the five it is; the note carries its words.
        label, reason = SupportLabel.partial, ErrorReason.other
        note += " | it named a gap twice and said no five times: taken as partial"
    return Judgment(item.item_id, label, reason, note, MODEL_CALL)


def to_record_v2(
    judgment: Judgment,
    *,
    labeler_id: str,
    guide_version: str,
    now: datetime | None = None,
) -> SupportLabelRecord:
    """A judgment as a label record. `labeler_kind` is always `ai`: provisional, never expert."""
    return SupportLabelRecord(
        record_id=f"judge-p{JUDGE_PROMPT_VERSION}-{judgment.item_id}",
        labeler_id=labeler_id,
        labeler_kind=LabelerKind.ai,
        label_pass=LabelPass.first,
        guide_version=guide_version,
        created_at=now or datetime.now(UTC),
        note=judgment.note,
        item_id=judgment.item_id,
        label=judgment.label,
        reason=judgment.reason,
    )


def judge_labeler_id_v2(model: str) -> str:
    """An id with no spaces that names the model and the prompt version."""
    return f"judge-{re.sub(r'[^A-Za-z0-9.]+', '-', model).strip('-')}-prompt{JUDGE_PROMPT_VERSION}"


def run_judge_v2(
    items: Sequence[SupportItem],
    guide_text: str,
    client: ChatClient,
    *,
    guide_version: str,
    done: Sequence[str] = (),
    on_record: Callable[[SupportLabelRecord], None],
    on_failure: Callable[[str, str], None] = lambda item_id, why: None,
    workers: int = 1,
) -> int:
    """Judge every item not in `done`; hand each record to `on_record` as soon as it exists.

    The same shape as version 1's `run_judge`, so a stopped run loses nothing and can be
    started again. Returns how many were judged.
    """
    from concurrent.futures import ThreadPoolExecutor

    todo = [i for i in items if i.item_id not in set(done)]
    labeler_id = judge_labeler_id_v2(client.model)

    def one(item: SupportItem) -> SupportLabelRecord | None:
        try:
            judgment = judge_item_v2(item, guide_text, client)
        except LLMError as e:
            on_failure(item.item_id, str(e))
            return None
        return to_record_v2(judgment, labeler_id=labeler_id, guide_version=guide_version)

    judged = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for record in pool.map(one, todo):
            if record is not None:
                on_record(record)
                judged += 1
    return judged


# ---------------------------------------------------------------------------------------
# Calibration of version 2: the held-out half decides, the development half is only shown
# ---------------------------------------------------------------------------------------

STANDING = {
    HELD_OUT: "held out: not used to shape the judge; this half decides the verdict",
    DEVELOPMENT: "tuned on, not evidence: the judge was shaped on these items",
}


def verdict_v2(kappa_held_out: float | None, kappa_held_out_not_ai_led: float | None) -> dict:
    """Apply the pass rule written at the top of this file."""
    c1_all = kappa_held_out is not None and kappa_held_out >= KAPPA_MIN
    c1_alone = kappa_held_out_not_ai_led is not None and kappa_held_out_not_ai_led >= KAPPA_MIN
    return {
        "verdict": "PASS" if c1_all and c1_alone else "FAIL",
        "kappa_min": KAPPA_MIN,
        "c1_held_out_all": c1_all,
        "c1_held_out_not_ai_led": c1_alone,
        "c2_gap_to_retest": "not measurable",
        "rule_fixed": (
            "2026-11-26, after the split by document and before the held-out half was judged "
            "(src/evalbench/judge_v2.py)"
        ),
    }


def calibrate_v2(
    items: Sequence[SupportItem],
    judge_records: Sequence[SupportLabelRecord],
    expert_gold: Mapping[str, str],
    split: JudgeSplit,
    *,
    ai_led: Sequence[str],
    clean: Sequence[str],
    planted: Sequence[str],
) -> dict:
    """Everything the report says about version 2. Pure: reads no file and calls no model."""
    judge = {r.item_id: r.label.value for r in judge_records}
    led = set(ai_led)
    kind = {i.item_id: i.origin.kind for i in items}
    doc_of = {i.item_id: i.doc_id for i in items}
    halves = {}
    for side in (HELD_OUT, DEVELOPMENT):
        mine = [i.item_id for i in items if split.side_of_doc(doc_of[i.item_id]) == side]
        labelled = [i for i in mine if i in expert_gold]
        halves[side] = {
            "standing": STANDING[side],
            "groups": {
                "all": agreement_block(labelled, expert_gold, judge),
                "not_ai_led": agreement_block(
                    [i for i in labelled if i not in led], expert_gold, judge
                ),
                "system_outputs_only": agreement_block(
                    [i for i in labelled if kind[i] == "system_output"], expert_gold, judge
                ),
            },
            "constructed": construction_block(
                [i for i in clean if i in set(mine)], [i for i in planted if i in set(mine)], judge
            ),
        }
    counts: dict[str, int] = {}
    for label in judge.values():
        counts[label] = counts.get(label, 0) + 1
    held = halves[HELD_OUT]["groups"]
    return {
        "status": "calibrated",
        "provisional": True,
        "measured_against": "expert (limits in docs/evalbench/LABEL-LOG.md)",
        "prompt_version": JUDGE_PROMPT_VERSION,
        "labeler_ids": sorted({r.labeler_id for r in judge_records}),
        "items_total": len(items),
        "items_judged": len(judge),
        "decided_by_address_check": sum(
            1 for r in judge_records if r.note.startswith("address check:")
        ),
        "judge_label_counts": dict(sorted(counts.items())),
        "kappa_interval_method": (
            f"percentile bootstrap, {BOOTSTRAP_RESAMPLES} resamples of the items, fixed seed"
        ),
        "halves": halves,
        **verdict_v2(held["all"]["kappa"], held["not_ai_led"]["kappa"]),
    }
