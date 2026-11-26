"""`evalbench report`: one self-contained HTML page from result files.

The page is built from the JSON a run wrote, never from the dataset: whatever it shows can be
traced to a field of a result file. It loads nothing from the network (no font, no script,
no image), so it opens the same on a laptop with no connection and can be archived as is.

Rules the page keeps, each one there to stop a reader taking away a false statement:

1. The sections come in a fixed order, and the expert-verified section comes before any
   number that is not expert-verified.
2. A value that does not exist is written out in WORDS ("awaiting expert labels",
   "undefined: nothing to measure", "not measured"). It is never printed as 0, a dash or a
   blank, because each of those reads as a measurement.
3. Scores against AI-written labels sit in their own box, titled PROVISIONAL, after the
   expert sections. Recorded runs sit in another. Neither is ever merged into a headline.
4. A recorded run made with the mock model shows no score at all.
5. No expert figure stands alone. Right above the expert scores the page prints what the
   checker does on planted faults (known by construction, no human label), how the labeller
   did on the same planted faults, how many labels were AI-led, and one sentence of limits.
   A result that does not carry those gets no expert figure at all: the cells say so in words.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape

from evalbench.compare import how_it_was_read, show_difference, show_side
from evalbench.compare import name_of as compare_name
from evalbench.recorded import compare_identity, identity_of
from evalbench.runner import AWAITING

UNDEFINED = "undefined: nothing to measure"
NOT_MEASURED = "not measured"
MOCK_HIDDEN = "not shown: mock model"
WITHHELD = "not shown: nothing recorded to read beside it"
SMALL_SAMPLE = 30  # under this many items an interval is too wide to read the point value alone

CSS = """
:root { --bg:#fbfaf7; --panel:#ffffff; --ink:#1c2430; --muted:#5b6675; --line:#d9dde3;
  --accent:#1f5f8b; --warn-bg:#fff4d6; --warn-line:#b7791f; --warn-ink:#6b4500;
  --stale-bg:#fde8e6; --stale-line:#b3261e; --none:#6b5b00; --none-bg:#f6f1dc; --hit:#e3f1e7; }
@media (prefers-color-scheme: dark) { :root { --bg:#14181d; --panel:#1b2128; --ink:#e6e9ed;
  --muted:#9aa5b3; --line:#323a45; --accent:#7fb8e0; --warn-bg:#3a2f12; --warn-line:#d9a441;
  --warn-ink:#f1d9a0; --stale-bg:#3d1c19; --stale-line:#f0857c; --none:#e6d48a;
  --none-bg:#2f2b17; --hit:#1d3326; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
  font:16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1040px; margin: 0 auto; padding: 24px 16px 64px; }
h1 { font-size: 1.7rem; margin: 0 0 4px; }
h2 { font-size: 1.25rem; margin: 0 0 12px; letter-spacing: .01em; }
h3 { font-size: 1rem; margin: 22px 0 8px; }
p, li { max-width: 78ch; }
.sub { color: var(--muted); margin: 0 0 18px; }
section { background: var(--panel); border:1px solid var(--line); border-radius:10px;
  padding: 20px; margin: 18px 0; }
section > .tag { display:inline-block; font-size:.72rem; font-weight:700; letter-spacing:.08em;
  text-transform:uppercase; color:var(--accent); margin-bottom:6px; }
.scroll { overflow-x:auto; }
table { border-collapse: collapse; width:100%; font-size:.92rem; margin: 6px 0 4px; }
th, td { text-align:left; padding:6px 10px; border-bottom:1px solid var(--line);
  vertical-align: top; }
th { color: var(--muted); font-weight:600; font-size:.8rem; }
td.num, th.num { text-align:right; font-variant-numeric: tabular-nums; }
td.diag { background: var(--hit); font-weight:600; }
.none { color: var(--none); background: var(--none-bg); border-radius:4px; padding:1px 6px;
  font-size:.86rem; display:inline-block; }
.muted { color: var(--muted); font-size:.88rem; }
.flag { display:inline-block; border:1px solid var(--warn-line); color:var(--warn-ink);
  background:var(--warn-bg); border-radius:4px; padding:0 6px; font-size:.8rem; font-weight:600; }
.note { border-left:4px solid var(--warn-line); background:var(--warn-bg); color:var(--warn-ink);
  padding:10px 14px; border-radius:4px; margin:10px 0; }
.stale { border-left:4px solid var(--stale-line); background:var(--stale-bg);
  padding:10px 14px; border-radius:4px; margin:10px 0; font-weight:600; }
section.provisional { border:2px dashed var(--warn-line); background:
  repeating-linear-gradient(135deg, var(--panel) 0 14px, var(--warn-bg) 14px 16px); }
section.provisional h2 { color: var(--warn-ink); }
section.provisional table { background: var(--panel); }
section.recorded { border-left: 6px solid var(--accent); }
dl.facts { display:grid; grid-template-columns:max-content minmax(0, 1fr); gap:4px 16px; margin:0;
  font-size:.92rem; }
dl.facts dt { color: var(--muted); } dl.facts dd { margin:0; overflow-wrap:anywhere; }
details { margin: 8px 0; } summary { cursor:pointer; color: var(--accent); }
code { font-size:.86rem; overflow-wrap:anywhere; }
h1, h2, h3, p, li { overflow-wrap: anywhere; }
.beside { border:2px solid var(--accent); border-radius:8px; padding:4px 16px 12px;
  margin:14px 0 18px; }
.beside h3 { margin-top: 14px; }
.nw { white-space:nowrap; }
.reading { font-weight:600; white-space:nowrap; }
.reading.outside { color: var(--accent); }
.reading.inside, .reading.unknown { color: var(--muted); }
section.comparison h4 { margin: 1.1rem 0 .3rem; font-size:.95rem; }
.banner { border:2px solid var(--stale-line); background:var(--stale-bg); border-radius:8px;
  padding:12px 16px; font-weight:700; margin: 0 0 12px; }
@media (max-width: 640px) { dl.facts { grid-template-columns: minmax(0, 1fr); gap:0; }
  dl.facts dd { margin-bottom:8px; } section { padding:14px; } }
"""


# ---------------------------------------------------------------------------------------
# Small pieces: every value on the page goes through one of these
# ---------------------------------------------------------------------------------------


def words(text: str) -> str:
    """A value that does not exist, written out. Styled so it cannot be read as a number."""
    return f'<span class="none">{escape(text)}</span>'


def pct(value: float | None, missing: str) -> str:
    """0.8333 -> '83.3%'. None -> the words in `missing`, never '0%'."""
    return words(missing) if value is None else f"{100 * value:.1f}%"


def interval(pair: Sequence[float] | None, missing: str) -> str:
    return words(missing) if pair is None else f"{100 * pair[0]:.1f}% to {100 * pair[1]:.1f}%"


def with_interval(value: float | None, pair: Sequence[float] | None) -> str:
    """'66.7% (20.8% to 93.9%)' in one cell; an undefined score is said once, in words."""
    if value is None or pair is None:
        return words(UNDEFINED)
    return f'{pct(value, UNDEFINED)} <span class="muted">({interval(pair, UNDEFINED)})</span>'


def count(value: int | float | None, missing: str = NOT_MEASURED) -> str:
    """A count with thousands separators. A mean of counts keeps one decimal only if it has one."""
    if value is None:
        return words(missing)
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.1f}"
    return f"{int(value):,}"


def table(head: Sequence[str], rows: Sequence[Sequence[str]], numeric: Sequence[int] = ()) -> str:
    """An HTML table. `rows` hold ready HTML; `numeric` lists the right-aligned columns."""

    def cls(i: int) -> str:
        return ' class="num"' if i in numeric else ""

    out = ['<div class="scroll"><table><thead><tr>']
    out += [f"<th{cls(i)}>{escape(h)}</th>" for i, h in enumerate(head)]
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>" + "".join(f"<td{cls(i)}>{c}</td>" for i, c in enumerate(row)) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def facts(pairs: Sequence[tuple[str, str]]) -> str:
    inner = "".join(f"<dt>{escape(k)}</dt><dd>{v}</dd>" for k, v in pairs)
    return f'<dl class="facts">{inner}</dl>'


def nice(label: str) -> str:
    return escape(label.replace("_", " "))


def flatten(node: object, prefix: str = "") -> list[tuple[str, str]]:
    """A nested manifest as flat 'a.b.c' rows, so every recorded fact is on the page."""
    if isinstance(node, Mapping):
        rows: list[tuple[str, str]] = []
        for key, value in node.items():
            rows += flatten(value, f"{prefix}.{key}" if prefix else str(key))
        return rows
    shown = words("not recorded") if node is None else f"<code>{escape(str(node))}</code>"
    return [(prefix, shown)]


# ---------------------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------------------


def section_about(result: Mapping | None) -> str:
    out = [
        '<section id="about"><span class="tag">Read this first</span>',
        "<h2>What this is, and what it is not</h2><ul>",
        "<li>It reports how one system's citation checks and document rankings compare with the "
        "judgments of one expert labeller, on one frozen set of public patent applications.</li>",
        "<li>The labels are <strong>information judgments</strong>: does this quote support this "
        "statement, does this document disclose what was asked. They are the labeller's own "
        "judgments. They are not patentability decisions and not determinations of any patent "
        "office.</li>",
        "<li><strong>Pooled recall is not exhaustive recall.</strong> It counts relevant documents "
        "among those somebody put in front of the expert. A relevant document nobody nominated is "
        "invisible to it. A document nobody judged is unknown, never a miss.</li>",
        "<li>A value that does not exist is written in words. Nothing on this page is a zero "
        "unless something was measured and came out as zero.</li>",
        "<li>Only the section titled EXPERT-VERIFIED holds figures measured against an expert's "
        "labels, and it prints them only together with what is known about those labels. The "
        "PROVISIONAL and RECORDED sections are kept apart on purpose and are never merged into "
        "it.</li></ul>",
    ]
    if result is None:
        out.append(
            '<p class="note">No reproducible result file was given, so the expert, retrieval '
            "and provisional sections below have nothing to show.</p></section>"
        )
        return "".join(out)
    ds, code, items = result["dataset"], result["code"], result["items"]["support"]
    commit = code.get("git_commit")
    commit_text = f"<code>{escape(commit[:12])}</code>" if commit else words("not recorded")
    if code.get("git_dirty"):
        commit_text += ' <span class="flag">uncommitted changes when this ran</span>'
    adapter = ", ".join(f"{escape(str(k))}: {escape(str(v))}" for k, v in result["adapter"].items())
    out.append("<h3>What was run</h3>")
    out.append(
        facts(
            [
                ("Dataset", f"{escape(ds['name'])} version {escape(ds['version'])}"),
                ("Labelling guide", escape(ds["guide_version"])),
                ("Result written", escape(result["created_at"])),
                ("Tier", "reproducible: no model, no key, no GPU"),
                ("Code", commit_text),
                ("System under test", adapter),
            ]
        )
    )
    out.append("<h3>Support items, by how far their labelling has got</h3>")
    statuses = list(items["by_label_status"])
    rows = [
        [nice(kind)] + [count(row[s]) for s in statuses] + [count(sum(row.values()))]
        for kind, row in items["by_origin_kind_and_label_status"].items()
    ]
    rows.append(
        ["<strong>all</strong>"]
        + [count(items["by_label_status"][s]) for s in statuses]
        + [count(items["total"])]
    )
    head = ["Origin", *[s.replace("_", " ") for s in statuses], "Total"]
    out.append(table(head, rows, numeric=range(1, len(head))))
    out.append(
        '<p class="muted">These are counts of items, not scores. "provisional ai" items carry '
        "only an AI-written label and take no part in any expert-verified number.</p></section>"
    )
    return "".join(out)


def _score_rows(block: Mapping, missing: str) -> list[list[str]]:
    gate = block.get("supported_gate") or {}
    n = block.get("n") or 0
    return [
        [
            "Accuracy over the four labels",
            pct(block.get("accuracy"), missing),
            interval(block.get("accuracy_interval"), missing),
            count(n) if n else words(missing),
        ],
        [
            'Citation precision: of the claims the system calls "supported", the share the '
            "labels agree with",
            pct(gate.get("precision"), missing),
            interval(gate.get("precision_interval"), missing),
            count(gate["predicted"]) if gate else words(missing),
        ],
        [
            'Citation recall: of the claims labelled "supported", the share the system lets through',
            pct(gate.get("recall"), missing),
            interval(gate.get("recall_interval"), missing),
            count(gate["support"]) if gate else words(missing),
        ],
    ]


def _confusion(matrix: Mapping | None, row_name: str, missing: str) -> str:
    if not matrix:
        return table([f"{row_name} label", "System verdict"], [[words(missing), words(missing)]])
    labels = list(matrix)
    rows = []
    for gold in labels:
        cells = [f"<strong>{nice(gold)}</strong>"]
        for predicted in labels:
            n = matrix[gold][predicted]
            cells.append(f'<span class="diag">{n}</span>' if gold == predicted else str(n))
        cells.append(count(sum(matrix[gold].values())))
        rows.append(cells)
    head = [
        f"{row_name} label ↓ / system verdict →",
        *[lb.replace("_", " ") for lb in labels],
        "Total",
    ]
    html = table(head, rows, numeric=range(1, len(head)))
    # The diagonal (label and verdict agree) is tinted, so agreement can be seen at a glance.
    return html.replace('<td class="num"><span class="diag">', '<td class="num diag"><span>')


def _per_label(per_label: Mapping | None, missing: str) -> str:
    head = [
        "Label",
        "Items with this label",
        "Verdicts with this label",
        "Agreeing",
        "Precision (95% interval)",
        "Recall (95% interval)",
        "F1",
    ]
    if not per_label:
        return table(head[:1] + ["Scores"], [[words(missing), words(missing)]])
    rows = [
        [
            nice(label),
            count(s["support"]),
            count(s["predicted"]),
            count(s["correct"]),
            with_interval(s["precision"], s["precision_interval"]),
            with_interval(s["recall"], s["recall_interval"]),
            pct(s["f1"], UNDEFINED),
        ]
        for label, s in per_label.items()
    ]
    return table(head, rows, numeric=range(1, len(head)))


def _support_block(block: Mapping, who: str, missing: str) -> str:
    """Scores, per-label table, confusion matrix and origin breakdown for one set of labels."""
    scored = bool(block.get("n"))
    # In the empty state the word "interval" stands alone: no figure of any kind is printed.
    head = ["Measure", "Value", "95% interval" if scored else "Interval", "Items"]
    cell_missing = UNDEFINED if scored else missing
    out = [table(head, _score_rows(block, cell_missing), numeric=(1, 2, 3))]
    if scored and block["n"] < SMALL_SAMPLE:
        out.append(
            f'<p class="note">Only {block["n"]} labelled items. Read the interval, not the point '
            "value: with a sample this small one item moves the score by several points.</p>"
        )
    if block.get("interval_method"):
        out.append(f'<p class="muted">{escape(block["interval_method"])}</p>')
    out.append("<h3>Per label</h3>" + _per_label(block.get("per_label"), cell_missing))
    out.append("<h3>Confusion matrix</h3>")
    out.append(_confusion(block.get("confusion_matrix"), who, cell_missing))
    out.append("<h3>By where the item came from</h3>")
    kinds = block.get("by_origin_kind")
    if not kinds:
        out.append(table(["Origin", "Scores"], [[words(cell_missing), words(cell_missing)]]))
    else:
        rows = []
        for kind, sub in kinds.items():
            gate = sub["supported_gate"]
            rows.append(
                [
                    nice(kind),
                    count(sub["n"]),
                    pct(sub["accuracy"], UNDEFINED),
                    interval(sub["accuracy_interval"], UNDEFINED),
                    pct(gate["precision"], UNDEFINED),
                    pct(gate["recall"], UNDEFINED),
                ]
            )
        head = [
            "Origin",
            "Items",
            "Accuracy",
            "95% interval",
            "Citation precision",
            "Citation recall",
        ]
        out.append(table(head, rows, numeric=range(1, 6)))
        out.append(
            '<p class="muted">"constructed" items were written on purpose to probe one failure; '
            '"system output" items came out of real runs. They are different populations and '
            "are never pooled silently.</p>"
        )
    return "".join(out)


def _retest(retest: Mapping | None, missing: str) -> str:
    if not retest or not retest.get("pairs"):
        row = [words(missing)] * 4
        return table(["Pairs", "Raw agreement", "Cohen's kappa", "Disagreements"], [row])
    kappa = retest["kappa"]
    kappa_text = words(retest.get("kappa_reason") or UNDEFINED) if kappa is None else f"{kappa:.2f}"
    out = [
        table(
            [
                "Pairs labelled twice",
                "Raw agreement",
                "Agreement expected by chance",
                "Cohen's kappa",
            ],
            [
                [
                    count(retest["pairs"]),
                    pct(retest["raw_agreement"], UNDEFINED),
                    pct(retest["expected_agreement"], UNDEFINED),
                    kappa_text,
                ]
            ],
            numeric=(0, 1, 2, 3),
        )
    ]
    if retest["too_small_to_interpret"]:
        out.append(
            f'<p class="note"><strong>Too small to interpret.</strong> {retest["pairs"]} pairs, '
            f"under the {retest['minimum_pairs_to_interpret']} needed before a kappa says "
            "anything about a level of consistency. Shown for completeness only.</p>"
        )
    if retest["disagreements"]:
        rows = [
            [nice(d["first"]), nice(d["retest"]), count(d["count"])]
            for d in retest["disagreements"]
        ]
        out.append(table(["First pass", "Blind retest", "Items"], rows, numeric=(2,)))
    else:
        out.append('<p class="muted">No disagreement between the two passes.</p>')
    return "".join(out)


def of(part: int, whole: int) -> str:
    """'18 of 20': a count out of a count. Never a percentage: with 6 or 20 items a
    percentage would look more exact than it is."""
    return f"{part:,} of {whole:,}"


def _ids(item_ids: Sequence[str]) -> str:
    return ", ".join(f"<code>{escape(i)}</code>" for i in item_ids)


def beside_block(block: Mapping | None) -> str | None:
    """The controls printed beside the expert score, or None when the result has none.

    None is a decision, not a gap: the caller then prints no expert figure.
    """
    if not block or block.get("status") != "recorded":
        return None
    c, a, ai = block["constructed_controls"], block["attention_check"], block["ai_led_labels"]
    passed = (
        f' <span class="muted">passed anyway: {_ids(c["planted_passed"])}</span>'
        if c["planted_passed"]
        else ""
    )
    wrong = (
        f' <span class="flag">{len(a["known_wrong_labels"])} LABELS KNOWN TO BE WRONG</span> '
        f'<span class="muted">still in the key the scores below use: '
        f"{_ids(a['known_wrong_labels'])}</span>"
        if a["known_wrong_labels"]
        else ""
    )
    out = [
        '<div id="beside-the-score" class="beside">',
        "<h3>Read these beside the expert score</h3>",
        "<p>The expert score below says how often the system agrees with one labeller. These "
        "rows say what is known without that labeller, and how far the labeller can be "
        "relied on.</p>",
        "<h3>Constructed controls: the system, on faults planted on purpose</h3>",
        table(
            ["Check", "Result", "Measured against"],
            [
                [
                    "Clean constructed items the system passes",
                    of(c["clean_passed"], c["clean_total"]),
                    escape(c["measured_against"]),
                ],
                [
                    "Planted faults the system rejects",
                    of(c["planted_rejected"], c["planted_total"]) + passed,
                    escape(c["measured_against"]),
                ],
            ],
            numeric=(),
        ),
        "<h3>Labeller attention check: the labeller, on the same planted faults</h3>",
        table(
            ["Check", "Result", "Measured against"],
            [
                [
                    "Faults only reading can find, caught in the first pass",
                    of(a["read_only_caught_first_pass"], a["read_only_total"]),
                    escape(a["measured_against"]),
                ],
                [
                    "The same faults, caught in the label used today (after any second look)",
                    of(a["read_only_caught_final"], a["read_only_total"]) + wrong,
                    escape(a["measured_against"]),
                ],
                [
                    "Faults the labelling page itself announces, caught",
                    of(a["announced_caught_final"], a["announced_total"]),
                    escape(a["measured_against"]),
                ],
                [
                    "AI-led labels: the labeller asked an AI what to answer, then labelled",
                    of(ai["count"], ai["of_labelled_items"]),
                    "the label log; these labels are an AI's reading confirmed by the expert",
                ],
            ],
            numeric=(),
        ),
    ]
    for item_id, why in a["not_counted"].items():
        out.append(
            f'<p class="muted">Left out of the attention check: <code>{escape(item_id)}</code> '
            f"({escape(why)}).</p>"
        )
    out.append(f'<p class="note"><strong>Limits.</strong> {escape(block["limits"])}</p>')
    out.append(
        f'<p class="muted">Source of the item lists: {escape(block["source"])}, written '
        f"{escape(block['written'])}. Every count is worked out from the label file and the "
        "system's verdicts when the result is made.</p>"
    )
    # The closing comment lets a test cut this block out whole.
    out.append("</div><!--beside-->")
    return "".join(out)


def section_expert(result: Mapping | None) -> str:
    out = [
        # The tag says what the figures are measured AGAINST. It does not say "validated":
        # how far the labels can be trusted is what the block beside the score is for.
        '<section id="expert"><span class="tag">Measured against expert labels</span>',
        "<h2>EXPERT-VERIFIED results: citation verification</h2>",
    ]
    if result is None:
        return "".join(out) + f"<p>{words('no reproducible result file was given')}</p></section>"
    block = result["citation_verification"]["expert"]
    scored = bool(block.get("n"))
    missing = block.get("reason") or AWAITING
    beside = beside_block(block.get("beside_the_score")) if scored else None
    if scored and beside is None:
        # There IS an expert score in the result, and nothing to read beside it. The score
        # is not printed. From here on the section is drawn as if nothing had been scored,
        # with words in every cell that say why.
        why = (block.get("beside_the_score") or {}).get("reason") or (
            "this result file was written before the controls were recorded"
        )
        out.append(
            f'<p class="note"><strong>Expert figures are not shown.</strong> {block["n"]} items '
            "have an expert label and a score exists in the result file, but the result does "
            "not carry the constructed controls, the labeller attention check and the limits "
            f"that must stand beside it. Reason: {escape(why)}. Run <code>evalbench run</code> "
            "with a label facts file for this dataset.</p>"
        )
        block = {"disputed_items_left_out": block.get("disputed_items_left_out")}
        scored, missing = False, WITHHELD
    elif scored:
        out.append(
            "<p>The system's support verdict on each item, against the label an expert gave it. "
            "Only labels the expert verified or adjudicated are used.</p>"
        )
        out.append(beside)
    else:
        out.append(
            f'<p class="note">No expert label exists for this dataset yet. Every cell below reads '
            f'"{escape(missing)}": nothing has been measured, and nothing is implied.</p>'
        )
    out.append(_support_block(block, "Expert", missing))

    out.append("<h3>Why items were not supported (the expert's reason)</h3>")
    reasons = block.get("error_reasons") or {}
    if scored and reasons.get("n_not_supported"):
        rows = [[nice(r), count(n)] for r, n in reasons["counts"].items()]
        rows.append(
            ["<strong>all not-supported labels</strong>", count(reasons["n_not_supported"])]
        )
        out.append(table(["Reason", "Items"], rows, numeric=(1,)))
    elif scored:
        out.append(
            '<p class="muted">Every usable expert label is "supported": no reason to count.</p>'
        )
    else:
        out.append(table(["Reason", "Items"], [[words(missing), words(missing)]]))

    out.append("<h3>Consistency retest: the same expert, blind, at least seven days later</h3>")
    out.append(
        _retest(block.get("consistency_retest"), missing if not scored else "no retest pair yet")
    )
    left_out = block.get("disputed_items_left_out") or 0
    if left_out:
        out.append(
            f'<p class="note">{left_out} item(s) are left out of every score above: the first '
            "pass and the retest disagree and the expert has not adjudicated them yet.</p>"
        )
    out.append("</section>")
    return "".join(out)


def section_retrieval(result: Mapping | None) -> str:
    out = ['<section id="retrieval"><span class="tag">Validated results</span>']
    if result is None:
        return (
            "".join(out)
            + "<h2>Retrieval: pooled Recall@K</h2>"
            + f"<p>{words('no reproducible result file was given')}</p></section>"
        )
    r = result["retrieval"]
    k = r["k"]
    out.append(f"<h2>Retrieval: pooled Recall@{k}</h2>")
    out.append(f'<p class="muted">{escape(r["definition"])}</p>')
    head = [
        "Question",
        f"Pooled Recall@{k}",
        "Relevant found / known",
        f"Judged share of top {k}",
        "Pool judged",
        "Comparable",
    ]
    if not r.get("retrievers"):
        why = r.get("reason") or r["status"]
        out.append(f'<p class="note">{escape(why[:1].upper() + why[1:])}. Nothing is scored.</p>')
        out.append(table(head, [[words(AWAITING)] * len(head)]))
    pools = r.get("pools") or {}
    if pools.get("partial"):
        # Said before any number: a recall measured against a partial pool reads too high for
        # the retrievers that built it.
        out.append(
            f'<p class="note"><span class="flag">PARTIAL POOLS</span> {pools["partial"]} of '
            f"{pools['current']} current pools are partial. "
            f"{escape(pools['warning'])}</p><ul>"
        )
        for qid, pool in pools["per_question"].items():
            if pool["partial"]:
                missing = "; ".join(f"{n}: {why}" for n, why in pool["skipped"].items())
                out.append(
                    f"<li><code>{escape(qid)}</code>: {escape(pool['status'])}. "
                    f"Missing: {escape(missing)}</li>"
                )
        out.append("</ul>")
    for name, data in (r.get("retrievers") or {}).items():
        s = data["summary"]
        out.append(f"<h3>Retriever: <code>{escape(name)}</code></h3>")
        verdict = (
            "every top-K document is judged"
            if s["comparable"]
            else f'<span class="flag">NOT COMPARABLE</span> {s["not_fully_judged"]} of '
            f"{s['questions']} questions have an unjudged document in the top {k}"
        )
        out.append(
            facts(
                [
                    (
                        "Mean pooled recall",
                        pct(s["mean_recall"], AWAITING)
                        + f' <span class="muted">over {s["scored"]} of {s["questions"]} questions '
                        "that have a known relevant document</span>",
                    ),
                    ("Mean judged share", pct(s["mean_judged_share"], UNDEFINED)),
                    ("Comparable with other systems", verdict),
                ]
            )
        )
        rows = []
        for q in data["per_question"]:
            if "k" not in q:  # no current pool for this question
                rows.append([escape(q["question_id"])] + [words(q["status"])] * 5)
                continue
            no_recall = (
                AWAITING if not q["judged_in_pool"] else "undefined: no relevant document known"
            )
            flag = (
                "yes"
                if q["fully_judged"]
                else f'<span class="flag">NOT COMPARABLE</span> {len(q["unjudged_doc_ids"])} unjudged in top {k}'
            )
            rows.append(
                [
                    escape(q["question_id"]),
                    pct(q["recall"], no_recall),
                    f"{q['hits']} / {q['known_relevant']}",
                    pct(q["judged_share"], "undefined: nothing retrieved")
                    + f' <span class="muted">({q["judged"]} of {q["retrieved"]})</span>',
                    f"{q['judged_in_pool']} of {q['pool_size']}",
                    flag,
                ]
            )
        out.append(table(head, rows, numeric=(1, 2, 3, 4)))
    not_built = r.get("retrievers_not_built") or {}
    if not_built:
        out.append("<h3>Planned retrievers that cannot run here</h3><ul>")
        out += [f"<li><code>{escape(n)}</code>: {escape(why)}</li>" for n, why in not_built.items()]
        out.append(
            '</ul><p class="muted">A pool built without them is a partial pool: it holds fewer '
            "nominations, and a retriever's recall against a pool it helped build says little.</p>"
        )
    out.append("</section>")
    return "".join(out)


def section_provisional(result: Mapping | None) -> str:
    out = [
        '<section id="provisional" class="provisional"><span class="tag">Not a result</span>',
        "<h2>PROVISIONAL: scored against AI-written labels. Not validated performance.</h2>",
    ]
    if result is None:
        return "".join(out) + f"<p>{words('no reproducible result file was given')}</p></section>"
    block = result["citation_verification"]["provisional_ai"]
    out.append(
        f'<p class="note">{escape(block["warning"])} No expert has checked these labels. The '
        "numbers below can show that the code changed its behaviour; they cannot show that the "
        "system is right.</p>"
    )
    missing = block.get("reason") or "no provisional AI labels in this dataset"
    out.append(_support_block(block, "AI", missing))
    out.append(
        f'<p class="muted">Label file: <code>{escape(block["label_file"])}</code></p></section>'
    )
    return "".join(out)


def section_retrieval_provisional(result: Mapping | None) -> str:
    """Pooled recall against the AI relevance judge's grades. A box of its own, marked
    PROVISIONAL, after the expert sections. The expert retrieval section never reads this block.
    """
    out = [
        '<section id="retrieval-provisional" class="provisional">'
        '<span class="tag">Not a result</span>',
        "<h2>PROVISIONAL: retrieval scored against an AI judge's grades. Not validated "
        "performance.</h2>",
    ]
    block = (result or {}).get("retrieval_provisional")
    if block is None:
        return "".join(out) + f"<p>{words('no reproducible result file was given')}</p></section>"
    out.append(f'<p class="note">{escape(block["warning"])}</p>')
    if not block.get("retrievers"):
        out.append(
            f"<p>{escape(block['reason'][:1].upper() + block['reason'][1:])}. Nothing is "
            "scored here.</p></section>"
        )
        return "".join(out)
    k = block["k"]
    judge = block["judge"]
    evidence = judge["evidence_documents"]
    grades = judge["grade_counts"]
    pools = block["pools"]
    out.append(
        f'<p class="note"><span class="flag">NOT CALIBRATED</span> '
        f"{escape(judge['calibration']['reason'])}</p>"
    )
    out.append(
        facts(
            [
                ("Measured against", "provisional AI grades, on AI-written, unreviewed questions"),
                ("Judge", ", ".join(f"<code>{escape(i)}</code>" for i in judge["labeler_ids"])),
                (
                    "Pooled pairs judged",
                    f"{judge['pairs_judged']} of {judge['pairs_in_pools']} "
                    f"({pct(judge['judged_share'], UNDEFINED)})",
                ),
                (
                    "Grades given",
                    f"grade 2: {grades['2']} &middot; grade 1: {grades['1']} &middot; "
                    f"grade 0: {grades['0']}",
                ),
                (
                    "Pool completeness",
                    f"{pools['current'] - pools['partial']} of {pools['current']} pools were "
                    "built from every planned retriever"
                    + (f"; {pools['partial']} partial" if pools["partial"] else ""),
                ),
                (
                    "Documents the questions quote as evidence",
                    f"{evidence['graded_2']} of {evidence['judged']} graded 2 by the judge "
                    f"{_in_brackets(evidence['graded_2_interval'])}. One AI agreeing with "
                    "another: the questions were written by an AI from these documents. "
                    "Not a calibration.",
                ),
            ]
        )
    )
    out.append(f'<p class="muted">{escape(block["definition"])}</p>')
    head = [
        "Retriever",
        f"Mean pooled Recall@{k} (provisional AI)",
        "95% interval",
        "Questions scored",
        "Relevant found / known",
        f"Mean judged share of top {k}",
    ]
    rows = []
    for name, data in block["retrievers"].items():
        s = data["summary"]
        rows.append(
            [
                f"<code>{escape(name)}</code>",
                pct(s["mean_recall"], UNDEFINED),
                interval(s["mean_recall_interval"], UNDEFINED),
                f"{s['scored']} of {s['questions']}",
                f"{s['hits']} / {s['known_relevant']} "
                f"({pct(s['micro_recall'], UNDEFINED)}) {_in_brackets(s['micro_recall_interval'])}",
                pct(s["mean_judged_share"], UNDEFINED),
            ]
        )
    out.append(table(head, rows, numeric=(1, 2, 3, 4, 5)))
    open_questions = sum(d["summary"]["not_fully_judged"] for d in block["retrievers"].values())
    if open_questions:
        # Said loudly: with unjudged documents in a top K, the rows above are not comparable.
        out.append(
            f'<p class="note"><span class="flag">NOT COMPARABLE</span> The judge has not graded '
            f"every pooled pair ({judge['pairs_judged']} of {judge['pairs_in_pools']}). A top "
            f"{k} that holds an ungraded document cannot be set beside another retriever's.</p>"
        )
    else:
        out.append(
            '<p class="muted">How to read it: the retrievers shown built the pools together, '
            f"and every document in each one's top {k} has a grade, so the rows can be set side "
            "by side. A document none of them proposed was never graded and counts for nobody."
            "</p>"
        )
    out.append(
        f'<p class="muted">The intervals are wide because there are {block["questions"]} '
        f"questions. {escape(block['interval_method'][:1].upper() + block['interval_method'][1:])}."
        "</p>"
    )
    # Plain names in the heading row: `table` escapes its headings, so markup would show as text.
    qhead = ["Question", *block["retrievers"], "Grade-2 documents known", "Pool graded"]
    per_q: dict[str, list[str]] = {}
    known: dict[str, tuple[str, str]] = {}
    for data in block["retrievers"].values():
        for q in data["per_question"]:
            if "k" not in q:
                cell = words(q["status"])
            elif q["recall"] is None:
                cell = words("undefined: no grade-2 document")
            else:
                cell = (
                    pct(q["recall"], UNDEFINED)
                    + f' <span class="muted">({q["hits"]} / {q["known_relevant"]})</span>'
                )
            per_q.setdefault(q["question_id"], []).append(cell)
            if "k" in q:
                known[q["question_id"]] = (
                    str(q["known_relevant"]),
                    f"{q['judged_in_pool']} of {q['pool_size']}",
                )
    out.append(f"<h3>Per question, pooled Recall@{k} (provisional AI)</h3>")
    missing = (words(NOT_MEASURED), words(NOT_MEASURED))
    out.append(
        table(
            qhead,
            [[escape(qid), *cells, *known.get(qid, missing)] for qid, cells in per_q.items()],
            numeric=tuple(range(1, len(qhead))),
        )
    )
    out.append(
        f'<p class="muted">Grade file: <code>{escape(block["label_file"])}</code>. How the judge '
        "reads a document and why it cannot be calibrated: "
        "<code>docs/evalbench/RELEVANCE-JUDGE.md</code>.</p></section>"
    )
    return "".join(out)


def _num(value: float | None, pair: Sequence[float] | None = None) -> str:
    """A kappa (not a percentage): three decimals, with its interval when there is one."""
    if value is None:
        return words(NOT_MEASURED)
    if not pair:
        return f"{value:.3f}"
    return f'{value:.3f} <span class="muted">({pair[0]:.3f} to {pair[1]:.3f})</span>'


def _in_brackets(pair: Sequence[float] | None) -> str:
    """'(95% interval 83.9% to 100.0%)', greyed, after a count. Nothing when there is none."""
    if not pair:
        return ""
    return f'<span class="muted">(95% interval {interval(pair, "")})</span>'


JUDGE_GROUPS = (
    ("all_expert_labels", "All expert labels"),
    ("not_ai_led", "Labels that were not AI-led"),
    ("system_outputs_only", "System outputs only"),
)


def section_judge(result: Mapping | None) -> str:
    """The LLM judge: did it pass its calibration, and what the measurement was.

    A judge that failed is shown as failed. Nothing in this page is scored with its labels,
    pass or fail: this section is about the judge, not about the system.
    """
    block = ((result or {}).get("citation_verification") or {}).get("llm_judge")
    out = [
        '<section id="llm-judge" class="provisional"><span class="tag">Provisional AI</span>',
        "<h2>LLM judge for support items: calibration against the expert labels</h2>",
    ]
    if not block or block.get("verdict") is None:
        why = (block or {}).get("reason") or "this result file has no judge section"
        out.append(f"<p>{words('Not measured: ' + why)}.</p></section>")
        return "".join(out)

    passed = block["verdict"] == "PASS"
    gap = block["c2_gap_to_retest"]
    if passed:
        headline = (
            '<p class="note"><strong>JUDGE: PASSED its calibration.</strong> It is still a '
            "provisional AI labeller: its labels are never an expert label and are not mixed "
            "into any score on this page.</p>"
        )
    else:
        headline = (
            '<p class="note"><span class="flag">JUDGE: FAILED</span> <strong>The judge did not '
            "pass its calibration. Its labels score nothing: no figure on this page uses them."
            "</strong></p>"
        )
    out.append(headline)
    out.append(
        "<p>The rule was fixed before the judge saw any item: Cohen's kappa against the expert of "
        f"at least {block['kappa_min']:.2f}, on all expert labels and on the labels that were not "
        f"AI-led, and at most {block['gap_max']:.2f} below the expert's own retest kappa. "
        f"Gap to the retest: <strong>{escape(gap)}</strong>"
        + (
            " (no retest of enough items exists, so this half of the rule could not be applied)."
            if gap == "not measurable"
            else "."
        )
        + "</p>"
    )
    rows = []
    for key, name in JUDGE_GROUPS:
        g = block["groups"][key]
        rows.append(
            [
                name,
                count(g["n"]),
                _num(g["kappa"], g.get("kappa_interval")),
                with_interval(g["raw_agreement"], g.get("raw_agreement_interval")),
                _num(g.get("supported_or_not_kappa")),
                count(g.get("no_answer", 0)),
            ]
        )
    out.append(
        table(
            [
                "Judge against expert",
                "Items",
                "Kappa, four labels (95% interval)",
                "Same label (95% interval)",
                "Kappa, supported or not",
                "No answer",
            ],
            rows,
            numeric=range(1, 6),
        )
    )
    out.append(
        f'<p class="muted">Kappa is agreement beyond chance: 1 is perfect, 0 is chance. Kappa '
        f"interval: {escape(block['kappa_interval_method'])}. An item the judge did not answer "
        "counts as a disagreement.</p>"
    )
    out.append("<h3>All expert labels: expert label against judge label</h3>")
    out.append(
        _confusion(block["groups"]["all_expert_labels"]["confusion_matrix"], "Expert", "")
        .replace("system verdict", "judge label")
        .replace("System verdict", "Judge label")
    )
    c = block["constructed"]
    out.append("<h3>The judge on the constructed items (by construction, no human label)</h3>")
    out.append(
        facts(
            [
                (
                    "Clean items the judge calls supported",
                    f"{of(c['clean_passed'], c['clean_n'])} "
                    f"{_in_brackets(c['clean_passed_interval'])}",
                ),
                (
                    "Planted faults the judge rejects",
                    f"{of(c['planted_rejected'], c['planted_n'])} "
                    f"{_in_brackets(c['planted_rejected_interval'])}"
                    + (
                        f' <span class="muted">let through: {_ids(c["planted_let_through"])}</span>'
                        if c["planted_let_through"]
                        else ""
                    ),
                ),
                (
                    "Items judged",
                    f"{block['items_judged']} of {block['items_total']}; "
                    f"{block['decided_by_address_check']} decided by the address check alone "
                    "(quote not in the passage), without asking the model",
                ),
                ("Judge", escape(", ".join(block["labeler_ids"]))),
            ]
        )
    )
    out.append(
        '<p class="note">Limit: the expert labels come from one labeller, with a measured miss rate '
        "of their own (the attention check beside the expert score above). Agreement with that "
        "labeller is not the same as being right, and disagreement is not the same as being "
        "wrong: on a planted fault the labeller accepted, a correct judge is counted as "
        "disagreeing.</p>"
    )
    out.append(
        f'<p class="muted">Label file: <code>{escape(block["label_file"])}</code></p></section>'
    )
    return "".join(out)


JUDGE_V2_ROWS = (
    ("held_out", "all", "Held out: all expert labels"),
    ("held_out", "not_ai_led", "Held out: labels that were not AI-led"),
    ("held_out", "system_outputs_only", "Held out: system outputs only"),
    ("development", "all", "Development (tuned on, not evidence): all"),
    ("development", "not_ai_led", "Development (tuned on, not evidence): not AI-led"),
)


def section_judge_v2(result: Mapping | None) -> str:
    """Version 2 of the LLM judge: the held-out half decides, the development half is shown.

    Nothing is drawn when version 2 was never run on the dataset. A fail is shown as a fail.
    A pass is never shown bare: the size of the half, the interval and what a pass does not
    mean stand in the same box.
    """
    block = ((result or {}).get("citation_verification") or {}).get("llm_judge_v2")
    if not block or block.get("status") == "no judge labels":
        return ""
    out = [
        '<section id="llm-judge-v2" class="provisional"><span class="tag">Provisional AI</span>',
        "<h2>LLM judge for support items, version 2: calibration on the held-out half</h2>",
    ]
    if block.get("verdict") is None:
        why = block.get("reason") or "no reason was recorded"
        out.append(f"<p>{words('Not measured: ' + why)}.</p></section>")
        return "".join(out)

    held = block["halves"]["held_out"]
    dev = block["halves"]["development"]
    n_held = held["groups"]["all"]["n"]
    if block["verdict"] == "PASS":
        out.append(
            '<p class="note"><strong>JUDGE VERSION 2: PASSED its calibration on the '
            f"{n_held} held-out items.</strong> That is a point estimate at or above "
            f"{block['kappa_min']:.2f} on a small half, with the interval in the table below; "
            "it is not proof that the true agreement is above the mark. The judge is still a "
            "provisional AI labeller: its labels are never an expert label and are not mixed "
            "into any score on this page.</p>"
        )
    else:
        out.append(
            '<p class="note"><span class="flag">JUDGE VERSION 2: FAILED</span> <strong>The '
            f"judge did not pass its calibration on the {n_held} held-out items. Its labels "
            "score nothing: no figure on this page uses them.</strong></p>"
        )
    out.append(
        "<p>Version 2 was shaped on the development half of the expert-labelled items and "
        "then scored once on the held-out half; the two halves share no document. The rule "
        "was fixed before the held-out half was judged: Cohen's kappa against the expert of at "
        f"least {block['kappa_min']:.2f} on the held-out half, on all its expert labels and on "
        "those that were not AI-led. The gap to the expert's own retest is "
        f"<strong>{escape(block['c2_gap_to_retest'])}</strong>: no retest exists. The "
        "development rows are tuned on, not evidence: they decide nothing.</p>"
    )
    rows = []
    for side, key, name in JUDGE_V2_ROWS:
        g = block["halves"][side]["groups"][key]
        rows.append(
            [
                name,
                count(g["n"]),
                _num(g["kappa"], g.get("kappa_interval")),
                with_interval(g["raw_agreement"], g.get("raw_agreement_interval")),
                count(g.get("no_answer", 0)),
            ]
        )
    out.append(
        table(
            [
                "Judge version 2 against expert",
                "Items",
                "Kappa, four labels (95% interval)",
                "Same label (95% interval)",
                "No answer",
            ],
            rows,
            numeric=range(1, 5),
        )
    )
    out.append(
        f'<p class="muted">Kappa interval: {escape(block["kappa_interval_method"])}. With '
        f"{n_held} held-out items the interval is wide. An item the judge did not answer "
        "counts as a disagreement.</p>"
    )
    out.append("<h3>Held-out half: expert label against judge label</h3>")
    out.append(
        _confusion(held["groups"]["all"]["confusion_matrix"], "Expert", "")
        .replace("system verdict", "judge label")
        .replace("System verdict", "Judge label")
    )
    out.append("<h3>Version 2 on the constructed items (by construction, no human label)</h3>")
    pairs = []
    for name, half in (("Held out", held), ("Development (tuned on)", dev)):
        c = half["constructed"]
        pairs.append(
            (
                f"{name}: clean items the judge calls supported",
                f"{of(c['clean_passed'], c['clean_n'])} {_in_brackets(c['clean_passed_interval'])}",
            )
        )
        pairs.append(
            (
                f"{name}: planted faults the judge rejects",
                f"{of(c['planted_rejected'], c['planted_n'])} "
                f"{_in_brackets(c['planted_rejected_interval'])}"
                + (
                    f' <span class="muted">let through: {_ids(c["planted_let_through"])}</span>'
                    if c["planted_let_through"]
                    else ""
                ),
            )
        )
    pairs.append(
        (
            "Items judged",
            f"{block['items_judged']} of {block['items_total']}; "
            f"{block['decided_by_address_check']} decided by the address check alone "
            "(quote not in the passage), without asking the model",
        )
    )
    pairs.append(("Judge", escape(", ".join(block["labeler_ids"]))))
    out.append(facts(pairs))
    out.append(
        '<p class="note">Limit: the expert labels come from one labeller, with a measured miss '
        "rate of their own (the attention check beside the expert score above). Agreement with "
        "that labeller is not the same as being right: on a planted fault the labeller "
        "accepted, a judge that rejects it is counted as disagreeing, and a judge that also "
        "accepts it is counted as agreeing.</p>"
    )
    out.append(
        f'<p class="muted">Label file: <code>{escape(block["label_file"])}</code>. Split: '
        f"<code>{escape(block['split_file'])}</code>. How version 2 was shaped and measured: "
        "<code>docs/evalbench/JUDGE.md</code>.</p></section>"
    )
    return "".join(out)


def _spread_row(name: str, s: Mapping, fmt, hide: str | None = None) -> list[str]:
    """One measure across the repeats: each repeat, then mean, then range."""
    if hide:
        return [name] + [words(hide)] * (len(s["values"]) + 2)
    cells = [fmt(v) for v in s["values"]]
    spread = words("not every repeat has a value") if s["mean"] is None else None
    mean = spread or fmt(s["mean"])
    rng = spread or f"{fmt(s['min'])} to {fmt(s['max'])}"
    return [name, *cells, mean, rng]


def section_recorded(recorded: Sequence[tuple[str, Mapping]], current: Mapping | None) -> str:
    out = [
        '<section id="recorded" class="recorded"><span class="tag">Kept apart</span>',
        "<h2>RECORDED runs: full runs with a language model</h2>",
        "<p>A recorded run depends on a model, its quantisation and the machine. It is "
        "described by its manifest and repeated three times; it is not reproducible bit for bit. "
        "Its numbers are never merged into the sections above.</p>",
    ]
    if not recorded:
        out.append(f"<p>{words('no recorded run is included in this report')}</p></section>")
        return "".join(out)
    for name, rec in recorded:
        first = rec["repeats"][0]["manifest"]
        model = first["model"]
        out.append(f"<h3>Run file <code>{escape(name)}</code></h3>")
        if current is None:
            out.append(
                '<p class="note">Staleness not checked: no reproducible result of the current '
                "dataset was given to compare with.</p>"
            )
        else:
            check = compare_identity(identity_of(rec["dataset"]), identity_of(current))
            for reason in check["reasons"]:
                out.append(
                    f'<p class="stale">STALE: {escape(reason)}. These numbers describe an '
                    "earlier dataset.</p>"
                )
            out += [f'<p class="muted">{escape(n)}.</p>' for n in check["notes"]]
            if not check["stale"]:
                out.append(
                    '<p class="muted">Current: made on the same dataset version, corpus '
                    "and questions as the reproducible result above.</p>"
                )
        hide = None
        if not rec["is_result"]:
            hide = MOCK_HIDDEN
            out.append(f'<p class="note"><strong>MOCK MODEL.</strong> {escape(rec["warning"])}</p>')
        out.append(
            facts(
                [
                    ("Model", escape(str(model["name"]))),
                    ("Quantisation", escape(str(model["quantisation"]))),
                    ("Temperature", escape(str(model["temperature"]))),
                    (
                        "Dataset",
                        f"{escape(str(rec['dataset']['name']))} version "
                        f"{escape(str(rec['dataset']['version']))}",
                    ),
                    ("Repeats", str(len(rec["repeats"]))),
                    ("Written", escape(rec["created_at"])),
                ]
            )
        )
        # Three things a reader must see BEFORE the numbers. `.get` because result files
        # written before these blocks existed have none of them.
        scope = rec.get("scope") or {}
        if rec.get("complete") is False:
            out.append(
                f'<p class="note"><strong>UNFINISHED: {len(rec["repeats"])} of '
                f"{rec['repeats_requested']} repeats.</strong> The run was still going, or it "
                "stopped early, when this file was written.</p>"
            )
        if scope and not scope["all_questions"]:
            out.append(
                f'<p class="note"><strong>SUBSET: {len(scope["questions_run"])} of '
                f"{scope['questions_in_dataset']} questions.</strong> A smoke test, not the "
                "benchmark figure.</p>"
            )
        if scope.get("questions_note"):
            out.append(f'<p class="note">{escape(scope["questions_note"])}</p>')
        s = rec["summary"]
        n = len(rec["repeats"])
        head = ["Measure", *[f"Repeat {i}" for i in range(1, n + 1)], "Mean", "Range"]
        rows = [
            _spread_row(
                "Required-fact recall (rule-based matcher, not audited)",
                s["required_fact_recall"],
                lambda v: pct(v, UNDEFINED),
                hide,
            ),
            _spread_row(
                "Claims in the final reports",
                s["claims_reported"],
                lambda v: count(v, "a question failed"),
                hide,
            ),
            _spread_row(
                "Latency, all questions (seconds)",
                s["latency_s"],
                lambda v: words("a question failed") if v is None else f"{v:,.1f}",
            ),
            *[
                _spread_row(
                    f"Latency, stage {stage} (seconds)",
                    values,
                    lambda v: words("a question failed") if v is None else f"{v:,.1f}",
                )
                for stage, values in (s.get("stage_latency_s") or {}).items()
            ],
            _spread_row("Prompt tokens", s["prompt_tokens"], lambda v: count(v, NOT_MEASURED)),
            _spread_row(
                "Completion tokens", s["completion_tokens"], lambda v: count(v, NOT_MEASURED)
            ),
            _spread_row(
                "API charges (USD)",
                s["api_charges_usd"],
                lambda v: words("unknown: see the manifest") if v is None else f"${v:,.4f}",
            ),
        ]
        out.append(table(head, rows, numeric=range(1, len(head))))
        cost = rec["repeats"][0]["totals"]["cost"]
        charged = s["api_charges_usd"]["values"]
        # Fixed wording for a local model. Never "$0 in total cost": the electricity and the
        # hardware were not measured.
        zero = "$0 in API charges. " if charged and all(c == 0 for c in charged) else ""
        out.append(
            facts(
                [
                    ("API charges", zero + escape(str(cost["api_charges_basis"]))),
                    (
                        "Computing cost",
                        words(str(cost["computing_cost"]))
                        + ' <span class="muted">stated separately: an API charge of $0 is not a '
                        "computing cost of $0</span>",
                    ),
                ]
            )
        )
        out.append(f'<p class="muted">{escape(rec["notes"]["matcher"])}</p>')
        for r in rec["repeats"]:
            m = r["manifest"]
            failed = r["totals"]["questions_failed"]
            extra = f" · {len(failed)} question(s) failed" if failed else ""
            out.append(
                f"<details><summary>Manifest of repeat {m['repeat']} of {m['of']}"
                f"{escape(extra)}</summary>{facts(flatten(m))}</details>"
            )
    out.append("</section>")
    return "".join(out)


READING_CLASS = {
    "outside the noise": "outside",
    "changed": "outside",
    "inside the noise": "inside",
    "no difference": "inside",
}


def _figure(text: str) -> str:
    """A figure and its interval on two lines that do not break inside: in a narrow column
    "0.611 = 44 of 72 (0.496 to 0.715)" would otherwise wrap after any word."""
    value, bracket, rest = text.partition(" (")
    if not bracket:
        return escape(text)
    return f'<span class="nw">{escape(value)}</span><br><span class="nw">({escape(rest)}</span>'


def _one_comparison(comparison: Mapping) -> str:
    a, b = comparison["a"], comparison["b"]
    out = []
    sides = []
    for letter, side in (("A", a), ("B", b)):
        ds = side["dataset"]
        model = (side.get("model") or {}).get("name") or "no model"
        commit = str(side.get("git_commit"))[:7] + (
            " + uncommitted" if side.get("git_dirty") else ""
        )
        sides.append(
            [
                letter,
                f"<code>{escape(compare_name(side))}</code>",
                escape(side["tier"]),
                escape(f"{ds['name']} {ds['version']}"),
                escape(str(side["adapter"])),
                escape(model),
                f"<code>{escape(commit)}</code>",
            ]
        )
    out.append(table(["", "Run", "Tier", "Dataset", "Adapter", "Model", "Code"], sides))
    out += [f'<p class="stale">{escape(w)}</p>' for w in comparison["warnings"]]
    differ = comparison["settings_that_differ"]
    if differ:
        out.append("<h4>What differs between A and B</h4>")
        out.append(
            table(
                ["Setting", "A", "B"],
                [
                    [
                        f'<code class="nw">{escape(d["what"])}</code>',
                        escape(str(d["a"])),
                        escape(str(d["b"])),
                    ]
                    for d in differ
                ],
            )
        )
    else:
        out.append("<p>Nothing differs in what the registry knows about A and B.</p>")
    rows = []
    for row in comparison["rows"]:
        cls = READING_CLASS.get(row["reading"], "unknown")
        label = escape(row["label"])
        if row["note"]:
            label += f'<br><span class="muted">{escape(row["note"])}</span>'
        rows.append(
            [
                label,
                escape(row["kind"]),
                _figure(show_side(row["a"])),
                _figure(show_side(row["b"])),
                _figure(show_difference(row)),
                f'<span class="reading {cls}">{escape(row["reading"])}</span>',
            ]
        )
    out.append("<h4>Side by side</h4>")
    out.append(
        table(
            ["Measure", "Measured against", "A", "B", "B minus A", "Reading"],
            rows,
            numeric=(2, 3, 4),
        )
    )
    # Under the table and not in it: one rule is used on many rows, and a column of long
    # sentences squeezed the figures. Each rule is said once, with the rows it was used on.
    labels = {row["key"]: row["label"] for row in comparison["rows"]}
    out.append("<h4>How each reading was made</h4><ul>")
    for basis, keys in how_it_was_read(comparison):
        used = "; ".join(escape(labels[k]) for k in keys)
        out.append(f'<li>{escape(basis)}<br><span class="muted">Used for: {used}</span></li>')
    out.append("</ul>")
    return "".join(out)


def section_comparison(comparisons: Sequence[Mapping]) -> str:
    out = [
        '<section id="comparison" class="comparison"><span class="tag">Two runs</span>',
        "<h2>COMPARISON: two runs side by side</h2>",
    ]
    if not comparisons:
        out.append(
            '<p class="muted">No comparison was asked for. <code>evalbench report RESULT --compare '
            "RUN_A RUN_B</code> adds one; <code>evalbench runs</code> lists the runs.</p></section>"
        )
        return "".join(out)
    out.append(
        "<p>Two numbers that differ are not yet two systems that differ. Each row shows the "
        "figure of both runs with what it was measured against, and a reading of the "
        "difference. In brackets: a 95% interval, or for a recorded run the lowest and the "
        "highest repeat. <b>Inside the noise</b> means the difference is not shown to be real; "
        "it does not mean the two are shown to be equal. With 3 repeats a side, ranges that do "
        "not overlap still happen by chance 1 time in 10 when nothing changed. A provisional "
        "figure stays provisional here: a comparison does not turn it into a result.</p>"
    )
    for n, comparison in enumerate(comparisons, start=1):
        title = f"{compare_name(comparison['a'])} against {compare_name(comparison['b'])}"
        out.append(f"<h3>Comparison {n}: <code>{escape(title)}</code></h3>")
        out.append(_one_comparison(comparison))
    out.append("</section>")
    return "".join(out)


def section_limitations(result: Mapping | None) -> str:
    items = [
        "One labeller. Every expert label is one person's judgment; the consistency retest "
        "measures that person against themselves, not against a second expert.",
        "Pooled recall is measured against the judged pool only. It is not recall over the "
        "whole corpus, and a system whose top K holds unjudged documents is not comparable "
        "until those are judged.",
        "Intervals treat every item as independent and are not weighted back to the population "
        "the items were drawn from. Several items can come from one document, which makes the "
        "true uncertainty wider than the interval shown.",
        "Constructed items probe chosen failure modes and are easier to label than real system "
        "output. Read the breakdown by origin, not only the total.",
        "The frozen corpus is a small slice of published patent applications in a few chemistry "
        "classes. Nothing here says how the system behaves on other fields or document types.",
        "Required-fact recall uses a rule-based matcher that has not been audited by the expert. "
        "It is neither a lower nor an upper bound yet.",
        "Scores against AI-written labels are a change detector. They are not evidence that the "
        "system is right.",
        "A local model costs $0 in API charges. Its computing cost was not measured.",
    ]
    out = [
        '<section id="limitations"><span class="tag">Before quoting any number</span>',
        "<h2>Limitations</h2><ul>",
    ]
    out += [f"<li>{escape(text)}</li>" for text in items]
    out.append("</ul>")
    notes = (result or {}).get("dataset", {}).get("notes") or []
    if notes:
        out.append("<h3>Notes the dataset check wrote into this result</h3><ul>")
        out += [f"<li>{escape(n)}</li>" for n in notes]
        out.append("</ul>")
    out.append("</section>")
    return "".join(out)


def render(
    reproducible: Mapping | None,
    recorded: Sequence[tuple[str, Mapping]] = (),
    *,
    banner: str | None = None,
    comparisons: Sequence[Mapping] = (),
) -> str:
    """The whole page. `recorded` is a list of (file name, recorded result).

    `comparisons` are dictionaries made by `evalbench.compare.compare`; each becomes one
    table in the comparison section.

    `banner` is for demonstration pages only: a loud line above everything, saying that the
    numbers below were made up. A real report passes none.
    """
    ds = (reproducible or {}).get("dataset") or (recorded[0][1]["dataset"] if recorded else {})
    title = f"EvalBench report: {ds.get('name', 'no dataset')} {ds.get('version', '')}".strip()
    body = [
        f'<p class="banner">{escape(banner)}</p>' if banner else "",
        f"<h1>{escape(title)}</h1>",
        '<p class="sub">An expert-labelled benchmark report. Sections are in a fixed order; '
        "validated results come first.</p>",
        section_about(reproducible),
        section_expert(reproducible),
        section_retrieval(reproducible),
        section_provisional(reproducible),
        section_retrieval_provisional(reproducible),
        section_judge(reproducible),
        section_judge_v2(reproducible),
        section_recorded(recorded, ds if reproducible else None),
        section_comparison(comparisons),
        section_limitations(reproducible),
    ]
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{CSS}</style></head>"
        f"<body><main>{''.join(body)}</main></body></html>\n"
    )
