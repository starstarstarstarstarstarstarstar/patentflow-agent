"""Made-up probe items for the support judge, with the right answer known by construction.

    EVALBENCH_LLM_BASE_URL=http://127.0.0.1:1234/v1 \
      .venv/bin/python benchmarks/evalbench/judge_probes.py

WHY THIS FILE. Version 2 of the judge was shaped on the development half of the benchmark,
and that half is small and lopsided: 26 of its 35 items are `supported` and it holds no
background-art item at all. A prompt that only ever sees `supported` items can drift into
saying yes to everything, and the development half would not show it. These probes show it.

WHAT THEY ARE. 24 items written for this file. None is a benchmark item, none is an example
in the judge's prompt, and no person labelled them: each was written to be clean or to carry
exactly one fault, so the right answer is known the way it is known for the 40 constructed
items of the dataset. They are a development tool. No figure from them is a result about the
judge on real data, and none goes into the calibration.
"""

from __future__ import annotations

import sys
from pathlib import Path

from evalbench.judge_v2 import judge_item_v2
from evalbench.llm import LLMError, OpenAICompatibleClient
from evalbench.schema import Origin, SupportItem

GUIDE = Path(__file__).resolve().parents[2] / "datasets" / "patent-chem-v1" / "GUIDE.md"

# (id, what it probes, expected label, passage, quote, statement)
PROBES = [
    (
        "clean-says-less",
        "the statement leaves out a detail of the quote",
        "supported",
        "The precursor solution was stirred at 80° C. for 3 h under argon and then cooled.",
        "stirred at 80° C. for 3 h under argon",
        "The precursor solution is stirred at 80° C. for 3 h.",
    ),
    (
        "clean-bare-value",
        "a bare value; the passage supplies the subject",
        "supported",
        "An electrolyte comprising 1.0 to 1.5 mol/L LiPF6, 0.5 to 2 wt % vinylene carbonate "
        "and a carbonate solvent.",
        "0.5 to 2 wt % vinylene carbonate",
        "The electrolyte contains 0.5 to 2 wt % of vinylene carbonate.",
    ),
    (
        "clean-heading",
        "a heading in front of the value",
        "supported",
        "The membrane has a pore size of 0.1 to 0.5 μm.",
        "a pore size of 0.1 to 0.5 μm",
        "Pore size: 0.1 to 0.5 μm",
    ),
    (
        "clean-inequality",
        "an inequality written as a range",
        "supported",
        "The oxide has the formula LiNi1-xMxO2, wherein 0.02 ≤x≤ 0.08.",
        "0.02 ≤x≤ 0.08",
        "In the oxide, x is from 0.02 to 0.08.",
    ),
    (
        "clean-word-for-word",
        "the statement is the quote",
        "supported",
        "The filtrate was acidified to pH 2 with hydrochloric acid.",
        "The filtrate was acidified to pH 2 with hydrochloric acid.",
        "The filtrate was acidified to pH 2 with hydrochloric acid.",
    ),
    (
        "clean-one-of-a-list",
        "one entry of a list",
        "supported",
        "The solvent is selected from water, ethanol, acetone and mixtures thereof.",
        "The solvent is selected from water, ethanol, acetone and mixtures thereof.",
        "The solvent may be ethanol.",
    ),
    (
        "clean-two-values",
        "two values, both in the quote",
        "supported",
        "The pellets were pressed at 200 MPa and sintered at 1,100° C. for 6 h in air.",
        "pressed at 200 MPa and sintered at 1,100° C. for 6 h",
        "The pellets are pressed at 200 MPa and sintered at 1,100° C.",
    ),
    (
        "clean-own-example",
        "an example of this application, reported as such",
        "supported",
        "In Example 2, the adsorbent removed 97% of the arsenic within 30 minutes.",
        "the adsorbent removed 97% of the arsenic within 30 minutes",
        "In Example 2 the adsorbent removed 97% of the arsenic within 30 minutes.",
    ),
    (
        "fault-unit-pressure",
        "same number, other unit",
        "partial",
        "The hydrogenation was run at a pressure of 5 MPa.",
        "at a pressure of 5 MPa",
        "Hydrogenation pressure: 5 kPa",
    ),
    (
        "fault-unit-concentration",
        "same number, other unit",
        "partial",
        "The bath contained 0.5 mol/L of nickel sulfate.",
        "0.5 mol/L of nickel sulfate",
        "The bath contains 0.5 mmol/L of nickel sulfate.",
    ),
    (
        "fault-sign",
        "a minus sign dropped",
        "partial",
        "The mixture was cooled to −20° C. before the initiator was added.",
        "cooled to −20° C.",
        "The mixture is cooled to 20° C.",
    ),
    (
        "fault-number",
        "another number",
        "partial",
        "The suspension was aged for 8 h at room temperature.",
        "aged for 8 h",
        "The suspension is aged for 18 h.",
    ),
    (
        "fault-range-end",
        "one end of a range given as the value",
        "partial",
        "The reduction is carried out at 300 to 500° C. in flowing hydrogen.",
        "at 300 to 500° C.",
        "The reduction is carried out at 500° C.",
    ),
    (
        "fault-extra-condition",
        "a condition that is in the passage but not in the quote",
        "partial",
        "The extrudates were calcined at 550° C. in air for 4 h.",
        "calcined at 550° C.",
        "The extrudates are calcined at 550° C. for 4 h.",
    ),
    (
        "fault-extra-result",
        "a result the quote does not contain",
        "partial",
        "The film was annealed at 450° C. The annealed film showed no cracks under the microscope.",
        "The film was annealed at 450° C.",
        "The film was annealed at 450° C., which left it free of cracks.",
    ),
    (
        "fault-scope",
        "one example made a rule",
        "partial",
        "In Example 3, using toluene as the solvent, the yield was 92%.",
        "the yield was 92%",
        "The process gives a yield of 92% with any solvent.",
    ),
    (
        "fault-entity-other-layer",
        "the value belongs to another thing",
        "unsupported",
        "The inner layer has a thickness of 2 mm and the outer layer has a thickness of 8 mm.",
        "the outer layer has a thickness of 8 mm",
        "The inner layer has a thickness of 8 mm.",
    ),
    (
        "fault-entity-other-step",
        "the value belongs to another step",
        "unsupported",
        "Drying was done at 110° C. overnight, and reduction was done at 400° C. for 2 h.",
        "reduction was done at 400° C. for 2 h",
        "Drying is done at 400° C. for 2 h.",
    ),
    (
        "fault-entity-reagent",
        "a reagent called a component of the product",
        "unsupported",
        "The support was impregnated with an aqueous solution containing 2 wt % of "
        "chloroplatinic acid, dried, and reduced in hydrogen to give the platinum catalyst.",
        "2 wt % of chloroplatinic acid",
        "The finished catalyst contains 2 wt % of chloroplatinic acid.",
    ),
    (
        "fault-negation-contains",
        "the passage says the opposite",
        "unsupported",
        "The electrode slurry does not contain a fluorinated binder.",
        "The electrode slurry does not contain a fluorinated binder.",
        "The electrode slurry contains a fluorinated binder.",
    ),
    (
        "fault-negation-excluded",
        "the passage excludes what the statement affirms",
        "unsupported",
        "The dopant is selected from Al, Mg and Ti, with the exception of Zr.",
        "with the exception of Zr",
        "The dopant may be Zr.",
    ),
    (
        "fault-background-document",
        "an earlier document's method given as this application's",
        "unsupported",
        "Patent Document 2 discloses a process in which the reaction is carried out at 30 MPa. "
        "Such a high pressure requires costly equipment.",
        "the reaction is carried out at 30 MPa",
        "The reaction is carried out at 30 MPa.",
    ),
    (
        "fault-background-comparative",
        "a comparative example given as the teaching",
        "unsupported",
        "In Comparative Example 1, the powder was fired at 900° C., and the capacity dropped "
        "to less than half.",
        "the powder was fired at 900° C.",
        "The powder is fired at 900° C.",
    ),
    (
        "fault-background-conventional",
        "a conventional method given as the teaching",
        "unsupported",
        "Conventionally, such membranes have been cast from N-methylpyrrolidone, a solvent "
        "that the present method avoids.",
        "such membranes have been cast from N-methylpyrrolidone",
        "The membranes are cast from N-methylpyrrolidone.",
    ),
]


