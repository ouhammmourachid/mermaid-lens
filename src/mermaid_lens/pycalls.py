"""Function-level call summaries for Python route handlers.

Starting from a handler (function, or class-based view), follow references to
project functions up to ``depth`` levels and collect which ORM models, tasks and
external SDKs are reached -- each with the file/line where the reference
occurs. This lets workflows say "``POST /checkout`` enqueues ``charge_payment``"
only when the call chain is visible in the AST.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from . import pyast
from urllib.parse import urlparse

from .knowledge import BOTO3_SERVICES, PY_INTEGRATIONS
from .model import Evidence
from .scanner import ScanContext

ENQUEUE = {"delay", "apply_async", "s", "si", "signature"}


@dataclass
class CallSummary:
    models: Dict[str, Evidence] = field(default_factory=dict)  # model component id -> evidence
    tasks: Dict[str, Evidence] = field(default_factory=dict)  # task component id -> evidence (enqueued)
    externals: Dict[str, Evidence] = field(default_factory=dict)  # integration name -> evidence
    functions: List[Tuple[str, str, int]] = field(default_factory=list)  # (rel, function, depth) visited


def _find(tree: ast.AST, name: str) -> Optional[ast.AST]:
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return node
    return None


class CallGraph:
    def __init__(self, ctx: ScanContext, models_by_full: Dict[str, str], tasks_by_full: Dict[str, str]):
        self.ctx = ctx
        self.idx = ctx.facts.get("python")
        self.models_by_full = models_by_full
        self.tasks_by_full = tasks_by_full

    def summarize(self, rel: str, symbol: str, depth: int = 2) -> CallSummary:
        summary = CallSummary()
        self._visit(rel, symbol, depth, summary, set())
        return summary

    def _visit(self, rel: str, symbol: str, depth: int, summary: CallSummary, seen: Set[Tuple[str, str]]) -> None:
        if self.idx is None or (rel, symbol) in seen:
            return
        seen.add((rel, symbol))
        mod = self.idx.modules.get(rel)
        tree = self.ctx.python_ast(rel)
        if mod is None or tree is None:
            return
        node = _find(tree, symbol)
        if node is None:
            return
        summary.functions.append((rel, symbol, depth))
        enqueue_targets: Set[int] = set()
        called: Set[int] = set()  # nodes that are actually invoked (call targets, Depends(...) arguments)
        for sub in ast.walk(node):
            if isinstance(sub, ast.Attribute) and sub.attr in ENQUEUE:
                enqueue_targets.add(id(sub.value))
            if isinstance(sub, ast.Call):
                called.add(id(sub.func))
                if pyast.last_part(pyast.call_name(sub)) in ("Depends", "Security") and sub.args:
                    called.add(id(sub.args[0]))
        local_defs = {n.name for n in getattr(tree, "body", [])
                      if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call):
                self._external_call(rel, symbol, mod, sub, summary)
            name = None
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                name = sub.id
            elif isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name):
                name = f"{sub.value.id}.{sub.attr}"
            if not name:
                continue
            line = getattr(sub, "lineno", None)
            head, _, tail = name.partition(".")
            if head in mod.imported_names:
                full = mod.imported_names[head] + ("." + tail if tail else "")
            elif head in local_defs and head != symbol:
                full = f"{mod.name}.{name}"
            else:
                continue
            ev = Evidence(rel, line, name, f"referenced in {symbol}()")
            for candidate in (full, full.rsplit(".", 1)[0]):
                if candidate in self.models_by_full:
                    summary.models.setdefault(self.models_by_full[candidate], ev)
                if candidate in self.tasks_by_full and (id(sub) in enqueue_targets or isinstance(sub, ast.Attribute)
                                                         and sub.attr in ENQUEUE):
                    summary.tasks.setdefault(self.tasks_by_full[candidate], ev)
            top = full.split(".")[0]
            if top in PY_INTEGRATIONS:
                summary.externals.setdefault(PY_INTEGRATIONS[top], ev)
            if depth > 0 and id(sub) in called:
                target = self._resolve_function(full)
                if target is not None:
                    self._visit(target[0], target[1], depth - 1, summary, seen)

    def _external_call(self, rel: str, symbol: str, mod, call: ast.Call, summary: CallSummary) -> None:
        cname = pyast.call_name(call) or ""
        head = cname.split(".")[0]
        root = mod.imported_names.get(head, head).split(".")[0]
        ev = Evidence(rel, call.lineno, cname, f"called in {symbol}()")
        if root in ("boto3", "aioboto3") and cname.endswith((".client", ".resource")):
            svc = pyast.str_value(pyast.arg(call, 0, "service_name"))
            if svc:
                summary.externals.setdefault(BOTO3_SERVICES.get(svc, f"AWS {svc}"), ev)
        elif root in ("requests", "httpx") and cname.endswith((".get", ".post", ".put", ".delete", ".patch")):
            for a in call.args[:1]:
                url = pyast.str_value(a)
                host = urlparse(url).hostname if url and url.startswith(("http://", "https://")) else None
                if host and host not in ("localhost", "127.0.0.1"):
                    summary.externals.setdefault(host, ev)

    def _resolve_function(self, full: str) -> Optional[Tuple[str, str]]:
        module_name, _, func = full.rpartition(".")
        if not module_name:
            return None
        rel = self.idx.by_name.get(module_name)
        if rel is None:
            return None
        tree = self.ctx.python_ast(rel)
        node = _find(tree, func) if tree is not None else None
        if node is None or (isinstance(node, ast.ClassDef) and full in self.models_by_full):
            return None
        return rel, func
