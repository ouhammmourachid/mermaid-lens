"""Architecture perspective: system context, containers, backend/frontend components, infrastructure."""

from __future__ import annotations

import posixpath
from collections import defaultdict
from typing import Dict, List, Optional

from ..grouping import role_of
from ..model import ArchitectureModel, Component, Kind, Layer, Verification, slugify
from . import Outcome, Skipped, Tracker, generator
from .builder import FlowBuilder
from .common import (
    MAX_EDGES,
    MAX_NODES,
    add_comp,
    add_rel,
    app_for_path,
    is_backend_module,
    modules_by_layer,
    routes_by_module,
    truncation_notes,
)

FLOW = "flowchart"


def _frameworks(model: ArchitectureModel) -> str:
    names = [t.name for t in model.techs("framework") if t.name not in ("React",)]
    return ", ".join(names[:4])


# --------------------------------------------------------------------------- system context
@generator("system-context")
def system_context(model: ArchitectureModel) -> List[Outcome]:
    path = "architecture/system-context.mmd"
    externals = model.of_kind(Kind.EXTERNAL)
    if not externals:
        return [Skipped(path, "architecture", "No external systems (third-party APIs, SaaS, cloud services) were "
                                               "detected, so a system-context view would only show the system itself")]
    t = Tracker(model)
    fb = FlowBuilder(f"{model.name} - system context", "LR", MAX_NODES, MAX_EDGES)
    has_ui = bool(model.of_kind(Kind.PAGE))
    has_api = bool(model.of_kind(Kind.ROUTE))
    sys_label = [model.name, _frameworks(model)]
    fb.node("system", sys_label, style="app")
    if has_ui or has_api:
        fb.node("actor:user", ["User", "browser" if has_ui else "API client"], shape="round-edge", style="actor",
                inferred=True)
        fb.edge("actor:user", "system", "HTTPS", inferred=True)
    if any(r.attrs.get("handler") == "Django admin site" for r in model.of_kind(Kind.ROUTE)):
        fb.node("actor:admin", ["Staff / admin"], shape="round-edge", style="actor", inferred=True)
        fb.edge("actor:admin", "system", "Django admin", inferred=True)
    for ext in externals:
        t.comp(ext)
        add_comp(fb, ext)
        rels = [r for r in model.incoming(ext.id) if r.kind in ("calls", "delegates_to")]
        for r in rels:
            t.rel(r)
        verified = any(r.verification == Verification.VERIFIED for r in rels)
        via = sorted({r.label for r in rels if r.label}) or [ext.attrs.get("via", "")]
        fb.edge("system", ext.id, "/".join(v for v in via if v), inferred=not verified)
    for app in model.of_kind(Kind.APP):
        t.comp(app)
    return [t.result(path, "System context", "architecture", FLOW,
                     "The system as a black box, its users and the external systems it talks to.",
                     fb.build().script, truncation_notes(fb))]


