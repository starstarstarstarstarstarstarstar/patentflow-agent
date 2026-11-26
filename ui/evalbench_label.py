"""EvalBench labelling page (Streamlit).

    EVALBENCH_LABELER_ID=expert-1 .venv/bin/streamlit run ui/evalbench_label.py -- --dataset datasets/patent-chem-v1

For a demo or a test, copy the dataset folder somewhere temporary and point `--dataset` at the
copy, so that no practice judgment lands in the real `labels/` folder.

This file only draws and listens for keys. Every rule (what may be shown, what is saved, where
to resume, what is due for a retest) lives in `evalbench.labelling`, which has tests.

How a Streamlit page works, in two sentences: the whole script runs again from the top after
every key or click. Anything that must survive from one run to the next lives in
`st.session_state`; everything else is worked out again from the label file.
"""

from __future__ import annotations

import argparse
import html
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import streamlit as st

from evalbench import labelling as lab
from evalbench.labels import target_of
from evalbench.schema import LabelPass, RelevanceLabelRecord, SupportLabel, SupportLabelRecord

DEFAULT_DATASET = Path(__file__).resolve().parents[1] / "datasets" / "patent-chem-v1"
PASSES = {
    "First pass": LabelPass.first,
    "Retest": LabelPass.retest,
    "Adjudication": LabelPass.adjudication,
}
# A recheck is a second look at listed items on the same day. Its records are first-pass
# records that replace the earlier ones, so it is a choice of its own beside the three passes.
RECHECK = "Recheck"
LABEL_HELP = {
    "supported": "the quote is in the passage and backs the whole statement",
    "partial": "the quote is there and backs part of the statement",
    "unsupported": "the quote is there but does not back the statement",
    "invalid_citation": "the quote is not at the cited address",
}
GRADE_HELP = {0: "not on the topic", 1: "on topic only", 2: "discloses what was asked"}


def dataset_folder() -> Path:
    # Everything after "--" on the streamlit command line arrives in sys.argv.
    # parse_known_args ignores arguments it does not know (a test runner adds its own).
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=os.environ.get("EVALBENCH_DATASET"))
    args, _ = parser.parse_known_args(sys.argv[1:])
    return Path(args.dataset) if args.dataset else DEFAULT_DATASET


@st.cache_resource(show_spinner=False)
def support_deck(folder: str) -> lab.SupportDeck:
    # cache_resource: read the 200 items once, not on every keypress.
    return lab.load_support_deck(folder)


@st.cache_resource(show_spinner="Reading the pooled documents...")
def relevance_deck(folder: str) -> lab.RelevanceDeck:
    return lab.load_relevance_deck(folder)


def now() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------------------
# What happens when a key is pressed. Streamlit runs these BEFORE it redraws the page.
# --------------------------------------------------------------------------------------


def commit(session, target, answer, label_pass, reason=None, recheck=False) -> None:
    ss = st.session_state
    correcting = ss.get("correcting")
    try:
        if recheck and not correcting:
            # The session looks up the labeller's current record itself and names it in the
            # new one. The page never holds the earlier answer.
            record = session.recheck(target, answer, reason=reason, note=ss.get("note", ""))
        else:
            record = session.record(
                target,
                answer,
                label_pass=label_pass,
                reason=reason,
                note=ss.get("note", ""),
                supersedes=correcting["record_id"] if correcting else None,
                # Undoing a recheck answer: the replacement keeps the recheck mark.
                recheck=bool(correcting and correcting["recheck"]),
            )
    except lab.LabellingError as e:
        ss["error"] = str(e)
        return
    ss["flash"] = f"Saved: {lab.describe_answer(record)}" + (
        " (replaces your earlier answer)" if correcting else ""
    )
    ss["pending"] = None
    ss["correcting"] = None
    ss["note"] = ""


def choose_label(session, target, label, label_pass, recheck=False) -> None:
    if label is SupportLabel.supported:
        commit(session, target, label, label_pass, recheck=recheck)
    else:
        # Not saved yet: a non-supported label is only complete with its reason.
        st.session_state["pending"] = {"target": target, "label": label}


