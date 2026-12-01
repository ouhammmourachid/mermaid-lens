"""SQLAlchemy / SQLModel declarative models, relationships, engine & database URL."""

from __future__ import annotations

import ast
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import pyast
from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification
from ..scanner import ScanContext
from .base import Extractor, register
from .manifests import get_deps
from .python import PyModule, get_py_index

DB_URL_RE = re.compile(r"\b(postgres(?:ql)?|mysql|mariadb|sqlite|mssql|oracle)(?:\+\w+)?://", re.I)
DB_NAMES = {"postgres": "PostgreSQL", "postgresql": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB",
            "sqlite": "SQLite", "mssql": "SQL Server", "oracle": "Oracle"}


def _annotation_type(node: Optional[ast.AST]) -> Tuple[str, Optional[str], bool]:
    """Mapped[Optional[int]] -> ("int", None, False); Mapped[list["Item"]] -> ("list", "Item", True)."""
    if node is None:
        return "", None, False
    if isinstance(node, ast.Subscript):
        outer = pyast.last_part(pyast.dotted(node.value))
        inner = node.slice
        if outer in ("Mapped", "Optional"):
            return _annotation_type(inner)
        if outer in ("list", "List", "set", "Set"):
            t, _, _ = _annotation_type(inner)
            return "list", t, True
        return outer, None, False
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, node.value, False
    if isinstance(node, ast.BinOp):  # int | None
        return _annotation_type(node.left)
    return pyast.last_part(pyast.dotted(node)) or "", None, False


def detect_database_urls(ctx: ScanContext) -> List[Tuple[str, Evidence]]:
    """Database URLs in Python sources and env templates (never real .env files)."""
    found: List[Tuple[str, Evidence]] = []
    candidates = ctx.paths("python") + ctx.glob(".env.example", ".env.sample", ".env.template", "*.env.example",
                                                "alembic.ini", "*/alembic.ini")
    for rel in candidates:
        text = ctx.read(rel) or ""
        for m in DB_URL_RE.finditer(text):
            name = DB_NAMES.get(m.group(1).lower())
            if name:
                found.append((name, Evidence(rel, text.count("\n", 0, m.start()) + 1, None,
                                             f"{m.group(0)}… connection URL")))
    return found


