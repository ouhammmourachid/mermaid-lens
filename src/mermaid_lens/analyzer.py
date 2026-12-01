"""Run the extractor pipeline over a project and post-process the model."""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Union

from . import extractors as _extractors  # noqa: F401  (registers built-in extractors)
from . import gitutils
from .extractors.base import run_extractors
from .model import ArchitectureModel, Evidence, Kind, Relation, Verification
from .scanner import ScanContext

UNSUPPORTED_LANGS = {"go": "Go", "rust": "Rust", "java": "Java", "kotlin": "Kotlin", "ruby": "Ruby", "php": "PHP",
                     "csharp": "C#", "swift": "Swift", "vue": "Vue SFC", "svelte": "Svelte"}


@dataclass
class AnalysisResult:
    root: Path
    model: ArchitectureModel
    ctx: ScanContext
    extractor_status: Dict[str, str]
    revision: Optional[str]
    branch: Optional[str]
    analyzed_at: str
    dirty_files: List[str] = field(default_factory=list)


def analyze_project(root: Union[str, Path], exclude: Iterable[str] = ()) -> AnalysisResult:
    root = Path(root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"project path does not exist or is not a directory: {root}")
    ctx = ScanContext.scan(root, exclude_globs=exclude)
    model = ArchitectureModel(name=root.name)
    status = run_extractors(ctx, model)
    _post_process(ctx, model)
    revision = gitutils.head_revision(root)
    dirty: List[str] = []
    if revision:
        changes = gitutils.changes_since(root, None)
        dirty = changes.changed_paths if changes else []
    return AnalysisResult(
        root=root,
        model=model,
        ctx=ctx,
        extractor_status=status,
        revision=revision,
        branch=gitutils.current_branch(root) if revision else None,
        analyzed_at=_dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat(),
        dirty_files=dirty,
    )


def _post_process(ctx: ScanContext, model: ArchitectureModel) -> None:
    _link_model_usage(ctx, model)
    _link_route_handlers(ctx, model)
    _link_drivers(ctx, model)
    _record_gaps(ctx, model)
    model.prune_dangling_relations()


def _link_model_usage(ctx: ScanContext, model: ArchitectureModel) -> None:
    """module --uses--> model when a module imports a model class (Python ORMs)."""
    idx = ctx.facts.get("python")
    if idx is None:
        return
    by_full = {}
    for comp in model.of_kind(Kind.MODEL):
        if comp.attrs.get("module") and comp.attrs.get("class"):
            by_full[f"{comp.attrs['module']}.{comp.attrs['class']}"] = comp
    if not by_full:
        return
    for mod in idx.code_modules():
        if mod.group is None:
            continue
        for local, full in mod.imported_names.items():
            target = by_full.get(full)
            if target is None:
                # aliases: the model module may be imported under a different source-root name
                tail = ".".join(full.split(".")[-2:])
                matches = [c for k, c in by_full.items() if k.endswith("." + tail) or k == tail]
                target = matches[0] if len(matches) == 1 else None
            if target is None or target.group == mod.group and mod.rel.endswith("models.py"):
                continue
            model.add_relation(Relation(mod.group, target.id, "uses", "uses model", Verification.VERIFIED,
                                        evidence=[Evidence(mod.rel, None, local, f"imports {full}")]))