def choose_reason(session, target, reason, label_pass, recheck=False) -> None:
    pending = st.session_state.get("pending")
    if pending and pending["target"] == target:
        commit(session, target, pending["label"], label_pass, reason, recheck)


def back() -> None:
    st.session_state["pending"] = None
    st.session_state["correcting"] = None


def undo(records, labeler_id, recheck_only=False) -> None:
    last = lab.last_undoable(records, labeler_id, recheck_only=recheck_only)
    if last is None:
        st.session_state["error"] = "Nothing to undo."
        return
    st.session_state["pending"] = None
    st.session_state["correcting"] = {
        "record_id": last.record_id,
        "target": target_of(last),
        "label_pass": last.label_pass,
        "was": lab.describe_answer(last),
        "recheck": lab.is_recheck(last),
    }


# --------------------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------------------

CSS = """
<style>
.eb-box {border: 1px solid #8884; border-radius: 6px; padding: 0.7rem 0.9rem; margin-bottom: 0.6rem;
         font-size: 1.05rem; line-height: 1.55;}
.eb-box mark {background: #ffe066; color: #111; padding: 0 2px;}
.eb-none {border: 2px dashed #c62828; border-radius: 6px; padding: 1rem; font-weight: 600;}
.eb-label {font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.05em; opacity: 0.7;}
.eb-pno {opacity: 0.6; font-size: 0.85rem; margin-right: 0.4rem;}
</style>
"""


def box(title: str, inner_html: str) -> None:
    st.markdown(
        f'<div class="eb-label">{title}</div><div class="eb-box">{inner_html}</div>',
        unsafe_allow_html=True,
    )


def draw_support(view: lab.SupportView) -> None:
    left, right = st.columns([2, 3])
    with left:
        box("Statement", lab.parts_to_html([(view.statement, False)]))
        box("Quote offered as evidence", lab.parts_to_html([(view.quote, False)]))
    with right:
        if view.passage_parts is None:
            st.markdown(
                '<div class="eb-label">Cited passage</div>'
                '<div class="eb-none">Nothing exists at the cited address: there is no passage '
                "to show.</div>",
                unsafe_allow_html=True,
            )
        else:
            box("Cited passage", lab.parts_to_html(view.passage_parts))
            if not view.quote_found:
                st.caption(
                    "No character-for-character match of the quote in this passage, so nothing "
                    "is highlighted. Compare by eye: spacing or punctuation may differ."
                )


def draw_question(view: lab.RelevanceView) -> None:
    box("Question", lab.parts_to_html([(view.question, False)]))


def draw_document(view: lab.RelevanceView) -> None:
    st.markdown(f"**{view.title or '(no title)'}** · {view.doc_id}")
    body = "".join(
        f'<p><span class="eb-pno">{html.escape(number)}</span>{html.escape(text)}</p>'
        for number, text in view.passages
    )
    # A fixed height gives the document its own scroll bar, so the keys stay in sight.
    with st.container(height=520):
        st.markdown(body, unsafe_allow_html=True)


def support_keys(session, task, label_pass, n, recheck=False) -> None:
    pending = st.session_state.get("pending")
    if pending and pending["target"] == task.target:
        label = pending["label"].value
        st.markdown(f"**You chose `{label}`. Now the reason (one key):**")
        # Two rows of four: in one row of eight the names were cut off ("wrong_nu...").
        slots = [*st.columns(4), *st.columns(4)]
        # Only the reasons that belong to the chosen label can be pressed. The others stay
        # on screen, greyed out, so every key keeps its place. (The session refuses a pair
        # that does not fit as well: this is the first of two locks, not the only one.)
        fitting = lab.reasons_for(pending["label"])
        for slot, (key, reason) in zip(slots, lab.REASON_KEYS.items()):
            slot.button(
                reason.value,
                key=f"reason-{reason.value}-{n}",
                shortcut=key if reason in fitting else None,
                on_click=choose_reason,
                args=(session, task.target, reason, label_pass, recheck),
                width="stretch",
                disabled=reason not in fitting,
            )
        slots[-1].button(
            "back", key=f"back-{n}", shortcut=lab.BACK_KEY, on_click=back, width="stretch"
        )
        st.caption(
            "`other` needs a note: type it in the note box first. Greyed-out reasons do not "
            "belong to this label: `invalid_citation` goes with `quote_not_in_passage` and "
            "the other way round."
        )
        return
    cols = st.columns(len(lab.SUPPORT_KEYS))
    for col, (key, label) in zip(cols, lab.SUPPORT_KEYS.items()):
        col.button(
            label.value,
            key=f"label-{label.value}-{n}",
            shortcut=key,
            help=LABEL_HELP[label.value],
            on_click=choose_label,
            args=(session, task.target, label, label_pass, recheck),
            type="primary" if label is SupportLabel.supported else "secondary",
        )


