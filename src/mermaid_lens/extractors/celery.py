"""Celery: app, broker, tasks (incl. retry policy), enqueue call sites, beat schedule."""

from __future__ import annotations

import ast
import re
from typing import Dict, List, Optional, Tuple

from .. import pyast
from ..knowledge import PY_INTEGRATIONS
from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification, slugify
from ..scanner import ScanContext
from .base import Extractor, register
from .manifests import get_deps
from .python import PyIndex, PyModule, get_py_index

TASK_DECORATORS = {"task", "shared_task", "periodic_task"}
ENQUEUE_METHODS = {"delay", "apply_async", "s", "si", "signature"}
RETRY_OPTIONS = {"autoretry_for", "max_retries", "retry_backoff", "default_retry_delay", "retry_kwargs", "retry_jitter"}
BROKERS = (("rediss", "Redis"), ("redis", "Redis"), ("amqp", "RabbitMQ"), ("pyamqp", "RabbitMQ"), ("sqs", "AWS SQS"))


def _broker_from_node(node: Optional[ast.AST]) -> Optional[str]:
    if node is None:
        return None
    for sub in ast.walk(node):
        s = pyast.str_value(sub) if isinstance(sub, (ast.Constant, ast.JoinedStr)) else None
        if s and "://" in s:
            return s
    return None


def _broker_name(url: str) -> Optional[str]:
    scheme = url.split("://", 1)[0].lower()
    for prefix, name in BROKERS:
        if scheme.startswith(prefix):
            return name
    return None


def split_words(name: str) -> List[str]:
    return [w for w in re.split(r"[^a-zA-Z0-9]+|(?<=[a-z])(?=[A-Z])", name) if w]


