"""Next.js: App Router & Pages Router pages, route handlers, middleware, NextAuth, fetch() calls."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification, slugify
from ..scanner import ScanContext, line_at
from .base import Extractor, register
from .javascript import JsFile, get_js_index
from .manifests import JsPackage, get_deps

HTTP_EXPORT_RE = re.compile(
    r"export\s+(?:async\s+)?(?:function\s+|const\s+)(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b"
    r"|export\s*\{([^}]*)\}"
)
FETCH_RE = re.compile(r"\b(?:fetch|axios\.(?:get|post|put|patch|delete)|api\.(?:get|post|put|patch|delete))\(\s*(['\"`])(/api/(?:[^'\"`?$]|\$\{[^}]*\})*)")
PROVIDER_RE = re.compile(r"['\"](?:next-auth|@auth/core)/providers/([\w-]+)['\"]")
MATCHER_RE = re.compile(r"matcher\s*:\s*(\[[^\]]*\]|['\"][^'\"]+['\"])", re.S)
PAGE_FILE_RE = re.compile(r"(^|/)page\.(tsx|jsx|ts|js|mdx)$")
ROUTE_FILE_RE = re.compile(r"(^|/)route\.(ts|js|tsx|jsx)$")
PROVIDER_NAMES = {"github": "GitHub OAuth", "google": "Google OAuth", "credentials": None, "email": "Email provider",
                  "auth0": "Auth0", "azure-ad": "Azure AD", "discord": "Discord OAuth", "apple": "Apple Sign-In"}


def _segments_to_path(segments: List[str]) -> str:
    parts = [s for s in segments if s and not (s.startswith("(") and s.endswith(")")) and not s.startswith("@")]
    return "/" + "/".join(parts)


def _match(api_path: str, route_path: str) -> bool:
    api_path = re.sub(r"\$\{[^}]*\}", "x", api_path)
    pattern = re.sub(r"\\\[\\\.\\\.\\\.[^/]*\\\]", ".*", re.escape(route_path))
    pattern = re.sub(r"\\\[[^/]*?\\\]", "[^/]+", pattern)
    return re.fullmatch(pattern.rstrip("/") + "/?", api_path.rstrip("/") or "/") is not None


@register
class NextJsExtractor(Extractor):
    name = "nextjs"
    priority = 38
    description = "Next.js pages, API route handlers, middleware and NextAuth"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return any("next" in p.all_deps() for p in get_deps(ctx).js_packages)

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        deps = get_deps(ctx)
        idx = get_js_index(ctx)
        for pkg in deps.js_packages:
            if "next" not in pkg.all_deps():
                continue
            model.add_technology("Next.js", "framework", deps.js_evidence("next")[:1], version=pkg.all_deps().get("next"))
            app_id = f"app:nextjs:{slugify(pkg.name)}"
            prefix = pkg.dir + "/" if pkg.dir else ""
            config = ctx.glob(f"{prefix}next.config.*") if prefix else [p for p in ctx.glob("next.config.*") if "/" not in p]
            app = model.add_component(
                Component(
                    id=app_id,
                    name=f"Next.js app ({pkg.name})",
                    kind=Kind.APP,
                    layer=Layer.FRONTEND,
                    evidence=[Evidence(pkg.file, None, "next", "dependency")] + [Evidence(c) for c in config[:1]],
                    attrs={"framework": "Next.js", "root_dir": pkg.dir, "fullstack": False},
                    keywords=["nextjs", "next", "frontend", "react", "web", "ui"],
                )
            )
            pages, api_routes = self._app_router(ctx, model, idx, pkg, app)
            p2, a2 = self._pages_router(ctx, model, idx, pkg, app)
            pages += p2
            api_routes += a2
            if api_routes:
                app.attrs["fullstack"] = True
                app.keywords.append("api")
            if not pages and not api_routes:
                model.add_unknown("frontend", f"Next.js dependency in {pkg.file} but no app/ or pages/ routes found")
            self._fetch_links(model, idx, pkg, api_routes)
            self._middleware(ctx, model, idx, pkg, app)
            self._nextauth(ctx, model, idx, pkg, app, api_routes)

    # ------------------------------------------------------------------
    def _app_router(self, ctx: ScanContext, model: ArchitectureModel, idx, pkg: JsPackage,
                    app: Component) -> Tuple[List[Component], List[Component]]:
        pages: List[Component] = []
        routes: List[Component] = []
        base = (pkg.dir + "/") if pkg.dir else ""
        for app_dir in (f"{base}app", f"{base}src/app"):
            for rel in sorted(r for r in idx.files if r.startswith(app_dir + "/")):
                jf: JsFile = idx.files[rel]
                segs = rel[len(app_dir) + 1:].split("/")[:-1]
                path = _segments_to_path(segs)
                if PAGE_FILE_RE.search(rel):
                    pages.append(self._page(model, jf, path, app, "App Router page"))
                elif ROUTE_FILE_RE.search(rel):
                    methods = self._methods(jf.code)
                    routes.append(self._api_route(model, jf, path, methods, app, "App Router route handler"))
        return pages, routes

    def _pages_router(self, ctx: ScanContext, model: ArchitectureModel, idx, pkg: JsPackage,
                      app: Component) -> Tuple[List[Component], List[Component]]:
        pages: List[Component] = []
        routes: List[Component] = []
        base = (pkg.dir + "/") if pkg.dir else ""
        for pages_dir in (f"{base}pages", f"{base}src/pages"):
            for rel in sorted(r for r in idx.files if r.startswith(pages_dir + "/")):
                jf: JsFile = idx.files[rel]
                if jf.is_test:
                    continue
                inner = rel[len(pages_dir) + 1:].rsplit(".", 1)[0]
                if inner.split("/")[-1].startswith("_"):
                    continue
                segs = inner.split("/")
                if segs[-1] == "index":
                    segs = segs[:-1]
                path = _segments_to_path(segs)
                if inner.startswith("api/"):
                    methods = sorted(set(re.findall(r"req\.method\s*===?\s*['\"](\w+)['\"]", jf.code))) or ["ANY"]
                    routes.append(self._api_route(model, jf, path, methods, app, "Pages Router API route"))
                else:
                    pages.append(self._page(model, jf, path, app, "Pages Router page"))
        return pages, routes

    def _methods(self, code: str) -> List[str]:
        methods: List[str] = []
        for m in HTTP_EXPORT_RE.finditer(code):
            if m.group(1):
                methods.append(m.group(1))
            elif m.group(2):
                methods += re.findall(r"\bas\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b", m.group(2))
                methods += re.findall(r"^\s*(GET|POST|PUT|PATCH|DELETE)\s*(?:,|$)", m.group(2), re.M)
        return sorted(set(methods)) or ["ANY"]

    def _page(self, model: ArchitectureModel, jf: JsFile, path: str, app: Component, detail: str) -> Component:
        comp = model.add_component(
            Component(
                id=f"page:{path}",
                name=path,
                kind=Kind.PAGE,
                layer=Layer.FRONTEND,
                group=jf.group,
                evidence=[Evidence(jf.rel, None, None, detail)],
                attrs={"path": path, "file": jf.rel, "client": jf.directive == "client", "framework": "Next.js"},
                keywords=[p for p in re.split(r"[/\[\]._\-]", path) if p] + ["page", "screen", "ui"],
            )
        )
        model.add_relation(Relation(app.id, comp.id, "renders", "", Verification.VERIFIED, evidence=comp.evidence[:1]))
        return comp

    def _api_route(self, model: ArchitectureModel, jf: JsFile, path: str, methods: List[str], app: Component,
                   detail: str) -> Component:
        method_label = ",".join(methods)
        comp = model.add_component(
            Component(
                id=f"route:nextjs:{path}",
                name=f"{method_label} {path}",
                kind=Kind.ROUTE,
                layer=Layer.BACKEND,
                group=jf.group,
                evidence=[Evidence(jf.rel, None, None, detail)],
                attrs={"methods": methods, "path": path, "handler_file": jf.rel, "framework": "Next.js"},
                keywords=[p for p in re.split(r"[/\[\]._\-]", path) if p] + ["endpoint", "route", "api"],
            )
        )
        model.add_relation(Relation(app.id, comp.id, "exposes", "", Verification.VERIFIED, evidence=comp.evidence[:1]))
        if jf.group:
            model.add_relation(Relation(comp.id, jf.group, "handled_by", "", Verification.VERIFIED,
                                        evidence=comp.evidence[:1]))
        return comp

    def _fetch_links(self, model: ArchitectureModel, idx, pkg: JsPackage, routes: List[Component]) -> None:
        if not routes:
            return
        for jf in idx.files.values():
            if jf.is_test or jf.group is None or (pkg.dir and not jf.rel.startswith(pkg.dir + "/")):
                continue
            for m in FETCH_RE.finditer(jf.code):
                api_path = m.group(2)
                for route in routes:
                    if _match(api_path, route.attrs["path"]):
                        src = next((c.id for c in model.of_kind(Kind.PAGE) if c.attrs.get("file") == jf.rel), jf.group)
                        model.add_relation(Relation(src, route.id, "calls", api_path, Verification.INFERRED,
                                                    evidence=[Evidence(jf.rel, line_at(jf.code, m.start()), None,
                                                                       f"fetch({api_path!r}) matches route path")]))
                        break

    def _middleware(self, ctx: ScanContext, model: ArchitectureModel, idx, pkg: JsPackage, app: Component) -> None:
        base = (pkg.dir + "/") if pkg.dir else ""
        for rel in (f"{base}middleware.ts", f"{base}middleware.js", f"{base}src/middleware.ts", f"{base}src/middleware.js"):
            jf = idx.files.get(rel)
            if jf is None:
                continue
            matchers: List[str] = []
            m = MATCHER_RE.search(jf.code)
            if m:
                matchers = re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))
            auth_related = any(p.startswith(("next-auth", "@auth/", "@clerk/")) for p, _ in jf.packages) or any(
                "auth" in str(b).lower() for b in jf.bindings.values()
            )
            comp = model.add_component(
                Component(
                    id=f"middleware:nextjs:{slugify(pkg.name)}",
                    name="Next.js middleware",
                    kind=Kind.MIDDLEWARE,
                    layer=Layer.FRONTEND,
                    group=jf.group,
                    evidence=[Evidence(rel, line_at(jf.code, m.start()) if m else None, "middleware",
                                       f"matcher {matchers}" if matchers else None)],
                    attrs={"matchers": matchers, "auth": auth_related},
                    keywords=["middleware", "edge", "protect"] + (["auth"] if auth_related else []),
                )
            )
            model.add_relation(Relation(app.id, comp.id, "runs", "before matched routes", Verification.VERIFIED,
                                        evidence=comp.evidence[:1]))
            app.attrs["middleware"] = ["middleware.ts"] + ([f"matcher: {', '.join(matchers)}"] if matchers else [])

    def _nextauth(self, ctx: ScanContext, model: ArchitectureModel, idx, pkg: JsPackage, app: Component,
                  routes: List[Component]) -> None:
        deps = pkg.all_deps()
        if not any(d in deps for d in ("next-auth", "@auth/core")):
            return
        handler = next((r for r in routes if "[...nextauth]" in r.attrs["path"]), None)
        providers: Dict[str, Tuple[str, int]] = {}
        adapter: Optional[Tuple[str, int, str]] = None
        for jf in idx.files.values():
            if pkg.dir and not jf.rel.startswith(pkg.dir + "/"):
                continue
            for m in PROVIDER_RE.finditer(jf.code):
                providers.setdefault(m.group(1), (jf.rel, line_at(jf.code, m.start())))
            for spec, line in jf.packages:
                if spec.endswith("prisma-adapter") and adapter is None:
                    adapter = (jf.rel, line, spec)
        evs = [Evidence(pkg.file, None, "next-auth", "dependency")]
        if handler:
            evs.insert(0, handler.evidence[0])
        verification = Verification.VERIFIED if handler or providers else Verification.INFERRED
        auth = model.add_component(
            Component(
                id="auth:nextauth",
                name="NextAuth.js (Auth.js)",
                kind=Kind.AUTH,
                layer=Layer.FRONTEND,
                verification=verification,
                evidence=evs + [Evidence(f, ln, p) for p, (f, ln) in sorted(providers.items())][:4],
                attrs={"mechanism": "oauth-session", "framework": "NextAuth.js", "providers": sorted(providers),
                       "handler": handler.attrs["path"] if handler else None,
                       "adapter": adapter[2] if adapter else None},
                keywords=["auth", "authentication", "login", "session", "oauth", "nextauth", "signin"] + sorted(providers),
            )
        )
        model.add_relation(Relation(app.id, auth.id, "authenticates_with", "", verification, evidence=auth.evidence[:1]))
        if handler:
            model.add_relation(Relation(auth.id, handler.id, "endpoint", "auth callbacks", Verification.VERIFIED,
                                        evidence=handler.evidence[:1]))
            handler.attrs["auth_endpoint"] = "NextAuth handler"
        for provider, (rel, line) in sorted(providers.items()):
            label = PROVIDER_NAMES.get(provider, f"{provider.title()} OAuth")
            if not label:
                continue
            ext_id = f"ext:{slugify(label)}"
            model.add_component(
                Component(id=ext_id, name=label, kind=Kind.EXTERNAL, layer=Layer.EXTERNAL,
                          evidence=[Evidence(rel, line, provider, "NextAuth provider import")],
                          attrs={"via": "oauth"}, keywords=[provider, "oauth", "identity", "provider", "login"])
            )
            model.add_relation(Relation(auth.id, ext_id, "delegates_to", "OAuth", Verification.VERIFIED,
                                        evidence=[Evidence(rel, line, provider)]))
        if adapter:
            for db in model.of_kind(Kind.DATABASE):
                model.add_relation(Relation(auth.id, db.id, "persists_sessions", adapter[2], Verification.VERIFIED,
                                            evidence=[Evidence(adapter[0], adapter[1], adapter[2])]))
        for mw in model.of_kind(Kind.MIDDLEWARE):
            if mw.attrs.get("auth"):
                model.add_relation(Relation(mw.id, auth.id, "enforces", ", ".join(mw.attrs.get("matchers", [])),
                                            Verification.VERIFIED, evidence=mw.evidence[:1]))
