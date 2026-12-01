"""Prisma schema: datasource, models, relations, and client usage in JS/TS."""

from __future__ import annotations

import re
from typing import Dict, List

from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification
from ..scanner import ScanContext, line_at
from .base import Extractor, register
from .javascript import get_js_index

MODEL_RE = re.compile(r"^\s*model\s+(\w+)\s*\{(.*?)^\s*\}", re.M | re.S)
DATASOURCE_RE = re.compile(r"datasource\s+\w+\s*\{[^}]*provider\s*=\s*\"(\w+)\"", re.S)
FIELD_RE = re.compile(r"^\s*(\w+)\s+(\w+)(\[\])?(\?)?(.*)$")
RELATION_RE = re.compile(r"@relation\(([^)]*)\)")
PROVIDERS = {"postgresql": "PostgreSQL", "postgres": "PostgreSQL", "mysql": "MySQL", "sqlite": "SQLite",
             "mongodb": "MongoDB", "sqlserver": "SQL Server", "cockroachdb": "CockroachDB"}
SCALARS = {"String", "Int", "BigInt", "Float", "Decimal", "Boolean", "DateTime", "Json", "Bytes"}


@register
class PrismaExtractor(Extractor):
    name = "prisma"
    priority = 36
    description = "Prisma schema models, relations and datasource"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return bool(ctx.glob("*.prisma"))

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        for rel in ctx.glob("*.prisma"):
            text = ctx.read(rel) or ""
            db_id = None
            m = DATASOURCE_RE.search(text)
            if m:
                name = PROVIDERS.get(m.group(1), m.group(1))
                ev = Evidence(rel, line_at(text, m.start()), "datasource", f"provider = {m.group(1)!r}")
                model.add_technology(name, "database", [ev])
                db_id = model.add_component(
                    Component(id=f"db:{name.lower()}", name=name, kind=Kind.DATABASE, layer=Layer.DATA, evidence=[ev],
                              keywords=["database", "db", name.lower()])
                ).id
            model.add_technology("Prisma", "orm", [Evidence(rel)])
            names = {mm.group(1) for mm in MODEL_RE.finditer(text)}
            for mm in MODEL_RE.finditer(text):
                mname, body = mm.group(1), mm.group(2)
                base_line = line_at(text, mm.start())
                fields: List[Dict[str, object]] = []
                rels = []
                for offset, raw in enumerate(body.splitlines()):
                    fm = FIELD_RE.match(raw)
                    if not fm or raw.strip().startswith(("@@", "//")):
                        continue
                    fname, ftype, is_list, optional, rest = fm.groups()
                    line = base_line + offset
                    if ftype in names:
                        rm = RELATION_RE.search(rest)
                        if rm and "fields:" in rm.group(1):
                            fk_fields = re.findall(r"fields:\s*\[([^\]]*)\]", rm.group(1))
                            rels.append((fname, ftype, "many-to-one" if not is_list else "many-to-many",
                                         line, fk_fields[0].strip() if fk_fields else fname))
                        continue
                    entry: Dict[str, object] = {"name": fname, "type": ftype, "line": line}
                    if "@id" in rest:
                        entry["pk"] = True
                    if "@unique" in rest:
                        entry["unique"] = True
                    fields.append(entry)
                comp = model.add_component(
                    Component(
                        id=f"model:prisma.{mname}",
                        name=mname,
                        kind=Kind.MODEL,
                        layer=Layer.DATA,
                        evidence=[Evidence(rel, base_line, mname, "Prisma model")],
                        attrs={"orm": "Prisma", "class": mname, "fields": fields, "table": mname},
                        keywords=[mname.lower(), "model", "table"] + [str(f["name"]) for f in fields][:20],
                    )
                )
                if db_id:
                    model.add_relation(Relation(comp.id, db_id, "stored_in", "table", Verification.VERIFIED,
                                                evidence=comp.evidence[:1]))
                for fname, target, card, line, fk in rels:
                    for f in fields:
                        if f["name"] == fk:
                            f["fk"] = f"{target}.id"
                    model.add_relation(Relation(comp.id, f"model:prisma.{target}", "foreign_key", fname,
                                                Verification.VERIFIED, evidence=[Evidence(rel, line, f"{mname}.{fname}")],
                                                attrs={"cardinality": card, "field": fk}))
            self._usage(ctx, model, names)

    def _usage(self, ctx: ScanContext, model: ArchitectureModel, names: set) -> None:
        idx = get_js_index(ctx)
        lowered = {n[0].lower() + n[1:]: n for n in names}
        pattern = re.compile(r"\b(?:prisma|db|client)\.(\w+)\.(\w+)\(")
        for jf in idx.files.values():
            if jf.group is None or jf.is_test:
                continue
            for m in pattern.finditer(jf.code):
                target = lowered.get(m.group(1))
                if target:
                    model.add_relation(Relation(jf.group, f"model:prisma.{target}", "uses", m.group(2),
                                                Verification.VERIFIED,
                                                evidence=[Evidence(jf.rel, line_at(jf.code, m.start()),
                                                                   f"{m.group(1)}.{m.group(2)}")]))
