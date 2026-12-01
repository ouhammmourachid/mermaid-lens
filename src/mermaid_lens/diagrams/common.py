"""Helpers shared by diagram generators."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional, Sequence

from ..model import ArchitectureModel, Component, Kind, Layer, Relation, Verification
from .builder import FlowBuilder, shape_for, style_for

MAX_NODES = 40
MAX_EDGES = 80


def label_for(comp: Component) -> Sequence[str]:
    a = comp.attrs
    if comp.kind == Kind.APP:
        return [comp.name]
    if comp.kind == Kind.CONTAINER:
        second = a.get("image") or (f"build: {a.get('build_context') or '.'}" if a.get("build_context") is not None else "")
        ports = ", ".join(str(p) for p in a.get("ports", [])[:2])
        return [comp.name, second, f"ports {ports}" if ports else ""]
    if comp.kind == Kind.TASK:
        return [comp.name + "()", "retries" if a.get("retries") else ""]
    if comp.kind == Kind.MODULE:
        return [comp.name]
    if comp.kind == Kind.INFRA:
        return [comp.name]
    return [comp.name]


def add_comp(fb: FlowBuilder, comp: Component, group: Optional[str] = None,
             label: Optional[Sequence[str]] = None) -> Optional[str]:
    return fb.node(
        comp.id,
        list(label) if label is not None else list(label_for(comp)),
        shape=shape_for(comp.kind),
        group=group,
        style=style_for(comp.kind, comp.layer),
        inferred=comp.verification != Verification.VERIFIED,
    )


def add_rel(fb: FlowBuilder, rel: Relation, label: Optional[str] = None,
            src: Optional[str] = None, dst: Optional[str] = None) -> bool:
    return fb.edge(src or rel.source, dst or rel.target, rel.label if label is None else label,
                   inferred=rel.verification != Verification.VERIFIED)


def app_for_path(model: ArchitectureModel, path: str) -> Optional[Component]:
    """The application whose ``root_dir`` most specifically contains ``path``."""
    best: Optional[Component] = None
    best_len = -1
    for app in model.of_kind(Kind.APP):
        root = app.attrs.get("root_dir") or ""
        if root == "" or path == root or path.startswith(root + "/"):
            if len(root) > best_len:
                best, best_len = app, len(root)
    return best


def module_files(comp: Component) -> List[str]:
    return list(comp.attrs.get("files", []))


def modules_by_layer(model: ArchitectureModel, layer: str) -> List[Component]:
    return [m for m in model.of_kind(Kind.MODULE) if m.layer == layer]


def routes_by_module(model: ArchitectureModel) -> Dict[str, List[Component]]:
    out: Dict[str, List[Component]] = defaultdict(list)
    for route in model.of_kind(Kind.ROUTE):
        target = next((r.target for r in model.outgoing(route.id, "handled_by")), route.group)
        if target:
            out[target].append(route)
    return out


def truncation_notes(fb: FlowBuilder) -> List[str]:
    notes = []
    if fb.dropped_nodes:
        notes.append(f"{len(fb.dropped_nodes)} node(s) omitted to keep the diagram readable "
                     f"(limit {fb.max_nodes}); see manifest.json for the full list")
    if fb.dropped_edges:
        notes.append(f"{fb.dropped_edges} edge(s) omitted (limit {fb.max_edges})")
    return notes


def short_module(comp: Component) -> str:
    path = comp.attrs.get("path") or ""
    return path.rsplit("/", 1)[-1] if path else "root"


def is_backend_module(comp: Component) -> bool:
    return comp.kind == Kind.MODULE and comp.layer == Layer.BACKEND
