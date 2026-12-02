"""Schema files: Prisma models/enums and TypeScript status unions/enums."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

from . import Entity, Findings, Lifecycle, Relation, read

PRISMA_BLOCK_RE = re.compile(r"^(model|enum)\s+(\w+)\s*\{(.*?)^\}", re.M | re.S)
PRISMA_FIELD_RE = re.compile(r"^\s*(\w+)\s+(\w+)(\[\])?(\?)?(.*)$")
PRISMA_SCALARS = {"String", "Int", "BigInt", "Float", "Decimal", "Boolean", "DateTime", "Json", "Bytes"}
TS_UNION_RE = re.compile(r"(?:export\s+)?type\s+(\w*(?:Status|State|Stage|Phase))\s*=\s*((?:\s*\|?\s*['\"][^'\"]+['\"])+)")
TS_ENUM_RE = re.compile(r"(?:export\s+)?(?:const\s+)?enum\s+(\w*(?:Status|State|Stage|Phase))\s*\{([^}]*)\}")
TS_EXT = (".ts", ".tsx", ".mts", ".cts")


def extract(root: Path, files: List[str], out: Findings) -> None:
    prisma_src, ts_src = [], []
    for rel in files:
        if rel.endswith(".prisma"):
            text = read(root, rel)
            if text and _prisma(text, rel, out):
                prisma_src.append(rel)
        elif rel.endswith(TS_EXT) and not rel.endswith(".d.ts"):
            text = read(root, rel)
            if not text or not any(w in text for w in ("Status", "State", "Stage", "Phase")):
                continue
            found = False
            for m in TS_UNION_RE.finditer(text):
                states = re.findall(r"['\"]([^'\"]+)['\"]", m.group(2))
                if len(states) >= 2:
                    out.lifecycles.append(Lifecycle(m.group(1), states, rel))
                    found = True
            for m in TS_ENUM_RE.finditer(text):
                states = [s.split("=")[0].strip() for s in m.group(2).split(",") if s.strip()]
                states = [s for s in states if re.fullmatch(r"\w+", s)]
                if len(states) >= 2:
                    out.lifecycles.append(Lifecycle(m.group(1), states, rel))
                    found = True
            if found:
                ts_src.append(rel)
    if prisma_src:
        out.sources.setdefault("models", []).extend(prisma_src)
    if ts_src:
        out.sources.setdefault("enums", []).extend(ts_src)


def _prisma(text: str, rel: str, out: Findings) -> bool:
    blocks = PRISMA_BLOCK_RE.findall(text)
    models = {name for kind, name, _ in blocks if kind == "model"}
    found = False
    for kind, name, body in blocks:
        if kind == "enum":
            states = [l.strip().split()[0] for l in body.splitlines()
                      if l.strip() and not l.strip().startswith(("//", "@@"))]
            if any(w in name for w in ("Status", "State", "Stage", "Phase")) and len(states) >= 2:
                out.lifecycles.append(Lifecycle(name, states, rel))
                found = True
            continue
        ent = Entity(name, [], rel, rel.rsplit("/", 1)[0] if "/" in rel else "")
        for line in body.splitlines():
            m = PRISMA_FIELD_RE.match(line)
            if not m or line.strip().startswith(("//", "@@")):
                continue
            fname, ftype, many, _opt, rest = m.groups()
            if ftype in models:
                if not many and "@relation" in rest:
                    out.relations.append(Relation(ftype, name, "||--o{", fname))
                continue
            key = "PK" if "@id" in rest else ("FK" if fname.endswith(("Id", "_id")) else "")
            ent.fields.append((ftype.lower() if ftype in PRISMA_SCALARS else ftype, fname, key))
        out.entities.append(ent)
        found = True
    return found