# --------------------------------------------------------------------------- containers
@generator("containers")
def containers(model: ArchitectureModel) -> List[Outcome]:
    path = "architecture/containers.mmd"
    t = Tracker(model)
    fb = FlowBuilder(f"{model.name} - containers", "LR", MAX_NODES, MAX_EDGES)
    services = model.of_kind(Kind.CONTAINER)
    if services and any(s.attrs.get("compose_file") for s in services):
        fb.group("runtime", "Application containers")
        fb.group("data", "Data stores")
        fb.group("edge", "Edge")
        for svc in services:
            role = svc.attrs.get("role")
            group = "data" if role in ("database", "cache", "queue") else "edge" if role == "infra" else "runtime"
            t.comp(svc)
            add_comp(fb, svc, group)
        for rel in model.relations.values():
            if rel.kind in ("depends_on", "connects_to", "proxies") and fb.has(rel.source) and fb.has(rel.target):
                t.rel(rel)
                add_rel(fb, rel, rel.label if rel.kind != "depends_on" else "depends on")
        _ports_actor(model, fb, services)
        _container_externals(model, fb, t, services)
        desc = "Runtime containers from docker-compose and how they connect (depends_on, env URLs, proxies)."
    else:
        nodes = model.of_kind(Kind.APP, Kind.WORKER, Kind.SCHEDULER, Kind.DATABASE, Kind.CACHE, Kind.QUEUE)
        if len(nodes) < 2:
            return [Skipped(path, "architecture", "Fewer than two deployable units (apps, workers, data stores) were "
                                                   "detected and no docker-compose file exists")]
        for comp in nodes:
            t.comp(comp)
            add_comp(fb, comp)
        for rel in model.relations.values():
            if fb.has(rel.source) and fb.has(rel.target) and rel.kind in (
                "reads_writes", "consumes", "caches", "shares_code", "publishes"
            ):
                t.rel(rel)
                add_rel(fb, rel)
        # producers are modules: lift module -> queue edges to the owning app
        for rel in model.relations.values():
            if rel.kind == "publishes" and fb.has(rel.target):
                src = model.get(rel.source)
                path_ = (src.attrs.get("path") if src else None) or ""
                app = app_for_path(model, path_) if src and src.kind == Kind.MODULE else None
                if app and fb.has(app.id):
                    t.rel(rel)
                    add_rel(fb, rel, "enqueue", src=app.id)
        if model.of_kind(Kind.PAGE, Kind.ROUTE):
            target = next((a.id for a in model.of_kind(Kind.APP) if a.layer == Layer.FRONTEND), None) or next(
                (a.id for a in model.of_kind(Kind.APP)), None)
            if target:
                fb.node("actor:user", ["User"], shape="round-edge", style="actor", inferred=True)
                fb.edge("actor:user", target, "HTTPS", inferred=True)
        for ext in model.of_kind(Kind.EXTERNAL):
            for rel in model.incoming(ext.id, "calls"):
                src = model.get(rel.source)
                app = app_for_path(model, (src.attrs.get("path") or "")) if src and src.kind == Kind.MODULE else None
                if app and fb.has(app.id):
                    t.comp(ext)
                    add_comp(fb, ext)
                    t.rel(rel)
                    add_rel(fb, rel, src=app.id)
        if not fb.edges:
            return [Skipped(path, "architecture", "Deployable units were found but no verified connections between them")]
        desc = "Deployable units (applications, workers, data stores) and how they communicate."
    return [t.result(path, "Containers", "architecture", FLOW, desc, fb.build().script, truncation_notes(fb))]


def _ports_actor(model: ArchitectureModel, fb: FlowBuilder, services: List[Component]) -> None:
    public = [s for s in services if s.attrs.get("ports") and s.attrs.get("role") in ("app", "infra")]
    proxies = [s for s in public if s.attrs.get("role") == "infra"]
    for svc in proxies or public:
        fb.node("actor:user", ["User"], shape="round-edge", style="actor", inferred=True)
        fb.edge("actor:user", svc.id, f"HTTP :{str(svc.attrs['ports'][0]).split(':')[0]}", inferred=False)