@register
class SQLAlchemyExtractor(Extractor):
    name = "sqlalchemy"
    priority = 35
    description = "SQLAlchemy/SQLModel models, foreign keys, relationships and engine"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        deps = get_deps(ctx)
        return deps.has_py("sqlalchemy", "sqlmodel", "flask-sqlalchemy") or any(
            "declarative_base" in (ctx.read(p) or "") or "DeclarativeBase" in (ctx.read(p) or "")
            for p in ctx.paths("python")[:2000]
        )

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        idx = get_py_index(ctx)
        bases = {"SQLModel"}
        classes: List[Tuple[PyModule, ast.ClassDef]] = []
        for mod in idx.code_modules():
            tree = ctx.python_ast(mod.rel)
            if tree is None:
                continue
            for name, (node, _) in pyast.module_assignments(tree).items():
                if pyast.last_part(pyast.call_name(node)) in ("declarative_base", "generate_base"):
                    bases.add(name)
            for cls in pyast.class_defs(tree):
                if any(pyast.last_part(b) in ("DeclarativeBase", "DeclarativeBaseNoMeta") for b in pyast.base_names(cls)):
                    bases.add(cls.name)
                classes.append((mod, cls))
        model_classes: Dict[str, Tuple[PyModule, ast.ClassDef]] = {}
        changed = True
        known = set(bases)
        while changed:
            changed = False
            for mod, cls in classes:
                if cls.name in model_classes or cls.name in bases:
                    continue
                if any(pyast.last_part(b) in known for b in pyast.base_names(cls)):
                    known.add(cls.name)
                    model_classes[cls.name] = (mod, cls)
                    changed = True
        infos: Dict[str, Dict[str, Any]] = {}
        for name, (mod, cls) in model_classes.items():
            info = self._info(mod, cls)
            if info is not None:
                infos[name] = info
        if not infos:
            return
        model.add_technology("SQLAlchemy" if not get_deps(ctx).has_py("sqlmodel") else "SQLModel", "orm",
                             get_deps(ctx).py_evidence("sqlalchemy")[:1] or get_deps(ctx).py_evidence("sqlmodel")[:1])
        db_id = self._database(ctx, model)
        by_table = {info["table"]: name for name, info in infos.items()}
        for name, info in infos.items():
            mod = info["module"]
            comp = model.add_component(
                Component(
                    id=f"model:{info['table']}",
                    name=name,
                    kind=Kind.MODEL,
                    layer=Layer.DATA,
                    group=mod.group,
                    evidence=[Evidence(mod.rel, info["line"], name, f"SQLAlchemy model (table {info['table']})")],
                    attrs={"orm": "SQLAlchemy", "module": mod.name, "class": name, "table": info["table"],
                           "fields": info["fields"]},
                    keywords=[name.lower(), info["table"], "model", "table"] + [f["name"] for f in info["fields"]][:20],
                )
            )
            if db_id:
                model.add_relation(Relation(comp.id, db_id, "stored_in", "table",
                                            model.components[db_id].verification, evidence=comp.evidence[:1]))
        for name, info in infos.items():
            src = f"model:{info['table']}"
            mod = info["module"]
            for f in info["fields"]:
                if f.get("fk"):
                    table = f["fk"].split(".")[0]
                    target = by_table.get(table)
                    if target is None:
                        model.add_unknown("database", f"{name}.{f['name']} references unknown table {table!r}")
                        continue
                    model.add_relation(Relation(src, f"model:{table}", "foreign_key", f["name"], Verification.VERIFIED,
                                                evidence=[Evidence(mod.rel, f["line"], f"{name}.{f['name']}", f"ForeignKey({f['fk']!r})")],
                                                attrs={"cardinality": "one-to-one" if f.get("unique") else "many-to-one",
                                                       "field": f["name"]}))
            for rel in info["relationships"]:
                target = rel["target"]
                if target not in infos:
                    continue
                tgt = f"model:{infos[target]['table']}"
                exists = any(
                    r.kind == "foreign_key" and {r.source, r.target} == {src, tgt} for r in model.relations.values()
                )
                if not exists:
                    model.add_relation(Relation(src, tgt, "relationship", rel["name"], Verification.VERIFIED,
                                                evidence=[Evidence(mod.rel, rel["line"], f"{name}.{rel['name']}", "relationship()")],
                                                attrs={"cardinality": "one-to-many" if rel["many"] else "many-to-one",
                                                       "field": rel["name"]}))
        for app in model.of_kind(Kind.APP):
            if app.attrs.get("framework") in ("FastAPI", "Flask") and db_id:
                model.add_relation(Relation(app.id, db_id, "reads_writes", "SQLAlchemy",
                                            model.components[db_id].verification,
                                            evidence=model.components[db_id].evidence[:1]))

    def _info(self, mod: PyModule, cls: ast.ClassDef) -> Optional[Dict[str, Any]]:
        table = None
        abstract = False
        is_table = pyast.class_keyword(cls, "table") is True
        fields: List[Dict[str, Any]] = []
        relationships: List[Dict[str, Any]] = []
        for stmt in cls.body:
            target: Optional[str] = None
            value: Optional[ast.AST] = None
            annotation: Optional[ast.AST] = None
            if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name):
                target, value = stmt.targets[0].id, stmt.value
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                target, value, annotation = stmt.target.id, stmt.value, stmt.annotation
            if target is None:
                continue
            if target == "__tablename__":
                table = pyast.literal(value)
                continue
            if target == "__abstract__":
                abstract = pyast.literal(value) is True
                continue
            if target.startswith("__"):
                continue
            cname = pyast.last_part(pyast.call_name(value)) if value is not None else ""
            ann_type, ann_target, many = _annotation_type(annotation)
            if cname == "relationship":
                rtarget = pyast.str_value(pyast.arg(value, 0, "argument")) or pyast.dotted(pyast.arg(value, 0)) or ann_target  # type: ignore[arg-type]
                if rtarget:
                    relationships.append({"name": target, "target": rtarget.strip("'\""), "line": stmt.lineno,
                                          "many": many or pyast.literal(pyast.kwarg(value, "uselist")) is True})  # type: ignore[arg-type]
                continue
            if cname in ("Column", "mapped_column", "Field") or (annotation is not None and value is None
                                                                  and ann_type and ann_type != "list"):
                entry: Dict[str, Any] = {"name": target, "type": ann_type or "column", "line": stmt.lineno}
                if value is not None and isinstance(value, ast.Call):
                    for a in value.args:
                        if isinstance(a, ast.Call) and pyast.last_part(pyast.call_name(a)) == "ForeignKey":
                            fk = pyast.str_value(pyast.arg(a, 0))
                            if fk:
                                entry["fk"] = fk
                        elif not entry.get("_typed"):
                            tname = pyast.last_part(pyast.dotted(a.func) if isinstance(a, ast.Call) else pyast.dotted(a))
                            if tname and tname[0].isupper():
                                entry["type"] = tname
                                entry["_typed"] = True
                    fk_kw = pyast.str_value(pyast.kwarg(value, "foreign_key"))
                    if fk_kw:
                        entry["fk"] = fk_kw
                    if pyast.literal(pyast.kwarg(value, "primary_key")) is True:
                        entry["pk"] = True
                    if pyast.literal(pyast.kwarg(value, "unique")) is True:
                        entry["unique"] = True
                entry.pop("_typed", None)
                fields.append(entry)
        if abstract or (table is None and not is_table):
            return None
        return {"module": mod, "line": cls.lineno, "table": table or cls.name.lower(), "fields": fields,
                "relationships": relationships}

    def _database(self, ctx: ScanContext, model: ArchitectureModel) -> Optional[str]:
        existing = model.of_kind(Kind.DATABASE)
        urls = detect_database_urls(ctx)
        if urls:
            name, ev = urls[0]
            evs = [e for n, e in urls if n == name][:3]
            model.add_technology(name, "database", evs)
            comp = model.add_component(
                Component(id=f"db:{name.lower()}", name=name, kind=Kind.DATABASE, layer=Layer.DATA, evidence=evs,
                          keywords=["database", "db", name.lower(), "sql"])
            )
            return comp.id
        if existing:
            return existing[0].id
        for tech in model.techs("database"):
            comp = model.add_component(
                Component(id=f"db:{tech.name.lower()}", name=tech.name, kind=Kind.DATABASE, layer=Layer.DATA,
                          verification=Verification.INFERRED, evidence=tech.evidence[:2],
                          attrs={"note": "inferred from database driver dependency"},
                          keywords=["database", "db", tech.name.lower()])
            )
            return comp.id
        model.add_unknown("database", "SQLAlchemy models found but the database engine/URL could not be determined")
        return None
