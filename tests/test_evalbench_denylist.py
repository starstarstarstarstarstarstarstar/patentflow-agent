"""The deny-list: private examining material must never be tracked by git.

The first tests plant forbidden material in a temporary folder and check the scanner catches
it. Without them, a scanner that finds nothing would look the same as a scanner that is broken.
The last two scan the real repository.
"""

from pathlib import Path

import pytest

from evalbench.denylist import (
    check_path,
    load_private_terms,
    scan_tree,
    tracked_files,
)

ROOT = Path(__file__).resolve().parents[1]

# A made-up application number, used only to test the matching. It is not a real docket entry.
FAKE = "99123456"


def private_list(tmp_path, *terms):
    path = tmp_path / "private.txt"
    path.write_text("# comment\n\n" + "\n".join(terms) + "\n", encoding="utf-8")
    return load_private_terms(path)


def test_forbidden_file_names_and_folders_are_caught():
    assert check_path("CLAUDE.md")
    assert check_path("docs/CLAUDE.archive.md")
    assert check_path("notes/Patent-Docket/action.txt")
    assert check_path("out/EXAMINER_NOTE.md")
    assert check_path(".claude/settings.json")
    assert check_path("src/evalbench/schema.py") == []
    assert check_path("README.md") == []


def test_an_application_number_is_caught_however_it_is_written(tmp_path):
    terms = private_list(tmp_path, FAKE)
    for spelling in ("99123456", "99/123,456", "99/123456", "99 / 123,456"):
        (tmp_path / "note.md").write_text(f"see application {spelling} for details\n")
        found = scan_tree(tmp_path, ["note.md"], terms)
        assert len(found) == 1, spelling
        assert found[0].where == "note.md:1"


def test_a_finding_never_repeats_the_private_term(tmp_path):
    terms = private_list(tmp_path, FAKE, "Jane Example")
    (tmp_path / "note.md").write_text("first line\nreviewed by jane example\n99/123,456\n")
    found = scan_tree(tmp_path, ["note.md"], terms)
    assert [f.where for f in found] == ["note.md:2", "note.md:3"]
    for f in found:
        assert FAKE not in str(f) and "123,456" not in str(f) and "jane" not in str(f).lower()
        assert "private list line" in f.rule  # points at the private file instead


def test_a_longer_number_that_contains_it_does_not_match(tmp_path):
    terms = private_list(tmp_path, FAKE)
    (tmp_path / "data.json").write_text('{"id": 1991234567, "date": 20991234560}\n')
    assert scan_tree(tmp_path, ["data.json"], terms) == []


def test_a_short_number_matches_only_on_its_own(tmp_path):
    # A four-digit term (the shape of an art unit number) must be caught when it stands alone,
    # and must NOT fire inside a longer number such as an application number that happens to
    # contain the same four digits. A plain substring match would flag every such application.
    terms = private_list(tmp_path, "9876")
    (tmp_path / "a.py").write_text("SEED = 9876\n(the unit 9876).\n")
    (tmp_path / "b.json").write_text('{"application": "19876543", "n": 98765}\n')
    assert [f.where for f in scan_tree(tmp_path, ["a.py"], terms)] == ["a.py:1", "a.py:2"]
    assert scan_tree(tmp_path, ["b.json"], terms) == []


def test_private_note_markers_in_text_are_caught(tmp_path):
    (tmp_path / "readme.md").write_text("files are in ~/Documents/patent-docket/\n")
    found = scan_tree(tmp_path, ["readme.md"], None)
    assert len(found) == 1 and "patent-docket" in found[0].rule


def test_a_missing_private_list_is_none_not_empty(tmp_path):
    assert load_private_terms(tmp_path / "absent.txt") is None


# ---------------------------------------------------------------- the real repository


def test_repository_has_no_forbidden_paths_or_markers():
    files = tracked_files(ROOT)
    if files is None:
        pytest.skip("not a git checkout")
    found = scan_tree(ROOT, files, private=None)
    assert found == [], "\n".join(str(f) for f in found)


def test_repository_has_no_private_terms():
    files = tracked_files(ROOT)
    if files is None:
        pytest.skip("not a git checkout")
    terms = load_private_terms()
    if terms is None:
        pytest.skip("private deny-list not present on this machine (expected in CI)")
    found = scan_tree(ROOT, files, terms, generic=False)
    assert found == [], "\n".join(str(f) for f in found)