def _container_externals(model: ArchitectureModel, fb: FlowBuilder, t: Tracker, services: List[Component]) -> None:
    runs: Dict[str, List[str]] = defaultdict(list)  # app/worker id -> container ids
    for rel in model.relations.values():
        if rel.kind == "runs" and fb.has(rel.source):
            runs[rel.target].append(rel.source)
    for ext in model.of_kind(Kind.EXTERNAL):
        for rel in model.incoming(ext.id, "calls"):
            src = model.get(rel.source)
            if src is None:
                continue
            owners: List[str] = []
            if src.kind == Kind.TASK:
                owners = runs.get("worker:celery", [])
            elif src.kind == Kind.MODULE:
                ev_file = rel.evidence[0].file if rel.evidence else ""
                if role_of(ev_file) == "Tasks" and runs.get("worker:celery"):
                    owners = runs["worker:celery"]
                else:
                    app = app_for_path(model, src.attrs.get("path") or "")
                    owners = runs.get(app.id, []) if app else []
                if not owners:  # fall back to the container whose build context contains the module
                    mpath = src.attrs.get("path") or ""
                    owners = [s.id for s in services if s.attrs.get("build_context")
                              and (mpath == s.attrs["build_context"] or mpath.startswith(s.attrs["build_context"] + "/"))]
            for owner in owners:
                t.comp(ext)
                add_comp(fb, ext, None)
                t.rel(rel)
                fb.edge(owner, ext.id, rel.label or "calls", inferred=True)


# --------------------------------------------------------------------------- backend components
def _role_graph(model: ArchitectureModel, modules: List[Component], fb: FlowBuilder, t: Tracker,
                nest_under: Optional[str] = None) -> None:
    file_role: Dict[str, str] = {}
    routes = routes_by_module(model)
    for mod in modules:
        t.comp(mod)
        gid = mod.id
        fb.group(gid, mod.name, parent=nest_under)
        roles: Dict[str, List[str]] = mod.attrs.get("roles", {})
        t.source(*[f for files in roles.values() for f in files])
        for role, files in sorted(roles.items()):
            key = f"role:{mod.id}:{role}"
            names = sorted({posixpath.basename(f) for f in files})
            extra = ""
            if role in ("API", "Routing") and routes.get(mod.id):
                extra = f"{len(routes[mod.id])} route(s)"
            label = [role, ", ".join(names[:3]) + (" …" if len(names) > 3 else ""), extra]
            style = "data" if role == "Models" else "async" if role == "Tasks" else "app"
            fb.node(key, label, group=gid, style=style)
            for f in files:
                file_role[f] = key
    for src_file, targets in sorted(model.file_imports.items()):
        src = file_role.get(src_file)
        if not src:
            continue
        for tgt_file in targets:
            dst = file_role.get(tgt_file)
            if dst and dst != src:
                fb.edge(src, dst, "")
    # attach data stores, queues and externals to the role that touches them
    for rel in model.relations.values():
        src_comp = model.get(rel.source)
        tgt = model.get(rel.target)
        if src_comp is None or tgt is None:
            continue
        if rel.kind == "calls" and tgt.kind == Kind.EXTERNAL and src_comp in modules:
            ev_file = rel.evidence[0].file if rel.evidence else None
            role_key = file_role.get(ev_file or "")
            if role_key:
                t.comp(tgt)
                add_comp(fb, tgt)
                t.rel(rel)
                add_rel(fb, rel, src=role_key)
        if rel.kind == "publishes" and tgt.kind == Kind.QUEUE and src_comp in modules:
            ev_file = rel.evidence[0].file if rel.evidence else None
            role_key = file_role.get(ev_file or "")
            if role_key:
                t.comp(tgt)
                add_comp(fb, tgt)
                t.rel(rel)
                add_rel(fb, rel, "enqueue", src=role_key)
    dbs = model.of_kind(Kind.DATABASE)
    for mod in modules:
        if "Models" in mod.attrs.get("roles", {}) and dbs:
            for db in dbs[:1]:
                t.comp(db)
                add_comp(fb, db)
                fb.edge(f"role:{mod.id}:Models", db.id, "ORM", inferred=db.verification != Verification.VERIFIED)


