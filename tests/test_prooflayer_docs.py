"""The ProofLayer specification must not fall behind the code it describes."""

from pathlib import Path

import prooflayer.models as models
from prooflayer.interfaces import INTERFACES

DOCS = Path(__file__).resolve().parents[1] / "docs" / "prooflayer"
SPEC = (DOCS / "SPEC.md").read_text(encoding="utf-8")


def test_the_spec_names_every_interface():
    missing = [i.__name__ for i in INTERFACES if f"`{i.__name__}`" not in SPEC]
    assert missing == [], f"interfaces in the code but not in SPEC.md: {missing}"


def test_the_spec_names_every_model():
    # A model added to the code without a line in the specification fails here.
    names = [
        name
        for name, thing in vars(models).items()
        if isinstance(thing, type) and issubclass(thing, models.Model) and thing is not models.Model
    ]
    assert len(names) >= 20
    missing = [name for name in names if f"`{name}`" not in SPEC]
    assert missing == [], f"models in the code but not in SPEC.md: {missing}"


def test_the_docs_use_no_long_dashes():
    # House rule for these docs (CONTRACT rule 8): plain punctuation only.
    for path in sorted(DOCS.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        assert "—" not in text and "–" not in text, f"long dash in {path.name}"
