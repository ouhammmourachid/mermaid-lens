"""JavaScript / TypeScript: module graph, Express routes, BullMQ queues, integrations, tests.

Imports are extracted with a comment/string-aware lexer and regular
expressions (no Node.js toolchain required). The ``ImportParser`` seam allows
a tree-sitter based parser to be plugged in later.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ..grouping import assign_groups, group_label, role_of
from ..knowledge import BOTO3_SERVICES, JS_INTEGRATIONS
from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification, slugify
from ..scanner import ScanContext, is_test_path, line_at
from .base import Extractor, register
from .manifests import JsPackage, get_deps

JS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
RESOLVE_SUFFIXES = ["", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", "/index.ts", "/index.tsx", "/index.js",
                    "/index.jsx"]
FRONTEND_DEPS = ("next", "react", "vue", "svelte", "@angular/core", "solid-js")
BACKEND_DEPS = ("express", "fastify", "@nestjs/core", "koa", "hono")

FROM_RE = re.compile(r"\b(?:import|export)\s+(?:type\s+)?([\w*{}\s,$]+?)\s+from\s+(['\"])([^'\"]+)\2")
SIDE_EFFECT_RE = re.compile(r"\bimport\s+(['\"])([^'\"]+)\1")
DYNAMIC_RE = re.compile(r"\b(?:require|import)\s*\(\s*(['\"])([^'\"]+)\1\s*\)")
REQUIRE_BIND_RE = re.compile(r"\b(?:const|let|var)\s+(\w+|\{[^}]*\})\s*=\s*require\(\s*(['\"])([^'\"]+)\2\s*\)")
EXPORT_RE = re.compile(
    r"\bexport\s+(?:default\s+)?(?:async\s+)?(?:function\*?|const|let|var|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)"
)
DIRECTIVE_RE = re.compile(r"^\s*(['\"])use (client|server)\1", re.M)
EXPRESS_APP_RE = re.compile(r"\b(?:const|let|var)\s+(\w+)\s*=\s*(?:express\(\)|(?:express\.)?Router\(\))")
EXPRESS_ROUTE_RE = re.compile(r"\b(\w+)\.(get|post|put|patch|delete|all)\(\s*(['\"`])([^'\"`]+)\3")
EXPRESS_USE_RE = re.compile(r"\b(\w+)\.use\(\s*(?:(['\"`])([^'\"`]+)\2\s*,\s*)?([\w.]+)")
QUEUE_RE = re.compile(r"\bnew\s+(Queue|Worker)\(\s*(['\"`])([^'\"`]+)\2")
QUEUE_ADD_RE = re.compile(r"\b(\w+)\.add\(\s*(['\"`])([^'\"`]+)\2")


@dataclass
class JsFile:
    rel: str
    package: Optional[JsPackage]
    imports: List[Tuple[str, int, str]] = field(default_factory=list)  # (resolved rel, line, spec)
    packages: List[Tuple[str, int]] = field(default_factory=list)  # (npm package, line)
    bindings: Dict[str, str] = field(default_factory=dict)  # local name -> resolved rel or package
    directive: Optional[str] = None
    is_test: bool = False
    group: Optional[str] = None
    code: str = ""


@dataclass
class JsIndex:
    files: Dict[str, JsFile] = field(default_factory=dict)


def get_js_index(ctx: ScanContext) -> JsIndex:
    idx = ctx.facts.get("javascript")
    if idx is None:
        idx = JsIndex()
        ctx.facts["javascript"] = idx
    return idx


def strip_js_comments(text: str) -> str:
    """Blank out comments while keeping string contents and line numbers intact."""
    out: List[str] = []
    i, n = 0, len(text)
    quote: Optional[str] = None
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
            out.append(ch)
            i += 1
        elif text.startswith("//", i) and (i == 0 or text[i - 1] != ":"):
            j = text.find("\n", i)
            j = n if j == -1 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def package_name(spec: str) -> str:
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") else parts[0]


class Resolver:
    def __init__(self, ctx: ScanContext):
        self.ctx = ctx
        self._aliases: Dict[str, List[Tuple[str, List[str], str]]] = {}

    def aliases_for(self, pkg_dir: str) -> List[Tuple[str, List[str], str]]:
        if pkg_dir in self._aliases:
            return self._aliases[pkg_dir]
        result: List[Tuple[str, List[str], str]] = []
        for name in ("tsconfig.json", "jsconfig.json"):
            rel = f"{pkg_dir}/{name}" if pkg_dir else name
            data = self.ctx.json(rel) if self.ctx.exists(rel) else None
            if not isinstance(data, dict):
                continue
            opts = data.get("compilerOptions") or {}
            base = posixpath.normpath(posixpath.join(pkg_dir or ".", opts.get("baseUrl") or "."))
            for pattern, targets in (opts.get("paths") or {}).items():
                result.append((pattern, list(targets), base))
            if opts.get("baseUrl"):
                result.append(("*", ["*"], base))
            break
        self._aliases[pkg_dir] = result
        return result

    def _try(self, base: str) -> Optional[str]:
        base = posixpath.normpath(base)
        if base.startswith("../"):
            return None
        for suffix in RESOLVE_SUFFIXES:
            cand = (base + suffix) if base != "." else suffix.lstrip("/")
            if cand in self.ctx.files and cand.endswith(JS_EXTS):
                return cand
        return None

    def resolve(self, importer: str, spec: str, pkg: Optional[JsPackage]) -> Optional[str]:
        if spec.startswith("."):
            return self._try(posixpath.join(posixpath.dirname(importer), spec))
        pkg_dir = pkg.dir if pkg else ""
        for pattern, targets, base in self.aliases_for(pkg_dir):
            if pattern.endswith("*"):
                prefix = pattern[:-1]
                if not spec.startswith(prefix):
                    continue
                rest = spec[len(prefix):]
            elif spec == pattern:
                rest = ""
            else:
                continue
            for target in targets:
                found = self._try(posixpath.join(base, target.replace("*", rest)))
                if found:
                    return found
        return None


@register
class JavaScriptExtractor(Extractor):
    name = "javascript"
    priority = 25
    description = "JavaScript/TypeScript module graph, Express, BullMQ, integrations, tests"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return bool(ctx.paths("javascript") or ctx.paths("typescript"))

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        idx = get_js_index(ctx)
        deps = get_deps(ctx)
        resolver = Resolver(ctx)
        workspace_names = {p.name: p for p in deps.js_packages}
        sources = [
            r for r in ctx.paths() if r.endswith(JS_EXTS) and not r.endswith(".d.ts")
        ]
        for rel in sources:
            text = ctx.read(rel)
            if text is None:
                continue
            code = strip_js_comments(text)
            pkg = deps.package_for(rel)
            jf = JsFile(rel, pkg, is_test=is_test_path(rel), code=code)
            m = DIRECTIVE_RE.search(code[:500])
            if m:
                jf.directive = m.group(2)
            self._imports(jf, code, resolver, workspace_names)
            idx.files[rel] = jf
            symbols = list(dict.fromkeys(m.group(1) for m in EXPORT_RE.finditer(code)))
            if symbols:
                model.file_symbols[rel] = symbols[:20]

        graph_files = [
            f.rel for f in idx.files.values()
            if not f.is_test and not re.search(r"(^|/)[^/]*\.config\.[cm]?[jt]s$", f.rel)
        ]
        groups = assign_groups(graph_files)
        for rel, group in groups.items():
            jf = idx.files[rel]
            comp_id = f"mod:js:{group or '.'}"
            jf.group = comp_id
            layer = self._layer(rel, jf.package)
            comp = model.add_component(
                Component(
                    id=comp_id,
                    name=group_label(group),
                    kind=Kind.MODULE,
                    layer=layer,
                    group=comp_id,
                    evidence=[Evidence(rel)],
                    attrs={"language": "typescript" if rel.endswith((".ts", ".tsx")) else "javascript",
                           "path": group, "files": [rel]},
                    keywords=[p for p in re.split(r"[/_.\-\[\]()]", group) if p],
                )
            )
            comp.attrs.setdefault("roles", {}).setdefault(role_of(rel), []).append(rel)
            model.file_modules[rel] = comp_id
        for jf in idx.files.values():
            if jf.imports and not jf.is_test:
                model.file_imports[jf.rel] = sorted({t for t, _, _ in jf.imports if t != jf.rel})
            if jf.group is None:
                continue
            for target, line, spec in jf.imports:
                tf = idx.files.get(target)
                if tf is None or tf.group is None or tf.group == jf.group:
                    continue
                model.add_relation(Relation(jf.group, tf.group, "imports", "imports", Verification.VERIFIED,
                                            evidence=[Evidence(jf.rel, line, spec)], attrs={"count": 1}))
        self._tests(ctx, model, idx, deps)
        self._integrations(model, idx)
        self._express(ctx, model, idx, deps)
        self._queues(model, idx)
        self._entry_points(ctx, model, deps)

    # ------------------------------------------------------------------
    def _imports(self, jf: JsFile, code: str, resolver: Resolver, workspaces: Dict[str, JsPackage]) -> None:
        seen = set()

        def add(spec: str, pos: int, binding: Optional[str] = None) -> None:
            line = line_at(code, pos)
            target = resolver.resolve(jf.rel, spec, jf.package)
            if target is None and not spec.startswith("."):
                pname = package_name(spec)
                ws = workspaces.get(pname)
                if ws is not None and ws.main:
                    target = resolver._try(posixpath.join(ws.dir, ws.main))
            if target:
                if (target, line) not in seen:
                    jf.imports.append((target, line, spec))
                    seen.add((target, line))
            elif not spec.startswith((".", "/")):
                jf.packages.append((spec, line))
            if binding:
                for name in re.findall(r"[\w$]+", binding.replace(" as ", " ")):
                    if name not in ("type", "default"):
                        jf.bindings[name] = target or spec

        for m in FROM_RE.finditer(code):
            add(m.group(3), m.start(), m.group(1))
        for m in SIDE_EFFECT_RE.finditer(code):
            add(m.group(2), m.start())
        for m in REQUIRE_BIND_RE.finditer(code):
            add(m.group(3), m.start(), m.group(1))
        for m in DYNAMIC_RE.finditer(code):
            add(m.group(2), m.start())

    def _layer(self, rel: str, pkg: Optional[JsPackage]) -> str:
        if re.search(r"(^|/)(pages/api|app/api|api|server|routes)(/|$)", rel):
            return Layer.BACKEND
        if pkg and any(d in pkg.all_deps() for d in FRONTEND_DEPS):
            return Layer.FRONTEND
        if pkg and any(d in pkg.all_deps() for d in BACKEND_DEPS):
            return Layer.BACKEND
        return Layer.FRONTEND if rel.endswith((".tsx", ".jsx")) else Layer.BACKEND

    def _tests(self, ctx: ScanContext, model: ArchitectureModel, idx: JsIndex, deps) -> None:
        tests = [f for f in idx.files.values() if f.is_test]
        if not tests:
            return
        fw = next((n for n in ("vitest", "jest", "@playwright/test", "cypress", "mocha") if deps.has_js(n)), "unknown")
        comp = model.add_component(
            Component(
                id="tests:js",
                name=f"JS/TS tests ({fw})",
                kind=Kind.TESTS,
                layer=Layer.QUALITY,
                evidence=[Evidence(f.rel) for f in tests[:10]],
                attrs={"files": [f.rel for f in tests], "count": len(tests), "framework": fw},
                keywords=["tests", "testing", fw],
            )
        )
        for f in tests:
            for target, line, spec in f.imports:
                tf = idx.files.get(target)
                if tf and tf.group:
                    model.add_relation(Relation(comp.id, tf.group, "tests", "tests", Verification.VERIFIED,
                                                evidence=[Evidence(f.rel, line, spec)]))

    def _integrations(self, model: ArchitectureModel, idx: JsIndex) -> None:
        for jf in idx.files.values():
            if jf.group is None:
                continue
            for spec, line in jf.packages:
                pname = package_name(spec)
                system = JS_INTEGRATIONS.get(pname)
                m = re.match(r"@aws-sdk/client-([\w-]+)", pname)
                if m:
                    system = BOTO3_SERVICES.get(m.group(1), f"AWS {m.group(1)}")
                if not system:
                    continue
                ext_id = f"ext:{slugify(system)}"
                model.add_component(
                    Component(id=ext_id, name=system, kind=Kind.EXTERNAL, layer=Layer.EXTERNAL,
                              evidence=[Evidence(jf.rel, line, pname, f"import {spec!r}")],
                              attrs={"via": "sdk"},
                              keywords=[w for w in re.split(r"[^a-z0-9]+", system.lower()) if w]
                              + ["external", "integration"])
                )
                model.add_relation(Relation(jf.group, ext_id, "calls", "SDK", Verification.VERIFIED,
                                            evidence=[Evidence(jf.rel, line, pname)]))

    def _express(self, ctx: ScanContext, model: ArchitectureModel, idx: JsIndex, deps) -> None:
        files = [
            f for f in idx.files.values()
            if not f.is_test and (any(p[0] == "express" for p in f.packages) or "Router()" in f.code)
        ]
        if not files:
            return
        app_files: Dict[str, str] = {}  # rel -> app var
        routers: Dict[str, List[str]] = {}  # rel -> router vars
        for f in files:
            for m in EXPRESS_APP_RE.finditer(f.code):
                if "Router" in m.group(0):
                    routers.setdefault(f.rel, []).append(m.group(1))
                else:
                    app_files[f.rel] = m.group(1)
        if not app_files and not routers:
            return
        model.add_technology("Express", "framework", deps.js_evidence("express")[:1])
        mounts: Dict[str, List[str]] = {}  # router file -> prefixes
        middleware: List[str] = []
        for rel, var in app_files.items():
            f = idx.files[rel]
            for m in EXPRESS_USE_RE.finditer(f.code):
                if m.group(1) not in (var, *routers.get(rel, [])):
                    continue
                prefix, target = m.group(3) or "", m.group(4)
                bound = f.bindings.get(target.split(".")[0])
                if bound and bound in idx.files:
                    mounts.setdefault(bound, []).append(prefix)
                elif not prefix:
                    middleware.append(target.split("(")[0])
        for rel, var in sorted(app_files.items()):
            f = idx.files[rel]
            pkg = f.package
            app_id = f"app:express:{pkg.name if pkg else rel}"
            app = model.add_component(
                Component(
                    id=app_id,
                    name=f"Express API ({pkg.name if pkg else rel})",
                    kind=Kind.APP,
                    layer=Layer.BACKEND,
                    group=f.group,
                    evidence=[Evidence(rel, line_at(f.code, f.code.find("express()")), var, "express()")],
                    attrs={"framework": "Express", "root_dir": pkg.dir if pkg else "", "entry": rel,
                           "middleware": middleware},
                    keywords=["express", "node", "api", "backend", "server"],
                )
            )
            route_files = {rel: [""]} | {r: mounts.get(r, []) for r in routers if r != rel}
            for rfile, prefixes in route_files.items():
                rf = idx.files[rfile]
                owner_vars = set(routers.get(rfile, [])) | ({var} if rfile == rel else set())
                verification = Verification.VERIFIED if prefixes else Verification.INFERRED
                for m in EXPRESS_ROUTE_RE.finditer(rf.code):
                    if m.group(1) not in owner_vars:
                        continue
                    method = m.group(2).upper().replace("ALL", "ANY")
                    for prefix in prefixes or [""]:
                        full = "/" + "/".join(p.strip("/") for p in (prefix, m.group(4)) if p.strip("/"))
                        rid = f"route:express:{method} {full}"
                        line = line_at(rf.code, m.start())
                        model.add_component(
                            Component(
                                id=rid,
                                name=f"{method} {full}",
                                kind=Kind.ROUTE,
                                layer=Layer.BACKEND,
                                group=rf.group,
                                verification=verification,
                                evidence=[Evidence(rfile, line, f"{m.group(1)}.{m.group(2)}")],
                                attrs={"methods": [method], "path": full, "handler_file": rfile, "framework": "Express"},
                                keywords=[p for p in re.split(r"[/:{}_\-]", full) if p] + ["endpoint", "route", "api"],
                            )
                        )
                        model.add_relation(Relation(app.id, rid, "exposes", "", verification,
                                                    evidence=[Evidence(rfile, line)]))
                        if rf.group:
                            model.add_relation(Relation(rid, rf.group, "handled_by", "", Verification.VERIFIED,
                                                        evidence=[Evidence(rfile, line)]))
                    if not prefixes:
                        model.add_unknown("routes", f"Express router {rfile} is not mounted by a detected app; "
                                                    "route prefixes unknown")
        # JWT auth middleware
        for f in idx.files.values():
            if f.is_test:
                continue
            if any(p[0] in ("jsonwebtoken", "jose", "passport", "passport-jwt") for p in f.packages) and (
                "verify(" in f.code or "authenticate(" in f.code
            ):
                line = next((ln for p, ln in f.packages if p in ("jsonwebtoken", "jose", "passport", "passport-jwt")), None)
                model.add_component(
                    Component(id="auth:js-jwt", name="JWT bearer authentication (Node)", kind=Kind.AUTH,
                              layer=Layer.BACKEND, evidence=[Evidence(f.rel, line, None, "token verification")],
                              attrs={"mechanism": "jwt", "framework": "Express", "middleware_file": f.rel},
                              keywords=["auth", "authentication", "jwt", "token", "bearer", "middleware"])
                )
                if f.group:
                    model.add_relation(Relation("auth:js-jwt", f.group, "implemented_in", "", Verification.VERIFIED,
                                                evidence=[Evidence(f.rel, line)]))

    def _queues(self, model: ArchitectureModel, idx: JsIndex) -> None:
        for f in idx.files.values():
            if f.is_test or f.group is None:
                continue
            uses = [p for p, _ in f.packages if p in ("bullmq", "bull")]
            if not uses:
                continue
            queue_vars: Dict[str, str] = {}
            for m in QUEUE_RE.finditer(f.code):
                kind, qname = m.group(1), m.group(3)
                line = line_at(f.code, m.start())
                qid = f"queue:bullmq:{slugify(qname)}"
                model.add_component(
                    Component(id=qid, name=f"{qname} ({uses[0]} queue)", kind=Kind.QUEUE, layer=Layer.DATA,
                              evidence=[Evidence(f.rel, line, qname, f"new {kind}()")],
                              attrs={"technology": uses[0], "backing_store": "Redis"},
                              keywords=[qname.lower(), "queue", "jobs", "background", uses[0]])
                )
                if kind == "Queue":
                    decl = re.search(r"(?:const|let|var)\s+(\w+)\s*=\s*new\s+Queue\(\s*['\"`]" + re.escape(qname), f.code)
                    if decl:
                        queue_vars[decl.group(1)] = qid
                    model.add_relation(Relation(f.group, qid, "publishes", "jobs", Verification.VERIFIED,
                                                evidence=[Evidence(f.rel, line)]))
                else:
                    wid = f"worker:bullmq:{slugify(qname)}"
                    model.add_component(
                        Component(id=wid, name=f"{qname} worker ({uses[0]})", kind=Kind.WORKER, layer=Layer.BACKEND,
                                  group=f.group, evidence=[Evidence(f.rel, line, qname, "new Worker()")],
                                  attrs={"framework": uses[0]},
                                  keywords=[qname.lower(), "worker", "jobs", "background", uses[0]])
                    )
                    model.add_relation(Relation(wid, qid, "consumes", "jobs", Verification.VERIFIED,
                                                evidence=[Evidence(f.rel, line)]))
            for m in QUEUE_ADD_RE.finditer(f.code):
                qid = queue_vars.get(m.group(1))
                if qid:
                    model.add_relation(Relation(f.group, qid, "enqueues", m.group(3), Verification.VERIFIED,
                                                evidence=[Evidence(f.rel, line_at(f.code, m.start()), m.group(3))]))

    def _entry_points(self, ctx: ScanContext, model: ArchitectureModel, deps) -> None:
        for pkg in deps.js_packages:
            for script in ("start", "dev", "serve"):
                cmd = pkg.scripts.get(script)
                if not cmd:
                    continue
                m = re.search(r"\bnode\s+([\w./-]+\.[cm]?js)", cmd)
                if m:
                    target = posixpath.normpath(posixpath.join(pkg.dir or ".", m.group(1)))
                    model.add_component(
                        Component(id=f"entry:{target}", name=target, kind=Kind.ENTRYPOINT,
                                  group=model.file_modules.get(target),
                                  evidence=[Evidence(pkg.file, None, f"scripts.{script}", cmd)],
                                  attrs={"reason": f"npm script {script!r}"},
                                  keywords=["entrypoint", "start", "server"])
                    )