def relevance_keys(session, task, label_pass, n) -> None:
    cols = st.columns(len(lab.GRADE_KEYS))
    for col, (key, grade) in zip(cols, lab.GRADE_KEYS.items()):
        col.button(
            f"{grade}: {GRADE_HELP[grade]}",
            key=f"grade-{grade}-{n}",
            shortcut=key,
            on_click=commit,
            args=(session, task.target, grade, label_pass),
        )


def main() -> None:
    st.set_page_config(page_title="EvalBench labelling", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    ss = st.session_state
    folder = dataset_folder()

    try:
        session = lab.open_session(folder, os.environ, now)
    except (lab.LabellingError, OSError, ValueError) as e:
        st.error(str(e))
        st.stop()

    st.sidebar.title("EvalBench labelling")
    # Buttons, not radio buttons: a radio button is an <input>, and while an input has the
    # focus the browser treats a pressed letter as typing, so the answer keys would do nothing
    # until the labeller clicked somewhere else (DEBUGGING-NOTES.md, labelling page).
    # A second click on the chosen button un-chooses it and gives None: fall back to the first.
    kind = st.sidebar.segmented_control("Task", ["Support", "Relevance"], default="Support")
    kind = kind or "Support"
    pass_name = st.sidebar.segmented_control("Pass", [*PASSES, RECHECK], default="First pass")
    pass_name = pass_name or "First pass"
    rechecking = pass_name == RECHECK
    st.sidebar.caption(
        f"Labeller: `{session.labeler_id}`  \nGuide version: `{session.guide_version}`  \n"
        f"Dataset folder: `{folder}`"
    )

    if not session.gate.allowed:
        # Print why, and show no item: reading the items before the guide is final would
        # spoil the first impression the labels are supposed to record.
        st.error(session.gate.message)
        st.stop()
    if session.gate.message:
        st.warning(session.gate.message)

    task_kind = kind.lower()
    if rechecking and task_kind != "support":
        st.info("A recheck is for support items only. Choose the task Support.")
        st.stop()
    if task_kind == "support":
        deck = support_deck(str(folder))
        model = SupportLabelRecord
    else:
        deck = relevance_deck(str(folder))
        model = RelevanceLabelRecord
        if not deck.order:
            st.warning("Relevance mode has nothing to grade yet.")
            st.info("  \n".join(deck.problems))  # two spaces + newline = a line break
            st.stop()
        if deck.problems:
            # Folded away in the side bar: one box per question pushed the document off screen.
            with st.sidebar.expander(f"{len(deck.problems)} question(s) not shown"):
                st.write("  \n".join(deck.problems))

    order = deck.targets()
    records = lab.load_records(lab.labels_path(folder, task_kind), model)
    done = lab.first_pass_done(records)
    batch = deck.batch_size if task_kind == "support" else len(order)
    prog = lab.progress(order, done, batch)
    st.sidebar.progress(prog.done / prog.total if prog.total else 0.0)
    if task_kind == "support":
        st.sidebar.markdown(f"**{prog.text()}**")
    else:
        st.sidebar.markdown(f"**{prog.done} of {prog.total} graded**")
    st.sidebar.button(
        "Undo last",
        key="undo",
        shortcut=lab.UNDO_KEY,
        on_click=undo,
        args=(records, session.labeler_id, rechecking),
        help="Shows your last item again. The new answer is saved as a correction; nothing is deleted.",
    )

    if ss.get("flash"):
        st.success(ss.pop("flash"))
    if ss.get("error"):
        st.error(ss.pop("error"))

    # ---- which item is on screen -------------------------------------------------------
    correcting = ss.get("correcting")
    if correcting and correcting["target"][0] != task_kind:
        correcting = ss["correcting"] = None
    label_pass = LabelPass.first if rechecking else PASSES[pass_name]
    adjudicating = None
    recheck_list = lab.load_recheck_list(folder, deck) if task_kind == "support" else ()
    if correcting:
        target, label_pass = correcting["target"], correcting["label_pass"]
        position, total = order.index(target) + 1, len(order)
        if correcting["recheck"] and target in recheck_list:
            # Count in the recheck list, as the screen did when the answer was given.
            position, total = recheck_list.index(target) + 1, len(recheck_list)
        st.warning(
            f"Correcting your last answer (it was: {correcting['was']}). The new answer replaces "
            "it; the old line stays in the file."
        )
        st.button("Keep the old answer", shortcut=lab.BACK_KEY, on_click=back, key="keep")
    elif rechecking:
        if not recheck_list:
            st.info("This dataset has no recheck list: there is nothing to look at again.")
            st.stop()
        queue = lab.recheck_queue(recheck_list, records, session.labeler_id)
        if not queue.pending:
            st.success(f"Recheck complete ({queue.done} of {queue.total}).")
            st.stop()
        target, total = queue.pending[0], queue.total
        position = queue.position(target)
        if lab.own_first(records, target, session.labeler_id) is None:
            # Only said, never guessed around: a recheck needs an answer of yours to replace.
            st.info(
                f"Item {position} of {total} on the recheck list has no first-pass label by "
                f"`{session.labeler_id}`, so there is nothing to look at again."
            )
            st.stop()
    elif label_pass is LabelPass.first:
        index = lab.next_unlabelled(order, done)
        if index is None:
            st.success(f"Every item has a first-pass label ({prog.total} of {prog.total}).")
            st.stop()
        target, position, total = order[index], index + 1, len(order)
        if task_kind == "support" and prog.batch_done == prog.batch_size and index >= batch:
            st.info(f"Batch 1 is complete ({batch} of {batch}). You can stop here.")
    elif label_pass is LabelPass.retest:
        queue = lab.retest_queue(order, records, now())
        st.caption(
            f"Retest: one item in five comes back, at least 7 days after its first label. "
            f"Done {queue.done} · ready now {len(queue.due)} · waiting {queue.waiting}"
            + (f" (next on {queue.next_due_at.date().isoformat()})" if queue.next_due_at else "")
        )
        if not queue.due:
            st.info("Nothing is ready for a retest right now.")
            st.stop()
        target, position, total = queue.due[0], 1, len(queue.due)
    else:
        open_disputes = lab.disputed(order, records)
        if not open_disputes:
            st.info("No disagreement between a first pass and a retest is waiting.")
            st.stop()
        adjudicating = open_disputes[0]
        target, position, total = adjudicating.target, 1, len(open_disputes)

    # ---- draw it -----------------------------------------------------------------------
    st.caption(f"{pass_name if not correcting else 'Correction'} · item {position} of {total}")
    if rechecking:
        st.caption(lab.RECHECK_REMINDER)
    n = f"{task_kind}-{'recheck' if rechecking else label_pass.value}-{position}"
    if task_kind == "support":
        task = lab.Task(target, lab.support_view(deck.items[target[1]], position, total))
        draw_support(task.view)
    else:
        question, doc = deck.questions[target[1]], deck.docs[target[2]]
        task = lab.Task(target, lab.relevance_view(question, doc, position, total))
        draw_question(task.view)

    if adjudicating:
        st.markdown(
            "**Your two answers disagree.** Decide the final one and say why in the note.  \n"
            f"First pass: {lab.describe_answer(adjudicating.first)}  \n"
            f"Retest: {lab.describe_answer(adjudicating.retest)}"
        )

    if task_kind == "support":
        support_keys(session, task, label_pass, n, recheck=rechecking)
    else:
        relevance_keys(session, task, label_pass, n)
    st.text_input(
        "Note" + (" (required for an adjudication)" if adjudicating else " (optional)"),
        key="note",
        help="Type, press Enter, then press Tab or click outside the box before using a key.",
    )
    if task_kind == "relevance":
        # The document comes last: it is long, and the keys above it must stay in sight.
        draw_document(task.view)


main()
