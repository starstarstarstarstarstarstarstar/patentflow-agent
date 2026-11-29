"""The pages a visitor reads first must exist, and their links must lead somewhere.

Why this test exists: these pages were rewritten in one go at the end of the build, and a page
that points at a file which was renamed or never written is the first thing a reader trips
over. The test reads the Markdown only. It does not open a web address and it does not judge
whether a sentence is true.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The front page, then the six pages it sends a reader to, then the PatentFlow page that holds
# what the front page used to say.
FRONT_PAGES = [
    "README.md",
    "docs/ARCHITECTURE.md",
    "docs/LIMITATIONS.md",
    "docs/history/BUILD-REPORT.md",
    "docs/CASE-STUDY.md",
    "docs/HISTORY-SCRUB-PLAN.md",
    "docs/evalbench/README.md",
    "docs/prooflayer/README.md",
    "docs/cloud/README.md",
    "docs/patentflow/README.md",
]

# The pages the one-page README must send a reader to.
README_LINKS = [
    "docs/ARCHITECTURE.md",
    "docs/LIMITATIONS.md",
    "docs/evalbench/README.md",
    "docs/prooflayer/README.md",
    "docs/cloud/README.md",
    "docs/patentflow/README.md",
]

# [words](target) and ![picture](target). The target ends at the first ")" or space.
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")


def _relative_links(text: str) -> list[str]:
    """Every link target that names a file in this repository (not a web address)."""
    found = []
    for target in LINK.findall(text):
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        found.append(target.split("#", 1)[0])  # "FILE.md#section" -> "FILE.md"
    return found


def test_every_front_page_exists():
    missing = [page for page in FRONT_PAGES if not (ROOT / page).is_file()]
    assert missing == [], f"front pages that are not there: {missing}"


def test_every_relative_link_leads_to_a_file():
    broken = []
    for page in FRONT_PAGES:
        path = ROOT / page
        if not path.is_file():
            continue  # the test above reports it
        for target in _relative_links(path.read_text(encoding="utf-8")):
            if not (path.parent / target).exists():
                broken.append(f"{page} -> {target}")
    assert broken == [], "links that lead nowhere:\n" + "\n".join(broken)


def test_the_front_pages_use_no_long_dashes():
    # House rule for the documents: plain punctuation only.
    for page in FRONT_PAGES:
        path = ROOT / page
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "—" not in text and "–" not in text, f"long dash in {page}"


def test_the_front_page_sends_a_reader_to_every_project_page():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for page in README_LINKS:
        assert f"]({page})" in text, f"README.md has no link to {page}"


def test_the_architecture_page_has_diagrams():
    # GitHub draws a ```mermaid block as a picture; without one the page is only words.
    text = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert text.count("```mermaid") >= 3


def test_the_old_lower_case_architecture_file_is_gone():
    # docs/architecture.md and docs/ARCHITECTURE.md are ONE file on a Mac or on Windows, where
    # file names ignore case. A clone there would lose one of them. The old text now lives in
    # docs/patentflow/PIPELINE.md.
    names = [p.name for p in (ROOT / "docs").iterdir()]
    assert "architecture.md" not in names
    assert (ROOT / "docs" / "patentflow" / "PIPELINE.md").is_file()