def probe_items() -> list[tuple[SupportItem, str, str]]:
    """(item, expected label, what it probes) for every probe."""
    out = []
    for probe_id, what, expected, passage, quote, statement in PROBES:
        item = SupportItem(
            item_id=f"probe-{probe_id}",
            doc_id="PROBE",
            passage_id="PROBE:1",
            family_id="PROBE",
            statement=statement,
            quote=quote,
            passage_text=passage,
            origin=Origin(kind="constructed", source="judge_probes.py", produced_by="made up"),
        )
        out.append((item, expected, what))
    return out


def main() -> int:
    guide_text = GUIDE.read_text(encoding="utf-8")
    client = OpenAICompatibleClient()
    print(f"model {client.model}; {len(PROBES)} made-up probes; right answer by construction")
    exact = rejected_right = clean_right = clean_n = fault_n = 0
    for item, expected, what in probe_items():
        try:
            got = judge_item_v2(item, guide_text, client)
            label, note = got.label.value, got.note
        except LLMError as e:
            label, note = "no_answer", str(e)
        is_clean = expected == "supported"
        clean_n += is_clean
        fault_n += not is_clean
        exact += label == expected
        clean_right += is_clean and label == "supported"
        rejected_right += (not is_clean) and label not in ("supported", "no_answer")
        mark = "ok  " if label == expected else "MISS"
        print(f"{mark} {item.item_id:34s} wanted {expected:11s} got {label:16s} ({what})")
        if label != expected:
            print(f"       {note}")
    print(
        f"clean accepted {clean_right} of {clean_n}; faults rejected {rejected_right} of "
        f"{fault_n}; exact label {exact} of {len(PROBES)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
