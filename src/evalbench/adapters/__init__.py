"""Adapters: the one doorway between the harness and a system under test.

`load_adapter` finds an adapter by name. It imports the adapter's module only when asked for
it, so running the harness with another adapter never loads the application at all.
"""

from __future__ import annotations

import importlib

from evalbench.adapters.base import Adapter, AdapterError

# Short names for the adapters that ship with the package: name -> "module:Class".
# The value is plain text on purpose. Writing a normal import statement here would load the
# application for every user of the harness, including users who never test that application.
BUILT_IN = {"patentflow": "evalbench.adapters.patentflow:PatentFlowAdapter"}


def load_adapter(spec: str) -> Adapter:
    """Build an adapter from a short name ("patentflow") or from "some.module:ClassName"."""
    target = BUILT_IN.get(spec, spec)
    module_name, _, class_name = target.partition(":")
    if not class_name:
        known = ", ".join(sorted(BUILT_IN))
        raise AdapterError(f"unknown adapter '{spec}': use one of [{known}] or 'module:Class'")
    try:
        cls = getattr(importlib.import_module(module_name), class_name)
    except (ImportError, AttributeError) as e:
        raise AdapterError(f"cannot load adapter '{spec}': {e}") from e
    adapter = cls()
    if not isinstance(adapter, Adapter):
        raise AdapterError(f"'{spec}' is not an evalbench Adapter")
    return adapter


__all__ = ["BUILT_IN", "Adapter", "AdapterError", "load_adapter"]
