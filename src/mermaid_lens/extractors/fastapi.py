"""FastAPI: app instances, routers & prefixes, routes, middleware, auth dependencies, background tasks."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .. import pyast
from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification
from ..scanner import ScanContext
from .base import Extractor, register
from .celery import split_words
from .manifests import get_deps
from .python import PyIndex, PyModule, get_py_index

ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "api_route", "websocket"}
AUTH_SCHEMES = {
    "OAuth2PasswordBearer": ("auth:oauth2-bearer", "OAuth2 password flow + bearer token", "oauth2-bearer"),
    "OAuth2AuthorizationCodeBearer": ("auth:oauth2-code", "OAuth2 authorization code + bearer token", "oauth2-code"),
    "HTTPBearer": ("auth:http-bearer", "HTTP bearer token", "bearer"),
    "HTTPBasic": ("auth:http-basic", "HTTP basic authentication", "basic"),
    "APIKeyHeader": ("auth:api-key", "API key header", "api-key"),
    "APIKeyQuery": ("auth:api-key", "API key (query)", "api-key"),
    "APIKeyCookie": ("auth:api-key", "API key (cookie)", "api-key"),
}

RouterKey = Tuple[str, str]  # (module rel, variable name)


@dataclass
class RouteDef:
    module: PyModule
    var: str
    method: str
    path: str
    func: str
    line: int
    deps: List[str] = field(default_factory=list)
    background: List[Tuple[str, int]] = field(default_factory=list)
    uses_password_form: bool = False


def _join(*parts: str) -> str:
    path = "/".join(p.strip("/") for p in parts if p and p.strip("/"))
    return "/" + path


@register
class FastAPIExtractor(Extractor):
    name = "fastapi"
    priority = 45
    description = "FastAPI apps, routers, routes, middleware, auth and background tasks"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return get_deps(ctx).has_py("fastapi") or any(
            "FastAPI(" in (ctx.read(p) or "") for p in ctx.paths("python")[:2000]
        )

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        idx = get_py_index(ctx)
        deps = get_deps(ctx)
        model.add_technology("FastAPI", "framework", deps.py_evidence("fastapi")[:1])
        apps: Dict[RouterKey, Evidence] = {}
        routers: Dict[RouterKey, Tuple[str, Evidence]] = {}
        includes: List[Tuple[RouterKey, RouterKey, str, Evidence]] = []
        routes: List[RouteDef] = []
        middleware: List[Tuple[str, Evidence]] = []
        auth_schemes: Dict[str, Tuple[str, Evidence, Dict[str, str]]] = {}  # var -> (scheme class, ev, info)
        dep_funcs: Dict[str, List[str]] = {}  # func name -> names it Depends() on

        for mod in idx.code_modules():
            text = ctx.read(mod.rel) or ""
            if "fastapi" not in text and "APIRouter" not in text and "Depends" not in text:
                continue
            tree = ctx.python_ast(mod.rel)
            if tree is None:
                continue
            for name, (node, line) in pyast.module_assignments(tree).items():
                cname = pyast.last_part(pyast.call_name(node))
                if cname == "FastAPI":
                    apps[(mod.rel, name)] = Evidence(mod.rel, line, name, "FastAPI()")
                elif cname == "APIRouter":
                    prefix = pyast.str_value(pyast.kwarg(node, "prefix")) or ""  # type: ignore[arg-type]
                    routers[(mod.rel, name)] = (prefix, Evidence(mod.rel, line, name, f"APIRouter(prefix={prefix!r})"))
                elif cname in AUTH_SCHEMES:
                    info = {}
                    token_url = pyast.str_value(pyast.kwarg(node, "tokenUrl"))  # type: ignore[arg-type]
                    if token_url:
                        info["token_url"] = token_url
                    auth_schemes[name] = (cname, Evidence(mod.rel, line, name, f"{cname}()"), info)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr == "include_router":
                        parent = pyast.dotted(node.func.value)
                        child = pyast.dotted(pyast.arg(node, 0, "router"))
                        if parent and child:
                            prefix = pyast.str_value(pyast.kwarg(node, "prefix")) or ""
                            includes.append(((mod.rel, parent), self._ref(idx, mod, child), prefix,
                                             Evidence(mod.rel, node.lineno, child, f"include_router(prefix={prefix!r})")))
                    elif node.func.attr == "add_middleware":
                        mw = pyast.dotted(pyast.arg(node, 0)) or "middleware"
                        middleware.append((pyast.last_part(mw), Evidence(mod.rel, node.lineno, mw)))
            for fn in pyast.functions(tree):
                params = self._depends(fn)
                if params:
                    dep_funcs[fn.name] = params
                for dname, dcall in pyast.decorator_calls(fn):
                    var, _, method = dname.rpartition(".")
                    if method not in ROUTE_METHODS or not var or dcall is None:
                        if method == "middleware" and var:
                            middleware.append((fn.name, Evidence(mod.rel, fn.lineno, fn.name, "@middleware")))
                        continue
                    path = pyast.str_value(pyast.arg(dcall, 0, "path"))
                    if path is None:
                        continue
                    deps_list = params + [
                        pyast.dotted(pyast.arg(d, 0, "dependency")) or ""
                        for d in ast.walk(pyast.kwarg(dcall, "dependencies") or ast.List(elts=[], ctx=ast.Load()))
                        if isinstance(d, ast.Call) and pyast.last_part(pyast.call_name(d)) in ("Depends", "Security")
                    ]
                    route = RouteDef(mod, var, method.upper() if method != "api_route" else "ANY", path, fn.name,
                                     fn.lineno, [d for d in deps_list if d])
                    route.uses_password_form = "OAuth2PasswordRequestForm" in ast.dump(fn.args)
                    route.background = self._background(fn)
                    routes.append(route)

        if not apps and not routes:
            model.add_unknown("fastapi", "FastAPI dependency declared but no app or routes found")
            return

        prefixes = self._resolve_prefixes(apps, routers, includes)
        app_components: Dict[RouterKey, Component] = {}
        for key, ev in sorted(apps.items()):
            mod = idx.modules[key[0]]
            root_dir = mod.rel.split("/")[0] if "/" in mod.rel else ""
            app_components[key] = model.add_component(
                Component(
                    id=f"app:fastapi:{mod.name}",
                    name=f"FastAPI app ({mod.name})",
                    kind=Kind.APP,
                    layer=Layer.BACKEND,
                    group=mod.group,
                    evidence=[ev],
                    attrs={"framework": "FastAPI", "root_dir": root_dir, "entry": mod.rel,
                           "middleware": [m for m, _ in middleware]},
                    keywords=["fastapi", "backend", "api", "server", "app"],
                )
            )
        default_app = next(iter(app_components.values()), None)

        # auth -----------------------------------------------------------
        auth_dep_names: Set[str] = set()
        for var, (cls, ev, info) in auth_schemes.items():
            aid, label, mech = AUTH_SCHEMES[cls]
            jwt_lib = self._jwt_lib(idx, ev.file)
            attrs = {"mechanism": mech, "framework": "FastAPI", **info}
            evs = [ev]
            if jwt_lib:
                attrs["token_format"] = "JWT"
                evs.append(jwt_lib)
                model.add_technology("JWT", "auth", [jwt_lib])
            model.add_component(Component(id=aid, name=label, kind=Kind.AUTH, layer=Layer.BACKEND, evidence=evs,
                                          attrs=attrs, keywords=["auth", "authentication", "token", "login", mech,
                                                                 "oauth2", "bearer", "jwt", "user"]))
            auth_dep_names.add(var)
            if default_app is not None:
                model.add_relation(Relation(default_app.id, aid, "authenticates_with", "", evidence=[ev]))
        changed = True
        while changed:  # functions that (transitively) depend on an auth scheme
            changed = False
            for fname, fdeps in dep_funcs.items():
                if fname not in auth_dep_names and any(pyast.last_part(d) in auth_dep_names for d in fdeps):
                    auth_dep_names.add(fname)
                    changed = True

        # routes ---------------------------------------------------------
        for r in routes:
            key = (r.module.rel, r.var)
            if key in prefixes:
                full, verification = _join(prefixes[key], r.path), Verification.VERIFIED
            elif key in routers:
                full, verification = _join(routers[key][0], r.path), Verification.INFERRED
                model.add_unknown("routes", f"Router {r.module.rel}:{r.var} is not included in any app; "
                                            f"its paths may be incomplete")
            else:
                full, verification = _join(r.path), Verification.VERIFIED
            if full != "/" and not full.endswith("/") and r.path.endswith("/"):
                full += "/"
            needs_auth = [d for d in r.deps if pyast.last_part(d) in auth_dep_names]
            rid = f"route:fastapi:{r.method} {full}"
            comp = model.add_component(
                Component(
                    id=rid,
                    name=f"{r.method} {full}",
                    kind=Kind.ROUTE,
                    layer=Layer.BACKEND,
                    group=r.module.group,
                    verification=verification,
                    evidence=[Evidence(r.module.rel, r.line, r.func, f"@{r.var}.{r.method.lower()}({r.path!r})")],
                    attrs={"methods": [r.method], "path": full, "handler": r.func, "handler_file": r.module.rel,
                           "framework": "FastAPI", "dependencies": r.deps, "auth_required": bool(needs_auth),
                           "auth_endpoint": "token endpoint" if r.uses_password_form else None},
                    keywords=[p for p in re.split(r"[/{}_\-]", full) if p] + [w.lower() for w in split_words(r.func)]
                    + ["endpoint", "route", "api"],
                )
            )
            if r.module.group:
                model.add_relation(Relation(rid, r.module.group, "handled_by", r.func, Verification.VERIFIED,
                                            evidence=comp.evidence[:1]))
            owner = self._owner_app(key, apps, includes, app_components) or default_app
            if owner is not None:
                model.add_relation(Relation(owner.id, rid, "exposes", "", verification, evidence=comp.evidence[:1]))
            for aid in [c.id for c in model.of_kind(Kind.AUTH) if c.attrs.get("framework") == "FastAPI"]:
                if needs_auth:
                    model.add_relation(Relation(rid, aid, "requires_auth", needs_auth[0], Verification.VERIFIED,
                                                evidence=comp.evidence[:1]))
                if r.uses_password_form:
                    model.add_relation(Relation(aid, rid, "endpoint", "token endpoint", Verification.VERIFIED,
                                                evidence=comp.evidence[:1]))
            self._background_tasks(model, idx, r, comp)

        if middleware and default_app is not None:
            default_app.attrs["middleware"] = [m for m, _ in middleware]
            default_app.add_evidence(*[ev for _, ev in middleware])

    # ------------------------------------------------------------------
    def _ref(self, idx: PyIndex, mod: PyModule, expr: str) -> RouterKey:
        """Resolve ``users.router`` / ``users_router`` to (module rel, var)."""
        head, _, var = expr.rpartition(".")
        if head:
            full = mod.imported_names.get(head.split(".")[0], head)
            full = full + head[len(head.split(".")[0]):]
            rel = idx.by_name.get(full) or idx.resolve(full)
            return (rel or mod.rel, var)
        full = mod.imported_names.get(var)
        if full:
            mname, _, real_var = full.rpartition(".")
            rel = idx.by_name.get(mname) or idx.resolve(mname)
            if rel:
                return (rel, real_var)
        return (mod.rel, var)

    def _resolve_prefixes(self, apps: Dict[RouterKey, Evidence], routers: Dict[RouterKey, Tuple[str, Evidence]],
                          includes: List[Tuple[RouterKey, RouterKey, str, Evidence]]) -> Dict[RouterKey, str]:
        prefixes: Dict[RouterKey, str] = {key: "" for key in apps}
        changed = True
        guard = 0
        while changed and guard < 50:
            changed = False
            guard += 1
            for parent, child, inc_prefix, _ in includes:
                if parent in prefixes:
                    own = routers.get(child, ("", None))[0]
                    value = _join(prefixes[parent], inc_prefix, own)
                    if prefixes.get(child) != value:
                        prefixes[child] = value
                        changed = True
        return prefixes

    def _owner_app(self, key: RouterKey, apps: Dict[RouterKey, Evidence], includes: List[Tuple[RouterKey, RouterKey, str, Evidence]],
                   app_components: Dict[RouterKey, Component]) -> Optional[Component]:
        seen = set()
        frontier = [key]
        while frontier:
            cur = frontier.pop()
            if cur in app_components:
                return app_components[cur]
            if cur in seen:
                continue
            seen.add(cur)
            frontier.extend(p for p, c, _, _ in includes if c == cur)
        return None

    def _depends(self, fn: ast.AST) -> List[str]:
        out = []
        args = getattr(fn, "args", None)
        if args is None:
            return out
        for default in list(args.defaults) + [d for d in args.kw_defaults if d is not None]:
            if isinstance(default, ast.Call) and pyast.last_part(pyast.call_name(default)) in ("Depends", "Security"):
                target = pyast.dotted(pyast.arg(default, 0, "dependency"))
                if target:
                    out.append(target)
        for a in list(args.args) + list(args.kwonlyargs):  # Annotated[User, Depends(get_current_user)]
            ann = a.annotation
            if ann is not None:
                for sub in ast.walk(ann):
                    if isinstance(sub, ast.Call) and pyast.last_part(pyast.call_name(sub)) in ("Depends", "Security"):
                        target = pyast.dotted(pyast.arg(sub, 0, "dependency"))
                        if target:
                            out.append(target)
        return out

    def _background(self, fn: ast.AST) -> List[Tuple[str, int]]:
        out = []
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_task":
                target = pyast.dotted(pyast.arg(node, 0, "func"))
                if target:
                    out.append((target, node.lineno))
        return out

    def _background_tasks(self, model: ArchitectureModel, idx: PyIndex, r: RouteDef, route: Component) -> None:
        if not r.background:
            return
        worker = model.add_component(
            Component(
                id="worker:fastapi-background",
                name="FastAPI BackgroundTasks (in-process)",
                kind=Kind.WORKER,
                layer=Layer.BACKEND,
                evidence=[Evidence(r.module.rel, r.background[0][1], "BackgroundTasks")],
                attrs={"framework": "FastAPI", "in_process": True},
                keywords=["background", "tasks", "async", "jobs", "fastapi"],
            )
        )
        for target, line in r.background:
            first = target.split(".")[0]
            full = r.module.imported_names.get(first, f"{r.module.name}.{first}") + target[len(first):]
            mname, _, func = full.rpartition(".")
            rel = idx.by_name.get(mname) or idx.resolve(mname)
            tmod = idx.modules.get(rel) if rel else None
            tid = f"task:{mname}.{func}"
            model.add_component(
                Component(
                    id=tid,
                    name=func,
                    kind=Kind.TASK,
                    layer=Layer.BACKEND,
                    group=tmod.group if tmod else r.module.group,
                    evidence=[Evidence(r.module.rel, line, func, "background_tasks.add_task")],
                    attrs={"framework": "FastAPI BackgroundTasks", "module": mname, "retries": False},
                    keywords=[w.lower() for w in split_words(func)] + ["background", "task", "job"],
                )
            )
            model.add_relation(Relation(route.id, tid, "enqueues", "add_task", Verification.VERIFIED,
                                        evidence=[Evidence(r.module.rel, line, func)]))
            model.add_relation(Relation(worker.id, tid, "executes", "", Verification.VERIFIED,
                                        evidence=[Evidence(r.module.rel, line, func)]))

    def _jwt_lib(self, idx: PyIndex, rel: str) -> Optional[Evidence]:
        mod = idx.modules.get(rel)
        if mod is None:
            return None
        for name, line in mod.external:
            if name.split(".")[0] in ("jose", "jwt", "authlib", "pyjwt"):
                return Evidence(rel, line, name, "JWT library import")
        return None