@register
class CeleryExtractor(Extractor):
    name = "celery"
    priority = 50
    description = "Celery tasks, retries, producers, broker and beat schedule"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return get_deps(ctx).has_py("celery") or any(
            "shared_task" in (ctx.read(p) or "") or "Celery(" in (ctx.read(p) or "")
            for p in ctx.paths("python")[:2000]
        )

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        idx = get_py_index(ctx)
        deps = get_deps(ctx)
        model.add_technology("Celery", "queue", deps.py_evidence("celery")[:1])
        app_ev, broker_url, broker_ev = self._app_and_broker(ctx, idx)
        worker = model.add_component(
            Component(
                id="worker:celery",
                name="Celery worker",
                kind=Kind.WORKER,
                layer=Layer.BACKEND,
                verification=Verification.VERIFIED if app_ev else Verification.INFERRED,
                evidence=[app_ev] if app_ev else deps.py_evidence("celery")[:1],
                attrs={"framework": "Celery"},
                keywords=["celery", "worker", "background", "jobs", "tasks", "queue", "async"],
            )
        )
        queue_id = None
        if broker_url:
            bname = _broker_name(broker_url)
            if bname:
                queue_id = f"queue:{slugify(bname)}"
                model.add_technology(bname, "queue", [broker_ev] if broker_ev else [])
                model.add_component(
                    Component(
                        id=queue_id,
                        name=f"{bname} (Celery broker)",
                        kind=Kind.QUEUE,
                        layer=Layer.DATA,
                        evidence=[broker_ev] if broker_ev else [],
                        attrs={"technology": bname, "url_scheme": broker_url.split("://", 1)[0]},
                        keywords=["broker", "queue", bname.lower(), "celery"],
                    )
                )
                model.add_relation(Relation(worker.id, queue_id, "consumes", "consumes tasks", Verification.VERIFIED,
                                            evidence=[broker_ev] if broker_ev else []))
        else:
            model.add_unknown("queue", "Celery is used but the broker URL could not be determined statically")

        tasks = self._tasks(ctx, model, idx, worker, queue_id)
        self._producers(ctx, model, idx, tasks, queue_id)
        self._beat(ctx, model, idx, tasks)
        if "app:django" in model.components:
            model.add_relation(Relation(worker.id, "app:django", "shares_code", "same codebase",
                                        Verification.INFERRED, evidence=worker.evidence[:1]))

    # ------------------------------------------------------------------
    def _app_and_broker(self, ctx: ScanContext, idx: PyIndex) -> Tuple[Optional[Evidence], Optional[str], Optional[Evidence]]:
        app_ev = broker_url = broker_ev = None
        for mod in idx.code_modules():
            text = ctx.read(mod.rel) or ""
            if "Celery(" not in text and "broker_url" not in text:
                continue
            tree = ctx.python_ast(mod.rel)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and pyast.last_part(pyast.call_name(node)) == "Celery":
                    app_ev = Evidence(mod.rel, node.lineno, "Celery", "Celery application")
                    url = _broker_from_node(pyast.kwarg(node, "broker"))
                    if url:
                        broker_url, broker_ev = url, Evidence(mod.rel, node.lineno, "broker", url)
                if isinstance(node, ast.Assign):
                    tname = pyast.dotted(node.targets[0]) or ""
                    if tname.split(".")[-1] in ("broker_url", "BROKER_URL", "CELERY_BROKER_URL"):
                        url = _broker_from_node(node.value)
                        if url and not broker_url:
                            broker_url, broker_ev = url, Evidence(mod.rel, node.lineno, tname, url)
        settings = ctx.facts.get("django")
        if not broker_url and settings is not None:
            for key in ("CELERY_BROKER_URL", "BROKER_URL"):
                item = settings.values.get(key)
                if item:
                    url = _broker_from_node(item[0])
                    if url:
                        broker_url, broker_ev = url, Evidence(item[2], item[1], key, url)
                        break
        return app_ev, broker_url, broker_ev

    def _tasks(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex, worker: Component,
               queue_id: Optional[str]) -> Dict[str, str]:
        tasks: Dict[str, str] = {}  # dotted "module.func" -> component id
        for mod in idx.code_modules():
            tree = ctx.python_ast(mod.rel)
            if tree is None:
                continue
            for fn in getattr(tree, "body", []):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for dname, dcall in pyast.decorator_calls(fn):
                    if pyast.last_part(dname) not in TASK_DECORATORS:
                        continue
                    options: Dict[str, object] = {}
                    if dcall is not None:
                        for kw in dcall.keywords:
                            if kw.arg:
                                val = pyast.literal(kw.value)
                                options[kw.arg] = val if val is not None else (pyast.dotted(kw.value) or "<expr>")
                    calls_retry = any(
                        isinstance(n, ast.Call) and pyast.last_part(pyast.call_name(n)) == "retry"
                        for n in ast.walk(fn)
                    )
                    retries = calls_retry or bool(RETRY_OPTIONS & set(options))
                    task_name = str(options.get("name") or f"{mod.name}.{fn.name}")
                    tid = f"task:{mod.name}.{fn.name}"
                    kws = [w.lower() for w in split_words(fn.name)] + ["task", "celery", "background", "job"]
                    if retries:
                        kws += ["retry", "retries", "backoff"]
                    comp = model.add_component(
                        Component(
                            id=tid,
                            name=fn.name,
                            kind=Kind.TASK,
                            layer=Layer.BACKEND,
                            group=mod.group,
                            evidence=[Evidence(mod.rel, fn.lineno, fn.name, f"@{dname}")],
                            attrs={"framework": "Celery", "task_name": task_name, "module": mod.name,
                                   "options": {k: v for k, v in options.items() if isinstance(v, (str, int, float, bool, list))},
                                   "retries": retries, "calls_retry": calls_retry},
                            keywords=kws,
                        )
                    )
                    tasks[f"{mod.name}.{fn.name}"] = tid
                    tasks.setdefault(task_name, tid)
                    model.add_relation(Relation(worker.id, tid, "executes", "", Verification.VERIFIED,
                                                evidence=comp.evidence[:1]))
                    self._task_body(model, mod, fn, comp)
        return tasks

    def _task_body(self, model: ArchitectureModel, mod: PyModule, fn: ast.AST, comp: Component) -> None:
        models_by_full = {
            f"{c.attrs.get('module')}.{c.attrs.get('class')}": c.id for c in model.of_kind(Kind.MODEL)
        }
        for name, line in sorted(pyast.names_used(fn).items(), key=lambda kv: kv[1]):
            full = mod.imported_names.get(name)
            if not full:
                continue
            if full in models_by_full:
                model.add_relation(Relation(comp.id, models_by_full[full], "uses", "reads/writes",
                                            Verification.VERIFIED, evidence=[Evidence(mod.rel, line, name)]))
            top = full.split(".")[0]
            if top in PY_INTEGRATIONS:
                ext_id = f"ext:{slugify(PY_INTEGRATIONS[top])}"
                if ext_id in model.components:
                    model.add_relation(Relation(comp.id, ext_id, "calls", "SDK", Verification.VERIFIED,
                                                evidence=[Evidence(mod.rel, line, name)]))

    def _producers(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex, tasks: Dict[str, str],
                   queue_id: Optional[str]) -> None:
        by_func: Dict[str, List[str]] = {}
        for dotted_name, tid in tasks.items():
            by_func.setdefault(dotted_name.rsplit(".", 1)[-1], []).append(tid)
        for mod in idx.code_modules():
            text = ctx.read(mod.rel) or ""
            if not any(f".{m}(" in text for m in ENQUEUE_METHODS) and "send_task" not in text:
                continue
            tree = ctx.python_ast(mod.rel)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                method = node.func.attr
                tid = None
                verification = Verification.VERIFIED
                if method in ENQUEUE_METHODS:
                    target = pyast.dotted(node.func.value)
                    if not target:
                        continue
                    first = target.split(".")[0]
                    base = mod.imported_names.get(first)
                    full = (base + target[len(first):]) if base else f"{mod.name}.{target}"
                    tid = tasks.get(full)
                    if tid is None and target in by_func and len(by_func[target]) == 1 and base is None:
                        tid = None  # same-name function elsewhere is not proof
                elif method == "send_task":
                    tname = pyast.str_value(pyast.arg(node, 0, "name"))
                    if tname:
                        tid = tasks.get(tname)
                        if tid is None and tname.rsplit(".", 1)[-1] in by_func:
                            tid = by_func[tname.rsplit(".", 1)[-1]][0]
                            verification = Verification.INFERRED
                if tid is None:
                    continue
                source = self._enclosing_task(model, mod, node, tree) or mod.group
                if source is None:
                    continue
                ev = Evidence(mod.rel, node.lineno, method, f"{pyast.dotted(node.func.value) or ''}.{method}()")
                model.add_relation(Relation(source, tid, "enqueues", method, verification, evidence=[ev]))
                if queue_id:
                    model.add_relation(Relation(source, queue_id, "publishes", "task message", verification,
                                                evidence=[ev]))

    def _enclosing_task(self, model: ArchitectureModel, mod: PyModule, node: ast.AST, tree: ast.AST) -> Optional[str]:
        line = getattr(node, "lineno", 0)
        for fn in getattr(tree, "body", []):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = getattr(fn, "end_lineno", None) or fn.lineno
                if fn.lineno <= line <= end:
                    tid = f"task:{mod.name}.{fn.name}"
                    if tid in model.components:
                        return tid
        return None

    def _beat(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex, tasks: Dict[str, str]) -> None:
        schedules: List[Tuple[ast.AST, Evidence]] = []
        settings = ctx.facts.get("django")
        if settings is not None:
            for key in ("CELERY_BEAT_SCHEDULE", "CELERYBEAT_SCHEDULE"):
                item = settings.values.get(key)
                if item:
                    schedules.append((item[0], Evidence(item[2], item[1], key)))
        for mod in idx.code_modules():
            text = ctx.read(mod.rel) or ""
            if "beat_schedule" not in text:
                continue
            tree = ctx.python_ast(mod.rel)
            for node in ast.walk(tree) if tree else []:
                if isinstance(node, ast.Assign) and (pyast.dotted(node.targets[0]) or "").endswith("beat_schedule"):
                    schedules.append((node.value, Evidence(mod.rel, node.lineno, "beat_schedule")))
        if not schedules:
            return
        beat = model.add_component(
            Component(
                id="scheduler:celery-beat",
                name="Celery beat scheduler",
                kind=Kind.SCHEDULER,
                layer=Layer.BACKEND,
                evidence=[ev for _, ev in schedules],
                keywords=["beat", "scheduler", "cron", "periodic", "schedule", "celery"],
            )
        )
        for node, ev in schedules:
            if not isinstance(node, ast.Dict):
                continue
            for key, value in zip(node.keys, node.values):
                if not isinstance(value, ast.Dict):
                    continue
                entry = {pyast.str_value(k): v for k, v in zip(value.keys, value.values)}
                tname = pyast.str_value(entry.get("task"))
                if not tname:
                    continue
                tid = tasks.get(tname)
                verification = Verification.VERIFIED
                if tid is None:
                    tail = tname.rsplit(".", 1)[-1]
                    tid = next((v for k, v in tasks.items() if k.endswith("." + tail)), None)
                    verification = Verification.INFERRED
                if tid:
                    schedule = ast.unparse(entry["schedule"]) if "schedule" in entry and hasattr(ast, "unparse") else ""
                    model.add_relation(
                        Relation(beat.id, tid, "schedules", (pyast.str_value(key) or "periodic"), verification,
                                 evidence=[Evidence(ev.file, getattr(value, "lineno", ev.line), tname, schedule)])
                    )
                    task = model.get(tid)
                    if task is not None:
                        task.attrs["schedule"] = schedule
                        task.keywords += ["scheduled", "periodic"]
