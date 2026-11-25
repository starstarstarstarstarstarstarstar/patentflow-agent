"""Drive the real labelling page in a browser, press keys, and save screenshots.

This is a DEMO on throw-away copies of the dataset. Every judgment it makes is a meaningless
key press, and it refuses to run against a folder inside the repository's `datasets/`.

    <venv with playwright>/bin/python benchmarks/evalbench/label_page_shots.py WORKDIR docs/evalbench/img

It makes two copies under WORKDIR:
  a/  the dataset as it is today (no labels, questions not frozen)
  b/  the same plus made-up state, so the later screens have something to show:
      first-pass labels for items 1..37 dated eight days ago, the draft questions copied to
      questions.jsonl, and a five-document pool for the first question.

Needs: the project's .venv (to run streamlit) and any Python with playwright for this script.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "datasets" / "patent-chem-v1"
CHROME = str(Path.home() / ".cache/ms-playwright/chromium-1243/chrome-linux64/chrome")
ENV = {"EVALBENCH_LABELER_ID": "demo-labeller", "EVALBENCH_ALLOW_DRAFT_GUIDE": "1"}


def prepare(work: Path) -> tuple[Path, Path]:
    if ROOT in work.resolve().parents:
        sys.exit("refusing: the work folder must be outside the repository")
    a, b = work / "a", work / "b"
    for folder in (a, b):
        shutil.rmtree(folder, ignore_errors=True)
        shutil.copytree(REAL, folder)
        shutil.rmtree(folder / "labels", ignore_errors=True)  # the real one has none; be sure

    # Copy b: made-up first-pass labels, eight days old, so a retest is due.
    order = json.loads((b / "sampling" / "support_draw.json").read_text())["order"]
    when = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    (b / "labels").mkdir()
    with (b / "labels" / "support.jsonl").open("w", encoding="utf-8") as fh:
        for n, item_id in enumerate(order[:37], start=1):
            record = {
                "schema_version": 1,
                "task": "support",
                "record_id": f"demo-{n:03d}",
                "labeler_id": ENV["EVALBENCH_LABELER_ID"],
                "labeler_kind": "expert",
                "label_pass": "first",
                "guide_version": "0.1-draft",
                "created_at": when,
                "note": "made-up demo record",
                "supersedes": None,
                "item_id": item_id,
                "label": "supported",
                "reason": None,
            }
            fh.write(json.dumps(record) + "\n")

    # Copy b: pretend the draft questions were frozen, and give the first one a pool.
    shutil.copy(b / "drafts" / "questions.jsonl", b / "questions.jsonl")
    first = json.loads((b / "questions.jsonl").read_text().splitlines()[0])
    cited = sorted({e["doc_id"] for f in first["required_facts"] for e in f["evidence"]})
    others = [
        line.split("\t")[0] for line in (b / "included_doc_ids.tsv").read_text().splitlines()[1:4]
    ]
    (b / "pools").mkdir()
    with (b / "pools" / f"{first['item_id']}.jsonl").open("w", encoding="utf-8") as fh:
        for rank, doc_id in enumerate(dict.fromkeys([*cited, *others]), start=1):
            entry = {
                "schema_version": 1,
                "question_id": first["item_id"],
                "doc_id": doc_id,
                "nominations": [{"retriever": "demo-not-a-retriever", "rank": rank}],
            }
            fh.write(json.dumps(entry) + "\n")
    tag = hashlib.sha256(first["question"].encode()).hexdigest()
    (b / "pools" / "index.json").write_text(
        json.dumps({"pools": {first["item_id"]: {"question_sha256": tag}}})
    )
    return a, b


def serve(dataset: Path, port: int, work: Path) -> subprocess.Popen:
    """Start the page. Popen gives the real process id, written to a pidfile for a clean stop."""
    import os

    cmd = [
        str(ROOT / ".venv" / "bin" / "python"), "-m", "streamlit", "run",
        str(ROOT / "ui" / "evalbench_label.py"),
        "--server.address", "127.0.0.1", "--server.port", str(port),
        "--server.headless", "true", "--browser.gatherUsageStats", "false",
        "--", "--dataset", str(dataset),
    ]  # fmt: skip
    log = (work / f"streamlit-{port}.log").open("w")
    proc = subprocess.Popen(cmd, env={**os.environ, **ENV}, stdout=log, stderr=log, cwd=ROOT)
    (work / f"streamlit-{port}.pid").write_text(str(proc.pid))
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1)
            return proc
        except OSError:
            time.sleep(0.5)
    proc.terminate()
    sys.exit(f"the page did not start on port {port}")


def lines(path: Path) -> int:
    return len(path.read_text().splitlines()) if path.is_file() else 0


def main() -> None:
    work, out = Path(sys.argv[1]), Path(sys.argv[2])
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    a, b = prepare(work)
    servers = [serve(a, 8611, work), serve(b, 8612, work)]
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, headless=False)

            def open_page(port: int):
                page = browser.new_context(viewport={"width": 1500, "height": 900}).new_page()
                page.goto(f"http://127.0.0.1:{port}/")
                return page

            def see(page, text: str) -> None:
                page.get_by_text(text).first.wait_for(timeout=20000)

            def shot(page, name: str) -> None:
                page.wait_for_timeout(600)  # let the redraw settle
                page.screenshot(path=str(out / name))
                print("shot", name)

            def key(page, k: str, then: str) -> None:
                page.keyboard.press(k)
                try:
                    see(page, then)
                except Exception:
                    page.screenshot(path=str(work / "failed.png"))
                    print("FAILED waiting for", then, "after key", k)
                    print("focus:", page.evaluate("document.activeElement.outerHTML.slice(0, 200)"))
                    raise

            # ---- copy a: a first session ------------------------------------------------
            labels_a = a / "labels" / "support.jsonl"
            page = open_page(8611)
            see(page, "item 1 of 200")
            shot(page, "label-support.png")
            key(page, "s", "item 2 of 200")
            print("after S:", lines(labels_a), "line")
            key(page, "p", "Now the reason")
            print("after P (reason not chosen yet):", lines(labels_a), "line")
            shot(page, "label-support-reason.png")
            key(page, "1", "item 3 of 200")
            # A note: type it, Enter, Tab away, then the keys. While the box has the focus a
            # letter is text, not an answer: check that "s" typed there saves nothing.
            box = page.get_by_test_id("stTextInputField")
            box.click()
            page.keyboard.type("s")
            page.wait_for_timeout(800)
            print("typed 's' inside the note box:", lines(labels_a), "lines (must still be 2)")
            box.fill("demo note typed in the page")
            page.keyboard.press("Enter")
            page.keyboard.press("Tab")
            key(page, "u", "Now the reason")
            key(page, "7", "item 4 of 200")
            key(page, "z", "Correcting your last answer")
            shot(page, "label-undo.png")
            key(page, "i", "Now the reason")
            key(page, "6", "item 4 of 200")
            page.context.close()

            page = open_page(8611)  # a new browser session: must resume, not restart
            see(page, "item 4 of 200")
            shot(page, "label-resumed.png")
            page.get_by_text("Relevance", exact=True).click()
            see(page, "nothing to grade yet")
            shot(page, "label-relevance-empty.png")
            page.context.close()
            print("--- TEMP label file, copy a ---")
            print(labels_a.read_text())

            # ---- copy b: later screens, on made-up state ----------------------------------
            labels_b = b / "labels" / "support.jsonl"
            page = open_page(8612)
            see(page, "item 38 of 200")
            shot(page, "label-support-no-passage.png")
            page.get_by_text("Retest", exact=True).click()
            see(page, "ready now 8")
            shot(page, "label-retest-demo.png")
            key(page, "u", "Now the reason")
            key(page, "3", "ready now 7")
            page.get_by_text("Adjudication", exact=True).click()
            see(page, "Your two answers disagree")
            shot(page, "label-adjudication-demo.png")
            box = page.get_by_test_id("stTextInputField")
            box.fill("demo adjudication note")
            page.keyboard.press("Enter")
            page.keyboard.press("Tab")
            key(page, "s", "No disagreement")
            print("--- TEMP label file, copy b, last 2 lines ---")
            print("\n".join(labels_b.read_text().splitlines()[-2:]))
            page.get_by_text("First pass", exact=True).click()
            page.get_by_text("Relevance", exact=True).click()
            see(page, "item 1 of 5")
            shot(page, "label-relevance-demo-draft-question.png")
            key(page, "2", "item 2 of 5")
            print("--- TEMP relevance label file, copy b ---")
            print((b / "labels" / "relevance.jsonl").read_text())
            browser.close()
    finally:
        for proc in servers:
            proc.terminate()  # by the process id Popen gave us, never by name
            proc.wait(timeout=10)


if __name__ == "__main__":
    main()