def _link_route_handlers(ctx: ScanContext, model: ArchitectureModel) -> None:
    """route --uses/enqueues/calls--> X when the handler's call chain (AST, depth 2) reaches X."""
    if ctx.facts.get("python") is None:
        return
    from .model import slugify
    from .pycalls import CallGraph

    models_by_full = {f"{c.attrs['module']}.{c.attrs['class']}": c.id for c in model.of_kind(Kind.MODEL)
                      if c.attrs.get("module") and c.attrs.get("class")}
    tasks_by_full = {f"{c.attrs['module']}.{c.name}": c.id for c in model.of_kind(Kind.TASK) if c.attrs.get("module")}
    graph = CallGraph(ctx, models_by_full, tasks_by_full)
    for route in model.of_kind(Kind.ROUTE):
        rel, symbol = route.attrs.get("handler_file"), route.attrs.get("handler")
        if not rel or not symbol or not rel.endswith(".py"):
            continue
        summary = graph.summarize(rel, symbol)
        route.attrs["traced"] = True
        route.attrs["call_chain"] = [f"{r}:{fn}" for r, fn, _ in summary.functions][:8]
        for mid, ev in summary.models.items():
            model.add_relation(Relation(route.id, mid, "uses", "reads/writes", Verification.VERIFIED, evidence=[ev]))
        for tid, ev in summary.tasks.items():
            model.add_relation(Relation(route.id, tid, "enqueues", "enqueue", Verification.VERIFIED, evidence=[ev]))
        for system, ev in summary.externals.items():
            ext_id = f"ext:{slugify(system)}"
            if ext_id in model.components:
                model.add_relation(Relation(route.id, ext_id, "calls", "SDK", Verification.VERIFIED, evidence=[ev]))


PY_DRIVERS = {"psycopg2": "database", "psycopg": "database", "asyncpg": "database", "pymysql": "database",
              "MySQLdb": "database", "pymongo": "database", "motor": "database", "redis": "cache"}
JS_DRIVERS = {"pg": "database", "postgres": "database", "mysql2": "database", "mongoose": "database",
              "mongodb": "database", "ioredis": "cache", "redis": "cache"}


def _link_drivers(ctx: ScanContext, model: ArchitectureModel) -> None:
    """module --reads_writes/caches--> data store when it imports a raw driver (psycopg2, pg, redis...)."""
    dbs = model.of_kind(Kind.DATABASE)
    caches = model.of_kind(Kind.CACHE) + [q for q in model.of_kind(Kind.QUEUE) if q.attrs.get("technology") == "Redis"]
    targets = {"database": dbs[0] if len(dbs) == 1 else None, "cache": caches[0] if caches else None}
    py = ctx.facts.get("python")
    if py is not None:
        for mod in py.code_modules():
            for name, line in mod.external:
                kind = PY_DRIVERS.get(name.split(".")[0])
                target = targets.get(kind) if kind else None
                if mod.group and target is not None:
                    model.add_relation(Relation(mod.group, target.id, "reads_writes" if kind == "database" else "caches",
                                                name.split(".")[0], Verification.VERIFIED,
                                                evidence=[Evidence(mod.rel, line, name, "driver import")]))
    js = ctx.facts.get("javascript")
    if js is not None:
        for jf in js.files.values():
            if jf.is_test or jf.group is None:
                continue
            for spec, line in jf.packages:
                kind = JS_DRIVERS.get(spec)
                target = targets.get(kind) if kind else None
                if target is not None:
                    model.add_relation(Relation(jf.group, target.id, "reads_writes" if kind == "database" else "caches",
                                                spec, Verification.VERIFIED,
                                                evidence=[Evidence(jf.rel, line, spec, "driver import")]))


def _record_gaps(ctx: ScanContext, model: ArchitectureModel) -> None:
    for lang, count in sorted(model.languages.items()):
        if lang in UNSUPPORTED_LANGS:
            model.add_unknown("languages", f"{count} {UNSUPPORTED_LANGS[lang]} file(s) present; no extractor yet, "
                                           "so their modules and relationships are not analysed")
    if not model.of_kind(Kind.APP) and (model.languages.get("python") or model.languages.get("typescript")
                                        or model.languages.get("javascript")):
        model.add_unknown("applications", "No supported application framework detected (Django, FastAPI, Next.js, "
                                          "Express); only module-level structure is documented")
    if model.of_kind(Kind.APP) and not model.of_kind(Kind.ROUTE):
        model.add_unknown("routes", "No HTTP routes could be extracted")
    if not model.of_kind(Kind.AUTH):
        model.add_unknown("authentication", "No authentication mechanism detected in source or configuration")
    if not model.of_kind(Kind.MODEL):
        model.add_unknown("database", "No ORM models detected (Django, SQLAlchemy/SQLModel, Prisma)")
