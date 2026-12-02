"""Python sources (via ``ast``, never imported): Django models, SQLAlchemy models, status enums / choices."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, List, Optional

from . import Entity, Findings, Lifecycle, Relation, read

STATE_WORDS = ("Status", "State", "Stage", "Phase")
DJANGO_REL = {"ForeignKey": "||--o{", "OneToOneField": "||--||", "ManyToManyField": "}o--o{"}
ENUM_BASES = {"Enum", "StrEnum", "IntEnum", "TextChoices", "IntegerChoices", "Choices"}


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _name(node.value)
    if isinstance(node, ast.Call):
        return _name(node.func)
    return ""


def _const(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int)):
        return str(node.value)
    return None


def _target_model(call: ast.Call) -> Optional[str]:
    if not call.args:
        for kw in call.keywords:
            if kw.arg in ("to", "model"):
                return _model_ref(kw.value)
        return None
    return _model_ref(call.args[0])


def _model_ref(node: ast.AST) -> Optional[str]:
    s = _const(node)
    if s:
        return s.split(".")[-1] if s != "self" else "self"
    return _name(node) or None


def _choices(value: ast.AST) -> List[str]:
    if isinstance(value, (ast.List, ast.Tuple)):
        out = []
        for elt in value.elts:
            if isinstance(elt, (ast.Tuple, ast.List)) and elt.elts:
                v = _const(elt.elts[0])
                if v:
                    out.append(v)
        return out
    return []


def _enum_states(cls: ast.ClassDef) -> List[str]:
    states = []
    for stmt in cls.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            name = stmt.targets[0].id
            if name.startswith("_") or not name.isupper():
                continue
            states.append(name)
    return states


def extract(root: Path, files: List[str], out: Findings) -> None:
    model_files, enum_files = [], []
    tables: Dict[str, str] = {}
    pending_fk: List[tuple] = []
    for rel in files:
        if not rel.endswith(".py"):
            continue
        text = read(root, rel)
        if not text or ("class " not in text):
            continue
        if not any(w in text for w in ("models.Model", "Column(", "mapped_column(", "Enum", "Choices", "STATUS",
                                       "Model)")):
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        group = rel.split("/")[-2] if "/" in rel else ""
        parents: Dict[str, str] = {}
        for outer in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
            for inner in outer.body:
                if isinstance(inner, ast.ClassDef):
                    parents[inner.name + "@" + str(inner.lineno)] = outer.name
        for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
            bases = {_name(b) for b in cls.bases}
            if bases & ENUM_BASES and any(w in cls.name for w in STATE_WORDS):
                states = _enum_states(cls)
                if states:
                    parent = parents.get(f"{cls.name}@{cls.lineno}", "")
                    out.lifecycles.append(Lifecycle(f"{parent}{cls.name}" if parent else cls.name, states, rel,
                                                    parent))
                    enum_files.append(rel)
                continue
            is_django = any(b in ("Model",) or b.endswith("Model") for b in bases) and "models" in text
            is_sqla = any(isinstance(s, ast.Assign) and any(_name(t) == "__tablename__" for t in s.targets)
                          for s in cls.body)
            if not (is_django or is_sqla):
                continue
            if _is_abstract(cls):
                continue
            ent = Entity(cls.name, [("id", "id", "PK")], rel, group)
            for stmt in cls.body:
                target, value = _assignment(stmt)
                if not target or not isinstance(value, ast.Call):
                    if is_sqla and target == "__tablename__":
                        t = _const(value)
                        if t:
                            tables[t] = cls.name
                    continue
                kind = _name(value)
                if is_django and kind in DJANGO_REL:
                    other = _target_model(value)
                    if other:
                        other = cls.name if other == "self" else other
                        ent.fields.append(("fk", target, "FK"))
                        out.relations.append(Relation(other, cls.name, DJANGO_REL[kind], target))
                    continue
                if is_django and kind.endswith("Field"):
                    ftype = kind[:-5].lower() or "field"
                    for kw in value.keywords:
                        if kw.arg == "choices" and any(w.lower() in target.lower() for w in STATE_WORDS):
                            states = _choices(kw.value)
                            if states:
                                out.lifecycles.append(Lifecycle(f"{cls.name}Status", states, rel, cls.name))
                    ent.fields.append((ftype, target, ""))
                    continue
                if is_sqla and kind in ("Column", "mapped_column"):
                    ftype = next((_name(a) for a in value.args if _name(a) and _name(a) != "ForeignKey"), "")
                    key = "PK" if any(kw.arg == "primary_key" for kw in value.keywords) else ""
                    for a in value.args:
                        if isinstance(a, ast.Call) and _name(a) == "ForeignKey" and a.args:
                            ref = _const(a.args[0]) or ""
                            pending_fk.append((ref.split(".")[0], cls.name, target))
                            key = "FK"
                    if target == "id":
                        continue
                    ent.fields.append(((ftype or _annotation(stmt) or "column").lower(), target, key))
            out.entities.append(ent)
            model_files.append(rel)
    for table, many, label in pending_fk:
        one = tables.get(table)
        if one:
            out.relations.append(Relation(one, many, "||--o{", label))
    if model_files:
        out.sources.setdefault("models", []).extend(sorted(set(model_files)))
    if enum_files:
        out.sources.setdefault("enums", []).extend(sorted(set(enum_files)))


def _assignment(stmt: ast.stmt):
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
        return stmt.targets[0].id, stmt.value
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        return stmt.target.id, stmt.value
    return None, None


def _annotation(stmt: ast.stmt) -> str:
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.annotation, ast.Subscript):
        inner = stmt.annotation.slice
        return _name(inner) if not isinstance(inner, ast.Tuple) else ""
    return ""


def _is_abstract(cls: ast.ClassDef) -> bool:
    for stmt in cls.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == "Meta":
            for s in stmt.body:
                if isinstance(s, ast.Assign) and any(_name(t) == "abstract" for t in s.targets):
                    return isinstance(s.value, ast.Constant) and bool(s.value.value)
        if isinstance(stmt, ast.Assign) and any(_name(t) == "__abstract__" for t in stmt.targets):
            return True
    return False
