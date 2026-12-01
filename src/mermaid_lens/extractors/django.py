"""Django: settings, installed apps, models & relationships, URL routing, auth, database."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .. import pyast
from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification
from ..scanner import ScanContext
from .base import Extractor, register
from .manifests import get_deps
from .python import PyIndex, PyModule, get_py_index

SETTINGS_RE = re.compile(r"DJANGO_SETTINGS_MODULE['\"]\s*,\s*['\"]([\w.]+)['\"]")
MODEL_BASES = {"Model", "AbstractUser", "AbstractBaseUser", "PolymorphicModel", "MPTTModel"}
REL_FIELDS = {"ForeignKey": "many-to-one", "OneToOneField": "one-to-one", "ManyToManyField": "many-to-many"}
VIEWSET_METHODS = {
    "ModelViewSet": ["GET", "POST", "PUT", "PATCH", "DELETE"],
    "ReadOnlyModelViewSet": ["GET"],
    "GenericViewSet": ["ANY"],
    "ViewSet": ["ANY"],
}
HTTP_METHODS = ["get", "post", "put", "patch", "delete"]
KNOWN_VIEW_METHODS = {
    "TokenObtainPairView": ["POST"],
    "TokenRefreshView": ["POST"],
    "TokenVerifyView": ["POST"],
    "obtain_auth_token": ["POST"],
    "ObtainAuthToken": ["POST"],
    "LoginView": ["GET", "POST"],
    "LogoutView": ["POST"],
}
AUTH_VIEW_NAMES = {
    "TokenObtainPairView": "obtain JWT pair",
    "TokenRefreshView": "refresh JWT",
    "TokenVerifyView": "verify JWT",
    "obtain_auth_token": "obtain DRF token",
    "ObtainAuthToken": "obtain DRF token",
    "LoginView": "session login",
    "LogoutView": "session logout",
}
DRF_AUTH_CLASSES = {
    "JWTAuthentication": ("auth:jwt", "JWT bearer tokens (Simple JWT)", "jwt"),
    "TokenAuthentication": ("auth:drf-token", "DRF token authentication", "token"),
    "SessionAuthentication": ("auth:django-session", "Django session authentication", "session"),
    "BasicAuthentication": ("auth:basic", "HTTP basic authentication", "basic"),
}


@dataclass
class DjangoSettings:
    files: List[str] = field(default_factory=list)
    values: Dict[str, Tuple[ast.AST, int, str]] = field(default_factory=dict)  # name -> (node, line, file)

    def literal(self, name: str) -> Any:
        item = self.values.get(name)
        return pyast.literal(item[0]) if item else None

    def evidence(self, name: str, detail: Optional[str] = None) -> Optional[Evidence]:
        item = self.values.get(name)
        return Evidence(item[2], item[1], name, detail) if item else None

    def strings(self, name: str) -> List[str]:
        item = self.values.get(name)
        if not item:
            return []
        return [n.value for n in ast.walk(item[0]) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _join(*parts: str) -> str:
    path = "/".join(p.strip("/") for p in parts if p and p.strip("/"))
    path = re.sub(r"^\^|\$$", "", path)
    return "/" + path + ("/" if path and not path.endswith("/") else "")


@register
class DjangoExtractor(Extractor):
    name = "django"
    priority = 40
    description = "Django settings, apps, models, URLs, DRF routers and auth"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        deps = get_deps(ctx)
        return deps.has_py("django") or any(
            "DJANGO_SETTINGS_MODULE" in (ctx.read(p) or "") for p in ctx.glob("manage.py")
        )

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        idx = get_py_index(ctx)
        deps = get_deps(ctx)
        settings = self._settings(ctx, idx)
        ctx.facts["django"] = settings
        model.add_technology("Django", "framework", deps.py_evidence("django")[:1] + [
            Evidence(f) for f in settings.files[:1]
        ])
        manage = ctx.glob("manage.py")
        root_dir = manage[0].rsplit("/", 1)[0] if manage and "/" in manage[0] else ""
        project_pkg = settings.files[0].split("/")[-2] if settings.files and "/" in settings.files[0] else "project"
        app_id = "app:django"
        app = model.add_component(
            Component(
                id=app_id,
                name=f"Django backend ({project_pkg})",
                kind=Kind.APP,
                layer=Layer.BACKEND,
                evidence=[Evidence(f) for f in (manage + settings.files)[:4]],
                attrs={"framework": "Django", "root_dir": root_dir, "settings": settings.files},
                keywords=["django", "backend", "api", "server"],
            )
        )
        if not settings.files:
            model.add_unknown("django", "Django detected but no settings module found; apps/database/auth unknown")

        self._installed_apps(ctx, model, idx, settings, app)
        self._middleware(model, settings, app)
        self._database(ctx, model, settings, app)
        self._models(ctx, model, idx, settings)
        self._urls(ctx, model, idx, settings, app)
        self._auth(ctx, model, settings, app)

    # -- settings --------------------------------------------------------
    def _settings(self, ctx: ScanContext, idx: PyIndex) -> DjangoSettings:
        settings = DjangoSettings()
        candidates: List[str] = []
        for rel in ctx.glob("manage.py", "wsgi.py", "asgi.py", "celery.py"):
            m = SETTINGS_RE.search(ctx.read(rel) or "")
            if m:
                target = idx.by_name.get(m.group(1)) or idx.resolve(m.group(1))
                if target:
                    if target.endswith("__init__.py"):
                        pkg_dir = target.rsplit("/", 1)[0]
                        candidates.extend(p for p in ctx.paths("python") if p.startswith(pkg_dir + "/"))
                    else:
                        candidates.append(target)
        if not candidates:
            candidates = ctx.glob("settings.py", "*/settings/*.py")
        # base/common first so environment-specific overrides win
        def order(p: str) -> Tuple[int, str]:
            name = p.rsplit("/", 1)[-1]
            return (0 if name in ("base.py", "common.py", "__init__.py", "settings.py") else 1, p)

        for rel in sorted(dict.fromkeys(candidates), key=order):
            tree = ctx.python_ast(rel)
            if tree is None:
                continue
            settings.files.append(rel)
            for name, (node, line) in pyast.module_assignments(tree).items():
                if name.isupper():
                    settings.values[name] = (node, line, rel)
            for stmt in getattr(tree, "body", []):
                if isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                    name = stmt.target.id
                    if name in settings.values:
                        prev = settings.values[name]
                        combined = ast.List(elts=[prev[0], stmt.value], ctx=ast.Load())
                        settings.values[name] = (combined, prev[1], prev[2])
        return settings

    # -- apps --------------------------------------------------------------
    def _installed_apps(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex,
                        settings: DjangoSettings, app: Component) -> None:
        apps = settings.strings("INSTALLED_APPS")
        local: List[str] = []
        for entry in apps:
            rel = idx.resolve(entry)
            if not rel:
                continue
            mod = idx.modules.get(rel)
            if mod is None or mod.group is None:
                continue
            label = entry.split(".apps.")[0].rsplit(".", 1)[-1]
            comp = model.get(mod.group)
            if comp is not None:
                comp.attrs["django_app"] = label
                comp.keywords.append(label)
                ev = settings.evidence("INSTALLED_APPS", entry)
                if ev:
                    comp.add_evidence(ev)
                local.append(label)
        app.attrs["installed_apps"] = apps
        app.attrs["local_apps"] = local

    def _middleware(self, model: ArchitectureModel, settings: DjangoSettings, app: Component) -> None:
        mws = settings.strings("MIDDLEWARE")
        if mws:
            app.attrs["middleware"] = [m.rsplit(".", 1)[-1] for m in mws]
            ev = settings.evidence("MIDDLEWARE")
            if ev:
                app.add_evidence(ev)

    # -- database ------------------------------------------------------------
    def _database(self, ctx: ScanContext, model: ArchitectureModel, settings: DjangoSettings,
                  app: Component) -> None:
        item = settings.values.get("DATABASES")
        engine = None
        if item:
            for node in ast.walk(item[0]):
                if isinstance(node, ast.Dict):
                    for k, v in zip(node.keys, node.values):
                        if pyast.str_value(k) == "ENGINE":
                            engine = pyast.str_value(v)
            if engine is None:
                text = ast.dump(item[0])
                for scheme, name in (("postgres", "postgresql"), ("mysql", "mysql"), ("sqlite", "sqlite3")):
                    if scheme in text:
                        engine = f"url:{name}"
                        break
        if not engine:
            if item:
                model.add_unknown("database", "DATABASES is configured dynamically; engine could not be determined")
            return
        db_name = {"postgresql": "PostgreSQL", "postgis": "PostgreSQL", "mysql": "MySQL", "sqlite3": "SQLite",
                   "oracle": "Oracle"}
        key = next((k for k in db_name if k in engine), None)
        if key is None:
            model.add_unknown("database", f"Unrecognised Django database engine {engine!r}")
            return
        tech = db_name[key]
        ev = settings.evidence("DATABASES", f"ENGINE {engine}")
        verification = Verification.VERIFIED if not engine.startswith("url:") else Verification.INFERRED
        model.add_technology(tech, "database", [ev] if ev else [], verification)
        db = model.add_component(
            Component(
                id=f"db:{tech.lower()}",
                name=tech,
                kind=Kind.DATABASE,
                layer=Layer.DATA,
                verification=verification,
                evidence=[ev] if ev else [],
                keywords=["database", "db", tech.lower(), "sql"],
            )
        )
        model.add_relation(Relation(app.id, db.id, "reads_writes", "Django ORM", verification,
                                    evidence=[ev] if ev else []))
        caches = settings.values.get("CACHES")
        if caches and "redis" in ast.dump(caches[0]).lower():
            cev = settings.evidence("CACHES", "redis cache backend")
            model.add_technology("Redis", "cache", [cev] if cev else [])
            cache = model.add_component(
                Component(id="cache:redis", name="Redis", kind=Kind.CACHE, layer=Layer.DATA,
                          evidence=[cev] if cev else [], keywords=["redis", "cache"])
            )
            model.add_relation(Relation(app.id, cache.id, "caches", "cache", evidence=[cev] if cev else []))

    # -- models ----------------------------------------------------------------
    def _models(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex,
                settings: DjangoSettings) -> None:
        classes: Dict[str, Tuple[PyModule, ast.ClassDef]] = {}
        for mod in idx.code_modules():
            if not (mod.rel.endswith("models.py") or "/models/" in mod.rel):
                continue
            tree = ctx.python_ast(mod.rel)
            if tree is None:
                continue
            for cls in pyast.class_defs(tree):
                classes[f"{mod.rel}::{cls.name}"] = (mod, cls)
        model_names = set(MODEL_BASES)
        found: Dict[str, Tuple[PyModule, ast.ClassDef]] = {}
        changed = True
        while changed:
            changed = False
            for key, (mod, cls) in classes.items():
                if key in found:
                    continue
                if any(pyast.last_part(b) in model_names for b in pyast.base_names(cls)):
                    found[key] = (mod, cls)
                    model_names.add(cls.name)
                    changed = True
        if not found:
            return
        auth_user = settings.literal("AUTH_USER_MODEL")
        by_name: Dict[str, List[str]] = {}
        infos: Dict[str, Dict[str, Any]] = {}
        abstract: Dict[str, Dict[str, Any]] = {}
        for key, (mod, cls) in found.items():
            label = self._app_label(mod)
            info = self._model_info(mod, cls, label)
            if info["abstract"]:
                abstract[cls.name] = info
                continue
            mid = f"model:{label}.{cls.name}"
            infos[mid] = info
            by_name.setdefault(cls.name, []).append(mid)
        # inherit fields from abstract parents
        for info in infos.values():
            for base in info["bases"]:
                parent = abstract.get(pyast.last_part(base))
                if parent:
                    info["fields"] = parent["fields"] + [f for f in info["fields"] if f["name"] not in
                                                         {p["name"] for p in parent["fields"]}]
        db_id = next((c.id for c in model.of_kind(Kind.DATABASE)), None)
        for mid, info in infos.items():
            mod: PyModule = info["module"]
            fields = info["fields"]
            if not any(f.get("pk") for f in fields):
                fields = [{"name": "id", "type": "AutoField", "pk": True, "implicit": True}] + fields
            comp = model.add_component(
                Component(
                    id=mid,
                    name=info["class"],
                    kind=Kind.MODEL,
                    layer=Layer.DATA,
                    group=mod.group,
                    evidence=[Evidence(mod.rel, info["line"], info["class"], "Django model")],
                    attrs={
                        "orm": "Django",
                        "app_label": info["label"],
                        "module": mod.name,
                        "class": info["class"],
                        "fields": [{k: v for k, v in f.items() if k != "node"} for f in fields],
                        "table": info.get("table"),
                    },
                    keywords=[info["class"].lower(), info["label"], "model", "table"]
                    + [f["name"] for f in fields][:20],
                )
            )
            if db_id:
                model.add_relation(Relation(comp.id, db_id, "stored_in", "table",
                                            model.get(db_id).verification if model.get(db_id) else Verification.INFERRED,
                                            evidence=comp.evidence[:1]))
        # relationships
        for mid, info in infos.items():
            mod = info["module"]
            for f in info["fields"]:
                target = f.get("target")
                if not target:
                    continue
                tid, verification = self._resolve_target(target, info["label"], mid, by_name, auth_user, model)
                if tid is None:
                    model.add_unknown("database", f"{info['class']}.{f['name']} references unresolved model {target!r}")
                    continue
                model.add_relation(
                    Relation(
                        mid,
                        tid,
                        {"ForeignKey": "foreign_key", "OneToOneField": "one_to_one",
                         "ManyToManyField": "many_to_many"}[f["type"]],
                        f["name"],
                        verification,
                        evidence=[Evidence(mod.rel, f.get("line"), f"{info['class']}.{f['name']}", f["type"])],
                        attrs={"cardinality": REL_FIELDS.get(f["type"], "many-to-one"), "field": f["name"]},
                    )
                )

    def _app_label(self, mod: PyModule) -> str:
        parts = mod.rel.split("/")
        if "models" in parts[:-1]:
            parts = parts[: parts.index("models")]
        else:
            parts = parts[:-1]
        return parts[-1] if parts else "project"

    def _model_info(self, mod: PyModule, cls: ast.ClassDef, label: str) -> Dict[str, Any]:
        fields: List[Dict[str, Any]] = []
        is_abstract = False
        table = None
        for stmt in cls.body:
            if isinstance(stmt, ast.ClassDef) and stmt.name == "Meta":
                for s in stmt.body:
                    if isinstance(s, ast.Assign) and isinstance(s.targets[0], ast.Name):
                        if s.targets[0].id == "abstract" and pyast.literal(s.value) is True:
                            is_abstract = True
                        if s.targets[0].id == "db_table":
                            table = pyast.literal(s.value)
            if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, ast.Call):
                continue
            if not isinstance(stmt.targets[0], ast.Name):
                continue
            ftype = pyast.last_part(pyast.call_name(stmt.value))
            if not (ftype.endswith("Field") or ftype in REL_FIELDS):
                continue
            entry: Dict[str, Any] = {"name": stmt.targets[0].id, "type": ftype, "line": stmt.lineno}
            if pyast.literal(pyast.kwarg(stmt.value, "primary_key")) is True:
                entry["pk"] = True
            if pyast.literal(pyast.kwarg(stmt.value, "unique")) is True:
                entry["unique"] = True
            if ftype in REL_FIELDS:
                tnode = pyast.arg(stmt.value, 0, "to")
                tval = pyast.str_value(tnode) or pyast.dotted(tnode)
                if isinstance(tnode, ast.Call) and pyast.last_part(pyast.call_name(tnode)) == "get_user_model":
                    tval = "settings.AUTH_USER_MODEL"
                entry["target"] = tval
            fields.append(entry)
        return {
            "class": cls.name,
            "line": cls.lineno,
            "module": mod,
            "label": label,
            "fields": fields,
            "abstract": is_abstract,
            "bases": pyast.base_names(cls),
            "table": table,
        }

    def _resolve_target(self, target: str, label: str, mid: str, by_name: Dict[str, List[str]],
                        auth_user: Any, model: ArchitectureModel) -> Tuple[Optional[str], Verification]:
        if target in ("settings.AUTH_USER_MODEL", "AUTH_USER_MODEL"):
            target = auth_user if isinstance(auth_user, str) else "auth.User"
        if target == "self":
            return mid, Verification.VERIFIED
        if "." in target:
            app_label, cls = target.rsplit(".", 1)
            candidate = f"model:{app_label}.{cls}"
            if candidate in model.components:
                return candidate, Verification.VERIFIED
            for cid in by_name.get(cls, []):
                if cid.startswith(f"model:{app_label}."):
                    return cid, Verification.VERIFIED
            if app_label in ("auth", "contenttypes", "sites"):
                comp = model.add_component(
                    Component(
                        id=candidate,
                        name=cls,
                        kind=Kind.MODEL,
                        layer=Layer.DATA,
                        verification=Verification.INFERRED,
                        evidence=[],
                        attrs={"orm": "Django", "builtin": f"django.contrib.{app_label}", "app_label": app_label,
                               "fields": [{"name": "id", "type": "AutoField", "pk": True}]},
                        keywords=[cls.lower(), app_label, "model", "builtin"],
                    )
                )
                return comp.id, Verification.VERIFIED
            return None, Verification.UNKNOWN
        ids = by_name.get(target, [])
        same_app = [i for i in ids if i.startswith(f"model:{label}.")]
        if same_app:
            return same_app[0], Verification.VERIFIED
        if len(ids) == 1:
            return ids[0], Verification.VERIFIED
        if ids:
            return ids[0], Verification.INFERRED
        return None, Verification.UNKNOWN

    # -- urls ------------------------------------------------------------------
    def _urls(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex, settings: DjangoSettings,
              app: Component) -> None:
        root_conf = settings.literal("ROOT_URLCONF")
        start = idx.by_name.get(root_conf) if isinstance(root_conf, str) else None
        if start is None:
            urls = ctx.glob("urls.py")
            start = min(urls, key=lambda p: (p.count("/"), p)) if urls else None
        if start is None:
            model.add_unknown("routes", "No Django ROOT_URLCONF / urls.py found; HTTP routes unknown")
            return
        app.attrs["root_urlconf"] = start
        seen: set = set()
        self._walk_urlconf(ctx, model, idx, start, "", seen, app)

    def _walk_urlconf(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex, rel: str, prefix: str,
                      seen: set, app: Component) -> None:
        if (rel, prefix) in seen or len(seen) > 200:
            return
        seen.add((rel, prefix))
        tree = ctx.python_ast(rel)
        mod = idx.modules.get(rel)
        if tree is None or mod is None:
            return
        routers: Dict[str, List[Tuple[str, str, int]]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and pyast.last_part(pyast.call_name(node)) == "register":
                owner = pyast.dotted(node.func.value) if isinstance(node.func, ast.Attribute) else None
                route = pyast.str_value(pyast.arg(node, 0, "prefix"))
                view = pyast.dotted(pyast.arg(node, 1, "viewset"))
                if owner and route is not None and view:
                    routers.setdefault(owner, []).append((route, view, node.lineno))
        patterns = pyast.module_assignments(tree).get("urlpatterns")
        entries: List[ast.Call] = []
        if patterns:
            entries = [n for n in ast.walk(patterns[0]) if isinstance(n, ast.Call)
                       and pyast.last_part(pyast.call_name(n)) in ("path", "re_path", "url")]
        for stmt in getattr(tree, "body", []):  # urlpatterns += [...]
            if isinstance(stmt, ast.AugAssign) and getattr(stmt.target, "id", None) == "urlpatterns":
                entries.extend(n for n in ast.walk(stmt.value) if isinstance(n, ast.Call)
                               and pyast.last_part(pyast.call_name(n)) in ("path", "re_path", "url"))
        for call in entries:
            route = pyast.str_value(pyast.arg(call, 0, "route")) or ""
            view = pyast.arg(call, 1, "view")
            full = _join(prefix, route)
            if isinstance(view, ast.Call) and pyast.last_part(pyast.call_name(view)) == "include":
                target = pyast.arg(view, 0)
                tname = pyast.str_value(target)
                if isinstance(target, ast.Tuple) and target.elts:
                    tname = pyast.str_value(target.elts[0])
                if tname:
                    trel = idx.by_name.get(tname) or idx.resolve(tname)
                    if trel:
                        self._walk_urlconf(ctx, model, idx, trel, full, seen, app)
                    continue
                owner = pyast.dotted(target)
                if owner and owner.endswith(".urls"):
                    rname = owner[: -len(".urls")]
                    for rroute, rview, line in routers.get(rname, []):
                        self._add_route(ctx, model, idx, mod, _join(full, rroute), rview, line, app, viewset=True)
                continue
            handler = pyast.dotted(view.func) if isinstance(view, ast.Call) else pyast.dotted(view)
            if handler and handler.endswith("site.urls"):
                self._add_route(ctx, model, idx, mod, full, "django.contrib.admin", call.lineno, app,
                                name="admin", admin=True)
                continue
            if handler and handler.endswith(".as_view"):
                handler = handler[: -len(".as_view")]
            if handler:
                self._add_route(ctx, model, idx, mod, full, handler, call.lineno, app,
                                name=pyast.str_value(pyast.kwarg(call, "name")))

    def _add_route(self, ctx: ScanContext, model: ArchitectureModel, idx: PyIndex, urls_mod: PyModule,
                   path: str, handler: str, line: int, app: Component, viewset: bool = False,
                   name: Optional[str] = None, admin: bool = False) -> None:
        head, _, symbol = handler.rpartition(".")
        if head:
            first = head.split(".")[0]
            base = urls_mod.imported_names.get(first)
            full = (base + head[len(first):] if base else head) + "." + symbol
        else:
            full = urls_mod.imported_names.get(symbol, "")
        handler_rel = idx.resolve(full.rpartition(".")[0]) if full else None
        handler_mod = idx.modules.get(handler_rel) if handler_rel else None
        methods = KNOWN_VIEW_METHODS.get(symbol) or self._methods(ctx, handler_mod, symbol, viewset)
        if admin:
            methods, symbol = ["ANY"], "Django admin site"
        method_label = ",".join(methods)
        rid = f"route:django:{path}"
        auth_purpose = AUTH_VIEW_NAMES.get(symbol)
        comp = model.add_component(
            Component(
                id=rid,
                name=f"{method_label} {path}",
                kind=Kind.ROUTE,
                layer=Layer.BACKEND,
                group=handler_mod.group if handler_mod else urls_mod.group,
                evidence=[Evidence(urls_mod.rel, line, handler, "URL pattern")]
                + ([Evidence(handler_mod.rel, None, symbol, "view")] if handler_mod else []),
                attrs={"methods": methods, "path": path, "handler": symbol, "handler_file": handler_rel,
                       "framework": "Django", "viewset": viewset, "url_name": name,
                       "auth_endpoint": auth_purpose},
                keywords=[p for p in re.split(r"[/{}<>:_\-]", path) if p] + [symbol.lower(), "endpoint", "route", "api"],
            )
        )
        if handler_mod and handler_mod.group:
            model.add_relation(Relation(comp.id, handler_mod.group, "handled_by", symbol, Verification.VERIFIED,
                                        evidence=[Evidence(urls_mod.rel, line, handler)]))
        elif not handler_mod and not auth_purpose and not admin and symbol not in KNOWN_VIEW_METHODS:
            comp.verification = Verification.INFERRED
            comp.attrs["note"] = "view implementation not found in project sources"
        model.add_relation(Relation(app.id, comp.id, "exposes", "", Verification.VERIFIED,
                                    evidence=[Evidence(urls_mod.rel, line)]))

    def _methods(self, ctx: ScanContext, mod: Optional[PyModule], symbol: str, viewset: bool) -> List[str]:
        if mod is None:
            return ["ANY"]
        tree = ctx.python_ast(mod.rel)
        if tree is None:
            return ["ANY"]
        for node in getattr(tree, "body", []):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == symbol:
                for dname, dcall in pyast.decorator_calls(node):
                    last = pyast.last_part(dname)
                    if last in ("api_view", "require_http_methods") and dcall is not None and dcall.args:
                        vals = pyast.literal(dcall.args[0])
                        if isinstance(vals, (list, tuple)):
                            return [str(v).upper() for v in vals]
                    if last.startswith("require_") and last[8:].upper() in ("GET", "POST", "SAFE"):
                        return [last[8:].upper()]
                return ["ANY"]
            if isinstance(node, ast.ClassDef) and node.name == symbol:
                for base in pyast.base_names(node):
                    if pyast.last_part(base) in VIEWSET_METHODS:
                        return VIEWSET_METHODS[pyast.last_part(base)]
                defined = [n.name.upper() for n in node.body
                           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in HTTP_METHODS]
                return defined or ["ANY"]
        return ["ANY"]

    # -- auth --------------------------------------------------------------
    def _auth(self, ctx: ScanContext, model: ArchitectureModel, settings: DjangoSettings, app: Component) -> None:
        installed = settings.strings("INSTALLED_APPS")
        user_model = settings.literal("AUTH_USER_MODEL")
        auth_ids: List[str] = []
        if "django.contrib.auth" in installed:
            ev = settings.evidence("INSTALLED_APPS", "django.contrib.auth")
            mws = settings.strings("MIDDLEWARE")
            evs = [ev] if ev else []
            if any("AuthenticationMiddleware" in m for m in mws):
                mev = settings.evidence("MIDDLEWARE", "AuthenticationMiddleware")
                if mev:
                    evs.append(mev)
            model.add_component(
                Component(
                    id="auth:django-session",
                    name="Django authentication (sessions)",
                    kind=Kind.AUTH,
                    layer=Layer.BACKEND,
                    evidence=evs,
                    attrs={"mechanism": "session", "framework": "Django", "user_model": user_model or "auth.User"},
                    keywords=["auth", "authentication", "login", "session", "user", "password"],
                )
            )
            auth_ids.append("auth:django-session")
        rf = settings.values.get("REST_FRAMEWORK")
        if rf:
            for node in ast.walk(rf[0]):
                s = pyast.str_value(node) if isinstance(node, ast.Constant) else None
                if not s:
                    continue
                cls = s.rsplit(".", 1)[-1]
                if cls in DRF_AUTH_CLASSES:
                    aid, label, mech = DRF_AUTH_CLASSES[cls]
                    model.add_component(
                        Component(
                            id=aid,
                            name=label,
                            kind=Kind.AUTH,
                            layer=Layer.BACKEND,
                            evidence=[Evidence(rf[2], rf[1], "REST_FRAMEWORK", s)],
                            attrs={"mechanism": mech, "framework": "Django REST Framework",
                                   "user_model": user_model or "auth.User"},
                            keywords=["auth", "authentication", "token", mech, "login", "user"],
                        )
                    )
                    if aid not in auth_ids:
                        auth_ids.append(aid)
                    if mech == "jwt":
                        model.add_technology("JWT", "auth", [Evidence(rf[2], rf[1], "REST_FRAMEWORK", s)])
        for route in model.of_kind(Kind.ROUTE):
            purpose = route.attrs.get("auth_endpoint")
            if not purpose:
                continue
            target = "auth:jwt" if "JWT" in purpose else "auth:drf-token" if "DRF" in purpose else "auth:django-session"
            if target not in model.components and auth_ids:
                target = auth_ids[0]
            if target in model.components:
                model.add_relation(Relation(target, route.id, "endpoint", purpose, Verification.VERIFIED,
                                            evidence=route.evidence[:1]))
        user_comp = None
        if isinstance(user_model, str) and "." in user_model:
            label, cls = user_model.rsplit(".", 1)
            user_comp = model.get(f"model:{label}.{cls}")
        for aid in auth_ids:
            comp = model.get(aid)
            if comp is None:
                continue
            model.add_relation(Relation(app.id, aid, "authenticates_with", "", Verification.VERIFIED,
                                        evidence=comp.evidence[:1]))
            if user_comp is not None:
                ev = settings.evidence("AUTH_USER_MODEL", str(user_model))
                model.add_relation(Relation(aid, user_comp.id, "authenticates", "user model",
                                            Verification.VERIFIED, evidence=[ev] if ev else []))
