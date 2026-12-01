"""Mermaid-Py integration helpers.

* Imports ``mermaid`` (mermaid-py) without its IPython warning leaking onto
  stdout (which would corrupt ``--json`` CLI output).
* Provides :class:`StableFlowChart`, a mermaid-py ``FlowChart`` whose output is
  byte-for-byte deterministic: mermaid-py stores class definitions in a ``set``
  whose iteration order depends on hash randomisation, and only collects styles
  from top-level nodes (not nodes nested in subgraphs).
"""

from __future__ import annotations

import contextlib
import io
from typing import Iterator, List

with contextlib.redirect_stdout(io.StringIO()):
    import mermaid as md  # noqa: F401  (re-exported)
    from mermaid.erdiagram import Entity, ERDiagram
    from mermaid.erdiagram import Link as ERLink
    from mermaid.flowchart import FlowChart, Link, Node
    from mermaid.graph import Graph
    from mermaid.sequence import (
        Alt,
        ArrowTypes,
        Loop,
        Note,
        NotePosition,
        Participant,
        SequenceDiagram,
    )
    from mermaid.sequence import Link as SeqLink
    from mermaid.sequence import Optional as SeqOptional
    from mermaid.style import Style

MERMAID_PY_VERSION: str = getattr(md, "__version__", "unknown")


def _walk(nodes: List[Node]) -> Iterator[Node]:
    for node in nodes:
        yield node
        yield from _walk(node.sub_nodes)


class StableFlowChart(FlowChart):
    """Deterministic FlowChart (sorted class definitions, nested styles included)."""

    def _build_script(self) -> None:
        for node in _walk(self.nodes):
            self.styles.update(node.styles)
        Graph._build_script(self)
        script = f"\nflowchart {self.orientation}"
        for style in sorted(self.styles, key=lambda s: s.name):
            script += f"\n\t{style}"
        for node in self.nodes:
            script += f"\n\t{node}"
        for link in self.links:
            script += f"\n\t{link}"
        self.script += script + "\n"


__all__ = [
    "md",
    "MERMAID_PY_VERSION",
    "Graph",
    "FlowChart",
    "StableFlowChart",
    "Node",
    "Link",
    "Style",
    "ERDiagram",
    "Entity",
    "ERLink",
    "SequenceDiagram",
    "Participant",
    "SeqLink",
    "ArrowTypes",
    "Note",
    "NotePosition",
    "Alt",
    "Loop",
    "SeqOptional",
]
