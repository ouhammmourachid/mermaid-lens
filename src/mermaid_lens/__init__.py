"""Mermaid-Py Architecture Intelligence.

Analyse a software project deterministically, generate an evidence-backed
``.mermaid/`` architecture directory with Mermaid-Py, and retrieve compact,
topic-specific context for AI coding agents.

Public API::

    from mermaid_lens import analyze_project, init_docs, update_docs, get_context, project_status
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

__version__ = "0.1.0"

_LAZY = {
    "analyze_project": ("analyzer", "analyze_project"),
    "init_docs": ("generator", "init_docs"),
    "update_docs": ("updater", "update_docs"),
    "get_context": ("context", "get_context"),
    "project_status": ("status", "project_status"),
    "ArchitectureModel": ("model", "ArchitectureModel"),
    "Component": ("model", "Component"),
    "Relation": ("model", "Relation"),
    "Evidence": ("model", "Evidence"),
    "Verification": ("model", "Verification"),
}


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        module, attr = _LAZY[name]
        return getattr(import_module(f".{module}", __name__), attr)
    raise AttributeError(f"module 'mermaid_lens' has no attribute {name!r}")


__all__ = ["__version__", *_LAZY]
