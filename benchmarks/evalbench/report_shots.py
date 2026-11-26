"""Build the HTML report twice and photograph it, so the page is LOOKED at, not assumed.

    .venv/bin/python benchmarks/evalbench/report_shots.py build WORKDIR
    <python with playwright> benchmarks/evalbench/report_shots.py shoot WORKDIR docs/evalbench/img

`build` writes two pages into WORKDIR (which must be outside the repository):

  real.html   the real dataset as it is today, with its expert labels and the controls the
              report prints beside every expert figure.
  demo.html   the TINY TEST DATASET (4 documents, 7 items) with MADE-UP expert labels, made-up
              retests, made-up relevance grades, one scripted "recorded run" and one stale
              scripted run. Nothing in it is a measurement of anything. It exists to show
              what the page looks like once numbers exist.

`shoot` needs any Python that has playwright, and the Chromium that playwright downloaded.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "datasets" / "patent-chem-v1"
CHROME = str(Path.home() / ".cache/ms-playwright/chromium-1243/chrome-linux64/chrome")


def build(work: Path) -> None:
    # The test helpers hold the tiny dataset and the scripted adapter; reuse them, so the
    # demo page and the hand-worked tests show the very same numbers.
    sys.path.insert(0, str(ROOT / "tests"))
    from evalbench_dummy import (
        DummyAdapter,
        add_expert_labels,
        add_relevance_labels,
        build_tiny_dataset,
        support_label,
        tiny_label_facts,
    )
    from test_evalbench_recorded import PRICES, Scripted, bump_version
    from test_evalbench_report import RETESTS

    from evalbench.adapters import load_adapter
    from evalbench.io import append_jsonl
    from evalbench.label_facts import DEFAULT_FACTS_FILE
    from evalbench.pools import build_pools, freeze_questions
    from evalbench.recorded import run_recorded
    from evalbench.report import render
    from evalbench.runner import run, write_result

    work.mkdir(parents=True, exist_ok=True)
    # With the label facts file: without it the page would withhold every expert figure
    # (an expert figure is only printed with the controls beside it).
    real = run(REAL, load_adapter("patentflow"), label_facts=ROOT / DEFAULT_FACTS_FILE)
    write_result(real, work / "real.json")
    (work / "real.html").write_text(render(real), encoding="utf-8")

    demo = build_tiny_dataset(work / "demo-dataset")
    assert freeze_questions(demo, confirm=True)[0] == 0
    build_pools(demo, DummyAdapter(), k=2)
    add_expert_labels(demo)
    add_relevance_labels(demo)
    for rid, item, label, reason in RETESTS:
        record = support_label(rid, item, label, reason, label_pass="retest")
        append_jsonl(demo / "labels" / "support.jsonl", record)
    # One run made BEFORE the dataset version moves (it will show as stale), one after.
    old = run_recorded(demo, Scripted(), repeats=3, quantisation="Q4_K_M", prices=PRICES)
    bump_version(demo, "0.2.0")
    mock = {"model": "stand-in", "temperature": 0.0, "is_result": False, "runs_locally": True}
    current = run_recorded(demo, Scripted(mock), repeats=3)
    # The picture goes into the repository. A real manifest names the machine it ran on; the
    # demonstration does not need to, so the machine facts are left out of it.
    for result in (old, current):
        for repeat in result["repeats"]:
            for key in repeat["manifest"]["hardware"]:
                repeat["manifest"]["hardware"][key] = "(left out of the demonstration page)"
    page = render(
        # The facts file names the dataset version it is about. The version was bumped to
        # 0.2.0 above, and a facts file for 0.1.0 would (rightly) be refused.
        run(
            demo,
            DummyAdapter(),
            k=2,
            label_facts=tiny_label_facts(demo, dataset_version="0.2.0"),
        ),
        [("scripted-mock.recorded.json", current), ("scripted-older.recorded.json", old)],
        banner=(
            "DEMONSTRATION PAGE. Every label, grade and run on this page was MADE UP, on a "
            "test dataset of four documents. No number here measures anything."
        ),
    )
    (work / "demo.html").write_text(page, encoding="utf-8")
    print(f"built {work / 'real.html'} and {work / 'demo.html'}")


def shoot(work: Path, out: Path) -> None:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    shots = [
        ("real.html", "report-real-empty.png", "light"),
        ("demo.html", "report-demo-made-up-labels.png", "light"),
    ]
    # Looked at, not kept in the repository: the same demo page in the dark colour scheme.
    work_only = [("demo.html", "report-demo-made-up-labels-dark.png", "dark")]
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=False)
        for source, name, scheme in [*shots, *work_only]:
            page = browser.new_page(viewport={"width": 1180, "height": 900}, color_scheme=scheme)
            requests: list[str] = []
            page.on("request", lambda r, seen=requests: seen.append(r.url))
            page.goto((work / source).as_uri())
            for details in page.locator("details").all()[:1]:
                details.locator("summary").click()  # open one manifest so it is in the picture
            keep = out if (source, name, scheme) in shots else work
            page.screenshot(path=str(keep / name), full_page=True)
            # Per-section pictures go to the work folder: small enough to read closely.
            for section in page.locator("section").all():
                sid = section.get_attribute("id")
                section.screenshot(path=str(work / f"{Path(name).stem}--{sid}.png"))
            other = [u for u in requests if not u.startswith("file:")]
            overflow = page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            print(f"{name}: requests besides the file itself: {other}; sideways scroll: {overflow}")
            page.close()
        # A phone-width look at the demo page: tables must scroll inside, not break the page.
        page = browser.new_page(viewport={"width": 390, "height": 800})
        page.goto((work / "demo.html").as_uri())
        overflow = page.evaluate(
            "document.documentElement.scrollWidth > document.documentElement.clientWidth"
        )
        page.screenshot(path=str(work / "demo-phone.png"), full_page=True)
        print(f"phone width: sideways scroll of the whole page: {overflow}")
        browser.close()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and Path(sys.argv[2]).resolve().is_relative_to(ROOT):
        sys.exit("refusing: the work folder must be outside the repository")
    if len(sys.argv) == 3 and sys.argv[1] == "build":
        build(Path(sys.argv[2]))
    elif len(sys.argv) == 4 and sys.argv[1] == "shoot":
        shoot(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        sys.exit(__doc__)
