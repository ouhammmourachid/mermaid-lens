"""Python source: module index, import graph, entry points, integrations, tests."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from .. import pyast
from ..grouping import assign_groups, group_label, role_of
from ..knowledge import BOTO3_SERVICES, PY_INTEGRATIONS
from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification, slugify
from ..scanner import ScanContext, is_test_path
from .base import Extractor, register
from .manifests import get_deps

SKIP_DIR_PARTS = {"migrations", "alembic", "versions"}


@dataclass
class PyModule:
    rel: str
    name: str  # dotted name relative to its source root
    aliases: List[str]
    is_package: bool
    is_test: bool
    group: Optional[str] = None  # component id
    imports: List[Tuple[str, int, str]] = field(default_factory=list)  # (resolved module, line, raw)
    external: List[Tuple[str, int]] = field(default_factory=list)  # (top-level external name, line)
    imported_names: Dict[str, str] = field(default_factory=dict)  # local name -> "module.symbol"


@dataclass
class PyIndex:
    modules: Dict[str, PyModule] = field(default_factory=dict)  # rel -> module
    by_name: Dict[str, str] = field(default_factory=dict)  # dotted name/alias -> rel

    def resolve(self, dotted_name: str) -> Optional[str]:
        """Longest known module prefix of ``dotted_name`` -> rel path."""
        parts = dotted_name.split(".")
        for i in range(len(parts), 0, -1):
            rel = self.by_name.get(".".join(parts[:i]))
            if rel:
                return rel
        return None

    def module(self, rel: str) -> Optional[PyModule]:
        return self.modules.get(rel)

    def code_modules(self) -> List[PyModule]:
        return [m for m in self.modules.values() if not m.is_test]


def get_py_index(ctx: ScanContext) -> PyIndex:
    idx = ctx.facts.get("python")
    if idx is None:
        idx = PyIndex()
        ctx.facts["python"] = idx
    return idx


SOURCE_ROOT_MARKERS = ("manage.py", "pyproject.toml", "setup.py", "setup.cfg")


def _module_names(rel: str, files: Set[str]) -> Tuple[str, List[str], bool]:
    """Dotted import name of a file plus unambiguous aliases.

    The primary name is relative to the nearest *source root*: the first
    ancestor directory that is not itself a package (no ``__init__.py``).
    Files outside any package (namespace layouts) use their full
    repository-relative path so that e.g. ``app/celery.py`` never shadows the
    third-party ``celery`` package.
    """
    parts = rel[:-3].split("/") if rel.endswith(".py") else rel.split("/")
    is_pkg = parts[-1] == "__init__"
    if is_pkg:
        parts = parts[:-1]
    dirs = rel.split("/")[:-1]
    k = len(dirs)
    while k > 0 and "/".join(dirs[:k]) + "/__init__.py" in files:
        k -= 1
    root_dir = "/".join(dirs[:k])
    is_source_root = k == 0 or dirs[k - 1] == "src" or any(
        f"{root_dir}/{marker}" in files for marker in SOURCE_ROOT_MARKERS
    )
    in_package = k < len(dirs) or is_pkg
    full = ".".join(parts)
    name = ".".join(parts[k:]) if (in_package or is_source_root) and parts[k:] else full
    aliases: List[str] = []
    if full and full != name:
        aliases.append(full)
    if parts and parts[0] == "src" and len(parts) > 1:
        aliases.append(".".join(parts[1:]))
    return name, aliases, is_pkg


def _skip_for_graph(rel: str) -> bool:
    return any(p in SKIP_DIR_PARTS for p in rel.split("/")[:-1])


@register
class PythonExtractor(Extractor):
    name = "python"
    priority = 20
    description = "Python AST: modules, imports, entry points, integrations, tests"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return bool(ctx.paths("python"))

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        idx = get_py_index(ctx)
        py_files = [p for p in ctx.paths("python") if p.endswith(".py")]
        file_set = set(ctx.files)
        # 1. module index (primary names win over aliases)
        alias_map: Dict[str, List[str]] = {}
        for rel in py_files:
            name, aliases, is_pkg = _module_names(rel, file_set)
            mod = PyModule(rel, name, aliases, is_pkg, is_test_path(rel))
            idx.modules[rel] = mod
            idx.by_name.setdefault(name, rel)
            for a in aliases:
                alias_map.setdefault(a, []).append(rel)
        for alias, rels in alias_map.items():
            if alias not in idx.by_name and len(rels) == 1:
                idx.by_name[alias] = rels[0]

        # 2. imports
        for rel in py_files:
            tree = ctx.python_ast(rel)
            if tree is None:
                continue
            self._imports(idx, idx.modules[rel], tree)
            symbols = [n.name for n in getattr(tree, "body", [])
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
            if symbols:
                model.file_symbols[rel] = symbols[:20]
        if ctx.parse_errors:
            model.add_unknown(
                "python",
                f"{len(ctx.parse_errors)} Python file(s) could not be parsed: "
                + ", ".join(sorted(ctx.parse_errors)[:5]),
            )

        # 3. module groups
        graph_files = [
            m.rel for m in idx.modules.values()
            if not m.is_test and not _skip_for_graph(m.rel) and not m.rel.endswith("__init__.py")
        ]
        groups = assign_groups(graph_files)
        # package __init__ files join the closest group of their directory (if any)
        group_dirs = sorted(set(groups.values()), key=len, reverse=True)
        for m in idx.modules.values():
            if m.rel.endswith("__init__.py") and not m.is_test and not _skip_for_graph(m.rel):
                pkg_dir = m.rel.rsplit("/", 1)[0] if "/" in m.rel else ""
                owner = next((g for g in group_dirs if g and (pkg_dir == g or pkg_dir.startswith(g + "/"))), None)
                if owner is not None:
                    groups[m.rel] = owner
        for rel, group in groups.items():
            comp_id = f"mod:py:{group or '.'}"
            mod = idx.modules[rel]
            mod.group = comp_id
            comp = model.add_component(
                Component(
                    id=comp_id,
                    name=group_label(group),
                    kind=Kind.MODULE,
                    layer=Layer.BACKEND,
                    group=comp_id,
                    verification=Verification.VERIFIED,
                    evidence=[Evidence(rel, None, mod.name)],
                    attrs={"language": "python", "path": group, "files": [rel]},
                    keywords=[p for p in re.split(r"[/_.\-]", group) if p],
                )
            )
            roles = comp.attrs.setdefault("roles", {})
            if not rel.endswith("__init__.py") or (ctx.files[rel].size > 200):
                roles.setdefault(role_of(rel), []).append(rel)
            model.file_modules[rel] = comp_id

        # 4. module -> module relations (+ file-level import map)
        for mod in idx.modules.values():
            if mod.imports and not mod.is_test:
                model.file_imports[mod.rel] = sorted({t for t, _, _ in mod.imports if t != mod.rel})
            if mod.group is None:
                continue
            for target_rel, line, raw in mod.imports:
                target = idx.modules.get(target_rel)
                if target is None or target.group is None or target.group == mod.group:
                    continue
                model.add_relation(
                    Relation(
                        mod.group,
                        target.group,
                        "imports",
                        "imports",
                        Verification.VERIFIED,
                        evidence=[Evidence(mod.rel, line, raw)],
                        attrs={"count": 1},
                    )
                )

        self._tests(ctx, model, idx)
        self._entry_points(ctx, model, idx)
        self._integrations(ctx, model, idx)

    # ------------------------------------------------------------------
    def _imports(self, idx: PyIndex, mod: PyModule, tree: ast.AST) -> None:
        package = mod.name if mod.is_package else mod.name.rpartition(".")[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self._record(idx, mod, alias.name, node.lineno, f"import {alias.name}")
                    local = alias.asname or alias.name.split(".")[0]
                    mod.imported_names[local] = alias.name if alias.asname else alias.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base_parts = package.split(".") if package else []
                    if node.level > 1:
                        base_parts = base_parts[: len(base_parts) - (node.level - 1)]
                    base = ".".join(base_parts + ([node.module] if node.module else []))
                else:
                    base = node.module or ""
                raw = f"from {'.' * node.level}{node.module or ''} import " + ", ".join(
                    a.name for a in node.names
                )
                resolved_any = False
                for alias in node.names:
                    full = f"{base}.{alias.name}" if base else alias.name
                    mod.imported_names[alias.asname or alias.name] = full
                    sub = idx.by_name.get(full)
                    if sub:
                        mod.imports.append((sub, node.lineno, raw))
                        resolved_any = True
                if not resolved_any and base:
                    self._record(idx, mod, base, node.lineno, raw)

    def _record(self, idx: PyIndex, mod: PyModule, name: str, line: int, raw: str) -> None:
        rel = idx.resolve(name)
        if rel and rel != mod.rel:
            mod.imports.append((rel, line, raw))
        elif rel is None:
            mod.external.append((name, line))

    def _tests(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex) -> None:
        tests = [m for m in idx.modules.values() if m.is_test]
        if not tests:
            return
        deps = get_deps(ctx)
        framework = "pytest" if deps.has_py("pytest") or ctx.glob("pytest.ini", "conftest.py") else "unittest"
        comp = model.add_component(
            Component(
                id="tests:python",
                name=f"Python tests ({framework})",
                kind=Kind.TESTS,
                layer=Layer.QUALITY,
                verification=Verification.VERIFIED,
                evidence=[Evidence(m.rel) for m in tests[:10]],
                attrs={"files": [m.rel for m in tests], "count": len(tests), "framework": framework},
                keywords=["tests", "testing", framework],
            )
        )
        for m in tests:
            for target_rel, line, raw in m.imports:
                target = idx.modules.get(target_rel)
                if target and target.group:
                    model.add_relation(
                        Relation(comp.id, target.group, "tests", "tests", Verification.VERIFIED,
                                 evidence=[Evidence(m.rel, line, raw)])
                    )

    def _entry_points(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex) -> None:
        deps = get_deps(ctx)
        for mod in idx.code_modules():
            tree = ctx.python_ast(mod.rel)
            if tree is None:
                continue
            base = mod.rel.rsplit("/", 1)[-1]
            reason = None
            if base == "manage.py":
                reason = "Django management entry point"
            elif base in ("wsgi.py", "asgi.py"):
                reason = f"{base[:-3].upper()} application entry point"
            elif pyast.has_main_guard(tree):
                reason = "script with __main__ guard"
            if reason:
                model.add_component(
                    Component(
                        id=f"entry:{mod.rel}",
                        name=mod.rel,
                        kind=Kind.ENTRYPOINT,
                        layer=Layer.BACKEND,
                        group=mod.group,
                        evidence=[Evidence(mod.rel, None, mod.name, reason)],
                        attrs={"reason": reason},
                        keywords=["entrypoint", "main", "startup"],
                    )
                )
        for script, (target, ev) in deps.python_scripts.items():
            model.add_component(
                Component(
                    id=f"entry:script:{script}",
                    name=f"{script} (console script)",
                    kind=Kind.ENTRYPOINT,
                    evidence=[ev],
                    attrs={"target": target, "reason": "console script"},
                    keywords=["cli", "entrypoint", script],
                )
            )

    def _integrations(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex) -> None:
        deps = get_deps(ctx)
        for mod in idx.code_modules():
            if mod.group is None:
                continue
            for name, line in mod.external:
                for key, system in PY_INTEGRATIONS.items():
                    if name == key or name.startswith(key + "."):
                        self._link_external(model, mod, system, line, f"import {name}",
                                            deps.py_evidence(key.split(".")[0]))
            tree = ctx.python_ast(mod.rel)
            if tree is None:
                continue
            uses_boto = any(n.split(".")[0] in ("boto3", "aioboto3") for n, _ in mod.external)
            http_roots = {
                local
                for local, full in mod.imported_names.items()
                if full.split(".")[0] in ("requests", "httpx", "aiohttp")
            } | {"client", "session", "http_client"}
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                cname = pyast.call_name(node) or ""
                # boto3.client("s3") / boto3.resource("sqs") / session.client("ses")
                is_boto_call = cname in ("boto3.client", "boto3.resource") or (
                    uses_boto and cname.endswith((".client", ".resource"))
                )
                if is_boto_call:
                    svc = pyast.str_value(pyast.arg(node, 0, "service_name"))
                    if svc:
                        system = BOTO3_SERVICES.get(svc, f"AWS {svc}")
                        self._link_external(model, mod, system, node.lineno, f"{cname}({svc!r})",
                                            deps.py_evidence("boto3"), kind_tag="aws")
                    continue
                # requests.get("https://api.example.com/...") / httpx.post(...) / client.get(...)
                root = cname.split(".")[0]
                is_http_call = root in http_roots and cname.endswith(
                    (".get", ".post", ".put", ".delete", ".patch", ".request", ".head")
                )
                if is_http_call:
                    for a in node.args[:2]:
                        url = pyast.str_value(a)
                        if url and url.startswith(("http://", "https://")):
                            host = urlparse(url).hostname
                            if host and host not in ("localhost", "127.0.0.1", "0.0.0.0"):
                                self._link_external(model, mod, host, node.lineno, f"{cname}({url!r})", [],
                                                    kind_tag="http")

    def _link_external(
        self,
        model: ArchitectureModel,
        mod: PyModule,
        system: str,
        line: int,
        detail: str,
        manifest_ev: List[Evidence],
        kind_tag: str = "sdk",
    ) -> None:
        ext_id = f"ext:{slugify(system)}"
        model.add_component(
            Component(
                id=ext_id,
                name=system,
                kind=Kind.EXTERNAL,
                layer=Layer.EXTERNAL,
                verification=Verification.VERIFIED,
                evidence=[Evidence(mod.rel, line, None, detail), *manifest_ev[:1]],
                attrs={"via": kind_tag},
                keywords=[w for w in re.split(r"[^a-z0-9]+", system.lower()) if w] + ["external", "integration"],
            )
        )
        model.add_relation(
            Relation(
                mod.group or "",
                ext_id,
                "calls",
                "HTTP" if kind_tag == "http" else "SDK",
                Verification.VERIFIED,
                evidence=[Evidence(mod.rel, line, None, detail)],
            )
        )
