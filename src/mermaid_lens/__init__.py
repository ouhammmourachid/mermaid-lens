"""Mermaid-Py Architecture Intelligence: design-first diagrams for AI coding agents.

An agent (guided by the ``mermaid-lens`` skill) authors the diagrams a developer draws before
building (C4, user journeys, flowcharts, state machines, sequences, ERD) into ``.mermaid/``. This package
validates, indexes, renders and retrieves them, and runs the feature design workflow. Code analysis is
left to tools like graphify.

Public API::

    from mermaid_lens import scan, write_index, get_context, project_status, new_feature, merge_feature
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

__version__ = "0.3.0"

_LAZY = {
    "scan": ("design", "scan"),
    "write_index": ("design", "write_index"),
    "get_context": ("context", "get_context"),
    "project_status": ("status", "project_status"),
    "new_feature": ("feature", "new_feature"),
    "merge_feature": ("feature", "merge"),
    "start_feature": ("feature", "start"),
    "finish_feature": ("feature", "finish"),
    "impact": ("impact", "impact"),
    "check_design": ("checks", "check_design"),
    "feature_test_plan": ("testplan", "feature_test_plan"),
    "write_drafts": ("extractors", "write_drafts"),
    "validate_script": ("validation", "validate_script"),
    "TYPES": ("catalog", "TYPES"),
}


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        module, attr = _LAZY[name]
        return getattr(import_module(f".{module}", __name__), attr)
    raise AttributeError(f"module 'mermaid_lens' has no attribute {name!r}")


__all__ = ["__version__", *_LAZY]
