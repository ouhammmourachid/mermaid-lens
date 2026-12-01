"""Small helpers for working with Python ASTs."""

from __future__ import annotations

import ast
from typing import Any, Dict, Iterator, List, Optional, Tuple


def dotted(node: Optional[ast.AST]) -> Optional[str]:
    """``a.b.c`` for Name/Attribute chains, else ``None``."""
    parts: List[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    if isinstance(node, ast.Call):
        inner = dotted(node.func)
        if inner:
            parts.append(inner + "()")
            return ".".join(reversed(parts))
    return None


def call_name(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Call):
        return dotted(node.func)
    return None


def last_part(name: Optional[str]) -> str:
    return (name or "").rsplit(".", 1)[-1]


def literal(node: Optional[ast.AST]) -> Any:
    if node is None:
        return None
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def str_value(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                out.append(v.value)
            else:
                out.append("{…}")
        return "".join(out)
    return None


def kwarg(call: ast.Call, name: str) -> Optional[ast.AST]:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def arg(call: ast.Call, index: int, name: Optional[str] = None) -> Optional[ast.AST]:
    if len(call.args) > index:
        return call.args[index]
    if name:
        return kwarg(call, name)
    return None


def module_assignments(tree: ast.AST) -> Dict[str, Tuple[ast.AST, int]]:
    """Top-level ``NAME = value`` assignments (last one wins)."""
    out: Dict[str, Tuple[ast.AST, int]] = {}
    for stmt in getattr(tree, "body", []):
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = (stmt.value, stmt.lineno)
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value:
            out[stmt.target.id] = (stmt.value, stmt.lineno)
    return out


def list_values(tree: ast.AST, name: str) -> Tuple[List[Any], Optional[int]]:
    """Collect a list setting including ``+=`` / ``.append``/``.extend`` additions."""
    values: List[Any] = []
    line: Optional[int] = None
    for stmt in getattr(tree, "body", []):
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in stmt.targets
        ):
            val = literal(stmt.value)
            if isinstance(val, (list, tuple)):
                values = list(val)
                line = stmt.lineno
            elif isinstance(stmt.value, (ast.List, ast.Tuple, ast.BinOp)):
                values = _collect_strings(stmt.value)
                line = stmt.lineno
        elif (
            isinstance(stmt, ast.AugAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == name
        ):
            values.extend(_collect_strings(stmt.value))
            line = line or stmt.lineno
    return values, line


def _collect_strings(node: ast.AST) -> List[str]:
    out = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            out.append(sub.value)
    return out


def class_defs(tree: ast.AST) -> Iterator[ast.ClassDef]:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            yield node


def base_names(cls: ast.ClassDef) -> List[str]:
    names = []
    for b in cls.bases:
        if isinstance(b, ast.Subscript):
            b = b.value
        d = dotted(b)
        if d:
            names.append(d)
    return names


def class_keyword(cls: ast.ClassDef, name: str) -> Any:
    for kw in cls.keywords:
        if kw.arg == name:
            return literal(kw.value)
    return None


def decorator_calls(fn: ast.AST) -> Iterator[Tuple[str, Optional[ast.Call]]]:
    for dec in getattr(fn, "decorator_list", []):
        if isinstance(dec, ast.Call):
            name = dotted(dec.func)
            if name:
                yield name, dec
        else:
            name = dotted(dec)
            if name:
                yield name, None


def functions(tree: ast.AST) -> Iterator[ast.AST]:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def names_used(tree: ast.AST) -> Dict[str, int]:
    """Name -> first line where it is referenced (loads only)."""
    out: Dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            out.setdefault(node.id, node.lineno)
        elif isinstance(node, ast.Attribute):
            out.setdefault(node.attr, getattr(node, "lineno", 0))
    return out


def has_main_guard(tree: ast.AST) -> bool:
    for stmt in getattr(tree, "body", []):
        if isinstance(stmt, ast.If):
            test = stmt.test
            if (
                isinstance(test, ast.Compare)
                and isinstance(test.left, ast.Name)
                and test.left.id == "__name__"
            ):
                return True
    return False
