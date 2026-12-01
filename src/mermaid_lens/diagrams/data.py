"""Data perspective: entity-relationship diagram(s) and data flow."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from ..model import ArchitectureModel, Component, Kind, Relation, slugify
from . import Outcome, Skipped, Tracker, generator
from .builder import ErBuilder, FlowBuilder
from .common import MAX_EDGES, MAX_NODES, add_comp, add_rel, routes_by_module, truncation_notes

ER_KINDS = {"foreign_key": None, "one_to_one": "one-to-one", "many_to_many": "many-to-many", "relationship": None}
MAX_ENTITIES = 25


def _er_relations(model: ArchitectureModel) -> List[Relation]:
    return [r for r in model.relations.values() if r.kind in ER_KINDS
            and r.source.startswith("model:") and r.target.startswith("model:")]


def _domain_of(comp: Component) -> str:
    return comp.attrs.get("app_label") or (comp.group or "").split("/")[-1] or "models"


def _erd(model: ArchitectureModel, models: List[Component], title: str, path: str, description: str) -> Outcome:
    t = Tracker(model)
    er = ErBuilder(title, max_entities=MAX_ENTITIES + 10)
    keys = {m.id for m in models}
    names: Dict[str, int] = defaultdict(int)
    for m in models:
        names[m.name] += 1
    for m in sorted(models, key=lambda c: (c.attrs.get("builtin") is not None, c.id)):
        t.comp(m)
        name = m.name if names[m.name] == 1 else f"{_domain_of(m)}_{m.name}"
        er.entity(m.id, name, m.attrs.get("fields", []))
    rels = _er_relations(model)
    for r in rels:
        if r.source in keys or r.target in keys:
            for end in (r.source, r.target):
                if end not in er.entities:  # cross-domain stub
                    other = model.get(end)
                    if other is not None:
                        t.comp(other)
                        er.entity(end, f"{_domain_of(other)}_{other.name}" if names.get(other.name) else other.name,
                                  [f for f in other.attrs.get("fields", []) if f.get("pk")][:1])
            card = r.attrs.get("cardinality") or ER_KINDS.get(r.kind) or "many-to-one"
            if er.link(r.source, r.target, card, r.label or r.attrs.get("field", "")):
                t.rel(r)
    notes = []
    if er.dropped:
        notes.append(f"{len(er.dropped)} entities omitted (limit); split by domain recommended")
    builtin = [m.name for m in models if m.attrs.get("builtin")]
    if builtin:
        notes.append("Framework-provided entities shown with their primary key only: " + ", ".join(builtin))
    return t.result(path, title, "data", "erDiagram", description, er.build().script, notes)


@generator("database-erd")
def database_erd(model: ArchitectureModel) -> List[Outcome]:
    path = "data/database-erd.mmd"
    models = model.of_kind(Kind.MODEL)
    if not models:
        return [Skipped(path, "data", "No ORM models (Django, SQLAlchemy/SQLModel, Prisma) were detected")]
    orms = sorted({m.attrs.get("orm", "ORM") for m in models})
    if len(models) <= MAX_ENTITIES:
        return [_erd(model, models, "Database ERD", path,
                     f"Entities and relationships extracted from {', '.join(orms)} model definitions.")]
    out: List[Outcome] = []
    by_domain: Dict[str, List[Component]] = defaultdict(list)
    for m in models:
        by_domain[_domain_of(m)].append(m)
    t = Tracker(model)
    fb = FlowBuilder("Database domains overview", "LR", MAX_NODES, MAX_EDGES)
    for domain, items in sorted(by_domain.items()):
        fb.node(f"domain:{domain}", [domain, f"{len(items)} entities"], shape="cylindrical", style="data")
        out.append(_erd(model, items, f"ERD {domain}", f"data/erd/{slugify(domain)}.mmd",
                        f"Entities of the {domain} domain (cross-domain references shown as stubs)."))
    for r in _er_relations(model):
        a, b = model.get(r.source), model.get(r.target)
        if a and b and _domain_of(a) != _domain_of(b):
            t.rel(r)
            fb.edge(f"domain:{_domain_of(a)}", f"domain:{_domain_of(b)}", "references")
    for m in models:
        t.comp(m)
    out.insert(0, t.result(path, "Database ERD (domain overview)", "data", "flowchart",
                           "Too many entities for one ERD: domains and cross-domain references. Per-domain ERDs are "
                           "under data/erd/.", fb.build().script, truncation_notes(fb)))
    return out


@generator("data-flow")
def data_flow(model: ArchitectureModel) -> List[Outcome]:
    path = "data/data-flow.mmd"
    models = model.of_kind(Kind.MODEL)
    queues = model.of_kind(Kind.QUEUE)
    routes = routes_by_module(model)
    if not models and not queues:
        return [Skipped(path, "data", "No persisted models or message queues detected; there is no data flow to show")]
    if not routes and not model.of_kind(Kind.TASK):
        return [Skipped(path, "data", "Data stores exist but no HTTP routes or background tasks write to them")]
    t = Tracker(model)
    fb = FlowBuilder(f"{model.name} - data flow", "LR", MAX_NODES, MAX_EDGES)
    fb.node("actor:client", ["Client"], shape="round-edge", style="actor", inferred=True)
    fb.group("api", "HTTP entry points")
    fb.group("logic", "Application modules")
    fb.group("data", "Persistence")
    fb.group("async", "Asynchronous processing")
    models_by_module: Dict[str, List[Component]] = defaultdict(list)
    for rel in model.relations.values():
        if rel.kind == "uses" and rel.target.startswith("model:"):
            models_by_module[rel.source].append(model.components[rel.target])
    for mod_id, mod_routes in sorted(routes.items()):
        mod = model.get(mod_id)
        if mod is None:
            continue
        key = f"api:{mod_id}"
        fb.node(key, [f"{mod.name} endpoints", f"{len(mod_routes)} route(s)"], shape="stadium-shape", group="api",
                style="app")
        for r in mod_routes:
            t.comp(r)
        fb.edge("actor:client", key, "HTTP", inferred=True)
        t.comp(mod)
        add_comp(fb, mod, "logic")
        fb.edge(key, mod_id, "handled by")
    for mod_id, used in sorted(models_by_module.items()):
        mod = model.get(mod_id)
        if mod is None or mod.kind not in (Kind.MODULE, Kind.TASK):
            continue
        if mod.kind == Kind.MODULE:
            t.comp(mod)
            add_comp(fb, mod, "logic")
        else:
            t.comp(mod)
            add_comp(fb, mod, "async")
        for m in sorted({c.id: c for c in used}.values(), key=lambda c: c.id):
            t.comp(m)
            add_comp(fb, m, "data", label=[m.name, m.attrs.get("orm", "")])
            for rel in model.relations.values():
                if rel.kind == "uses" and rel.source == mod_id and rel.target == m.id:
                    t.rel(rel)
                    add_rel(fb, rel, "reads/writes")
    for db in model.of_kind(Kind.DATABASE):
        t.comp(db)
        add_comp(fb, db, "data")
        for rel in model.incoming(db.id, "stored_in"):
            if fb.has(rel.source):
                t.rel(rel)
                add_rel(fb, rel, "")
    for rel in model.relations.values():
        src, tgt = model.get(rel.source), model.get(rel.target)
        if src is None or tgt is None:
            continue
        if rel.kind in ("publishes", "consumes", "executes", "enqueues", "schedules") or (
            rel.kind == "calls" and tgt.kind == Kind.EXTERNAL
        ):
            for comp in (src, tgt):
                if not fb.has(comp.id):
                    group = "async" if comp.kind in (Kind.QUEUE, Kind.WORKER, Kind.TASK, Kind.SCHEDULER) else \
                        "logic" if comp.kind == Kind.MODULE else None
                    t.comp(comp)
                    add_comp(fb, comp, group)
            t.rel(rel)
            add_rel(fb, rel)
    if len(fb.nodes) < 3:
        return [Skipped(path, "data", "Not enough connected components to describe a data flow")]
    return [t.result(path, "Data flow", "data", "flowchart",
                     "How requests and background jobs move data between entry points, application modules, "
                     "persistence, queues and external systems.", fb.build().script, truncation_notes(fb))]
