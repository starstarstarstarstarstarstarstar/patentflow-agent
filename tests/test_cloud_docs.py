"""The service's documents: plain punctuation, and a route table that matches the code."""

from __future__ import annotations

import re
from pathlib import Path

from test_cloud_access import api_routes

DOCS = Path(__file__).resolve().parents[1] / "docs" / "cloud"


def test_the_docs_use_no_long_dashes():
    pages = sorted(DOCS.glob("*.md"))
    assert pages, "docs/cloud has no page"
    for path in pages:
        text = path.read_text(encoding="utf-8")
        assert "—" not in text and "–" not in text, f"long dash in {path.name}"


def test_the_spec_lists_exactly_the_routes_the_service_has(cloud):
    spec = (DOCS / "SPEC.md").read_text(encoding="utf-8")
    written = set(re.findall(r"^\| `(GET|POST|PATCH|DELETE|PUT) (/[^`]*)` \|", spec, flags=re.M))
    assert written == set(api_routes(cloud.app))
