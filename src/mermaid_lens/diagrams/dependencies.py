"""Dependency perspective: module-level import graph (split per top-level package when large)."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from ..model import ArchitectureModel, Component, Kind, slugify
from . import Outcome, Skipped, Tracker, generator
from .builder import FlowBuilder
from .common import MAX_EDGES, MAX_NODES, add_comp, truncation_notes


def _top(comp: Component) -> str:
    path = comp.attrs.get("path") or ""
    return path.split("/")[0] if path else "(root)"


def _graph(model: ArchitectureModel, modules: List[Component], title: str) -> tuple:
    t = Tracker(model)
    fb = FlowBuilder(title, "LR", MAX_NODES, MAX_EDGES)
    ids = {m.id for m in modules}
    for m in modules:
        lang = m.attrs.get("language", "")
        group = f"{lang}:{_top(m)}"
        fb.group(group, f"{_top(m)} ({lang})")
        t.comp(m)
        add_comp(fb, m, group, label=[m.name, f"{len(m.attrs.get('files', []))} file(s)"])
    for rel in sorted(model.relations.values(), key=lambda r: (r.source, r.target)):
        if rel.kind == "imports" and rel.source in ids and rel.target in ids:
            t.rel(rel)
            count = rel.attrs.get("count", len(rel.evidence))
            fb.edge(rel.source, rel.target, f"{count} import(s)" if count and count > 1 else "")
    return t, fb


@generator("module-dependencies")
def module_dependencies(model: ArchitectureModel) -> List[Outcome]:
    path = "dependencies/module-dependencies.mmd"
    modules = model.of_kind(Kind.MODULE)
    if len(modules) < 2:
        return [Skipped(path, "dependencies", "Fewer than two source modules; there are no inter-module dependencies")]
    if not any(r.kind == "imports" for r in model.relations.values()):
        return [Skipped(path, "dependencies", "No imports between internal modules were found")]
    desc = "Internal module dependencies extracted from import statements (Python AST, JS/TS import/require)."
    if len(modules) <= MAX_NODES:
        t, fb = _graph(model, modules, f"{model.name} - module dependencies")
        return [t.result(path, "Module dependencies", "dependencies", "flowchart", desc, fb.build().script,
                         truncation_notes(fb))]
    out: List[Outcome] = []
    by_top: Dict[str, List[Component]] = defaultdict(list)
    for m in modules:
        by_top[_top(m)].append(m)
    t = Tracker(model)
    fb = FlowBuilder(f"{model.name} - top-level dependencies", "LR", MAX_NODES, MAX_EDGES)
    for top, items in sorted(by_top.items()):
        fb.node(f"top:{top}", [top, f"{len(items)} module(s)"])
        for m in items:
            t.comp(m)
    for rel in model.relations.values():
        if rel.kind != "imports":
            continue
        a, b = model.get(rel.source), model.get(rel.target)
        if a and b and _top(a) != _top(b):
            t.rel(rel)
            fb.edge(f"top:{_top(a)}", f"top:{_top(b)}", "")
    out.append(t.result(path, "Module dependencies (overview)", "dependencies", "flowchart",
                        desc + " Split per top-level directory under dependencies/.", fb.build().script,
                        truncation_notes(fb)))
    for top, items in sorted(by_top.items()):
        if len(items) < 2:
            continue
        t2, fb2 = _graph(model, items, f"{top} module dependencies")
        if fb2.edges:
            out.append(t2.result(f"dependencies/{slugify(top)}.mmd", f"Dependencies inside {top}", "dependencies",
                                 "flowchart", desc, fb2.build().script, truncation_notes(fb2)))
    return out