@generator("backend-components")
def backend_components(model: ArchitectureModel) -> List[Outcome]:
    path = "architecture/backend-components.mmd"
    modules = [m for m in model.of_kind(Kind.MODULE) if is_backend_module(m)]
    if not modules:
        return [Skipped(path, "architecture", "No backend source modules were detected")]
    role_count = sum(len(m.attrs.get("roles", {})) for m in modules)
    if role_count <= MAX_NODES - 6:
        t = Tracker(model)
        fb = FlowBuilder(f"{model.name} - backend components", "LR", MAX_NODES, MAX_EDGES)
        _role_graph(model, modules, fb, t)
        return [t.result(path, "Backend components", "architecture", FLOW,
                         "Backend modules split into architectural roles (API, services, models, tasks...) with "
                         "their verified import relationships, data stores and integrations.",
                         fb.build().script, truncation_notes(fb))]
    # large project: overview + one diagram per module
    out: List[Outcome] = []
    t = Tracker(model)
    fb = FlowBuilder(f"{model.name} - backend components overview", "LR", MAX_NODES, MAX_EDGES)
    for mod in modules:
        t.comp(mod)
        roles = ", ".join(sorted(mod.attrs.get("roles", {})))
        add_comp(fb, mod, label=[mod.name, roles])
    for rel in model.relations.values():
        if rel.kind == "imports" and fb.has(rel.source) and fb.has(rel.target):
            t.rel(rel)
            add_rel(fb, rel, "")
    out.append(t.result(path, "Backend components (overview)", "architecture", FLOW,
                        "Backend modules and their verified import relationships. Each module has a detailed "
                        "diagram under architecture/backend/.", fb.build().script, truncation_notes(fb)))
    for mod in modules:
        t2 = Tracker(model)
        fb2 = FlowBuilder(f"{mod.name} components", "LR", MAX_NODES, MAX_EDGES)
        _role_graph(model, [mod], fb2, t2)
        out.append(t2.result(f"architecture/backend/{slugify(mod.name)}.mmd", f"Backend module {mod.name}",
                             "architecture", FLOW, f"Roles inside {mod.name} and what they depend on.",
                             fb2.build().script, truncation_notes(fb2)))
    return out


# --------------------------------------------------------------------------- frontend components
@generator("frontend-components")
def frontend_components(model: ArchitectureModel) -> List[Outcome]:
    path = "architecture/frontend-components.mmd"
    pages = model.of_kind(Kind.PAGE)
    fe_modules = modules_by_layer(model, Layer.FRONTEND)
    if not pages and not fe_modules:
        return [Skipped(path, "architecture", "No frontend application (pages, UI components) was detected")]
    t = Tracker(model)
    fb = FlowBuilder(f"{model.name} - frontend components", "LR", MAX_NODES, MAX_EDGES)
    fb.group("pages", "Pages / routes")
    fb.group("ui", "UI & client modules")
    fb.group("api", "API route handlers")
    file_node: Dict[str, str] = {}
    for page in pages:
        t.comp(page)
        add_comp(fb, page, "pages", label=[page.name, page.attrs.get("file", "").rsplit("/", 1)[-1]])
        file_node[page.attrs.get("file", "")] = page.id
    api_routes = [r for r in model.of_kind(Kind.ROUTE) if r.attrs.get("framework") == "Next.js"]
    for route in api_routes:
        t.comp(route)
        add_comp(fb, route, "api")
        file_node[route.attrs.get("handler_file", "")] = route.id
    page_files = set(file_node)
    for mod in fe_modules + [m for m in model.of_kind(Kind.MODULE) if m.layer == Layer.BACKEND
                             and m.attrs.get("language") in ("typescript", "javascript")]:
        files = [f for f in mod.attrs.get("files", []) if f not in page_files
                 and not posixpath.basename(f).startswith(("layout.", "loading.", "error.", "not-found."))]
        if not files:
            continue
        t.comp(mod)
        add_comp(fb, mod, "ui", label=[mod.name, f"{len(files)} file(s)"])
        for f in files:
            file_node.setdefault(f, mod.id)
    for src_file, targets in sorted(model.file_imports.items()):
        src = file_node.get(src_file)
        if not src:
            continue
        for tgt in targets:
            dst = file_node.get(tgt)
            if dst and dst != src:
                fb.edge(src, dst, "imports")
    for rel in model.relations.values():
        if rel.kind == "calls" and fb.has(rel.source) and fb.has(rel.target):
            t.rel(rel)
            add_rel(fb, rel, "fetch")
    for comp in model.of_kind(Kind.MIDDLEWARE, Kind.AUTH):
        if comp.layer != Layer.FRONTEND:
            continue
        t.comp(comp)
        add_comp(fb, comp)
        for rel in model.relations_of(comp.id):
            other = rel.target if rel.source == comp.id else rel.source
            if rel.kind in ("enforces", "endpoint", "delegates_to"):
                tgt = model.get(other)
                if tgt is not None and tgt.kind == Kind.EXTERNAL:
                    t.comp(tgt)
                    add_comp(fb, tgt)
                t.rel(rel)
                add_rel(fb, rel)
    for rel in model.relations.values():
        if rel.kind == "uses" and fb.has(rel.source) and rel.target.startswith("model:"):
            tgt = model.get(rel.target)
            if tgt is not None:
                fb.node("data:models", ["Data models", "(see data/database-erd.mmd)"], shape="cylindrical", style="data")
                t.rel(rel)
                fb.edge(rel.source, "data:models", "ORM")
    return [t.result(path, "Frontend components", "architecture", FLOW,
                     "Pages, UI modules and API route handlers of the frontend application with verified imports "
                     "and inferred fetch() calls.", fb.build().script, truncation_notes(fb))]


# --------------------------------------------------------------------------- infrastructure
@generator("infrastructure")
def infrastructure(model: ArchitectureModel) -> List[Outcome]:
    path = "architecture/infrastructure.mmd"
    containers_ = model.of_kind(Kind.CONTAINER)
    infra = model.of_kind(Kind.INFRA)
    ci = model.of_kind(Kind.CI)
    if not containers_ and not infra and not ci:
        return [Skipped(path, "architecture", "No Docker, docker-compose, cloud (AWS) or CI/CD configuration found")]
    t = Tracker(model)
    fb = FlowBuilder(f"{model.name} - infrastructure", "TB", MAX_NODES, MAX_EDGES)
    if containers_:
        fb.group("docker", "Docker / Compose")
        for c in containers_:
            t.comp(c)
            volumes = c.attrs.get("volumes") or []
            add_comp(fb, c, "docker", label=[c.name, c.attrs.get("image") or f"Dockerfile: {c.attrs.get('dockerfile') or '?'}",
                                             ("volumes: " + ", ".join(volumes[:2])) if volumes else ""])
    if infra:
        sources = sorted({c.attrs.get("source", "cloud") for c in infra})
        fb.group("aws", "AWS (" + ", ".join(sources) + ")")
        for c in infra:
            t.comp(c)
            add_comp(fb, c, "aws")
    if ci:
        fb.group("cicd", "CI/CD")
        for c in ci:
            t.comp(c)
            stages = c.attrs.get("stages") or []
            add_comp(fb, c, "cicd", label=[c.name, " → ".join(stages) if stages else ""])
    for rel in model.relations.values():
        if fb.has(rel.source) and fb.has(rel.target) and rel.kind in (
            "depends_on", "proxies", "references", "deploys", "connects_to"
        ):
            t.rel(rel)
            add_rel(fb, rel, rel.label if rel.kind != "depends_on" else "depends on")
    for rel in model.relations.values():
        if rel.kind == "provisioned_as" and fb.has(rel.target):
            src = model.get(rel.source)
            if src is not None:
                t.comp(src)
                add_comp(fb, src)
                t.rel(rel)
                add_rel(fb, rel, "provisioned as")
    return [t.result(path, "Infrastructure", "architecture", FLOW,
                     "Deployment-level view: containers, cloud resources and CI/CD pipelines.",
                     fb.build().script, truncation_notes(fb))]
