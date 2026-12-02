"""Deterministic draft diagrams from code: the mechanical part of ``init``, so the agent only reviews and refines.

``mermaid-py draft`` writes, when the sources exist and the target diagram does not:

- ``data/erd.mmd`` (or ``data/erd-<group>.mmd`` when large) from Django / SQLAlchemy models and Prisma schemas
- ``states/<entity>.mmd`` from status enums (Python Enum / Django choices, Prisma enum, TypeScript unions/enums)
- ``c4/containers.mmd`` and ``c4/context.mmd`` from docker-compose and dependency manifests

Each draft carries ``%% @draft:`` (cleared by ``mermaid-py refresh <path>`` once reviewed), ``@code`` pointing
at the sources, and only facts read from the code. Unknowns (state transitions, relation meaning) are left
for the agent; drafts never overwrite authored diagrams.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from ..catalog import today
from ..gitutils import list_files

SKIP_PARTS = {"node_modules", ".git", ".venv", "venv", "env", "dist", "build", ".next", "__pycache__", "migrations",
              "site-packages", ".mermaid", "graphify-out", "coverage", ".tox", "vendor", "tests", "test", "e2e"}
MAX_FILES = 20000
MAX_BYTES = 400_000
MAX_ENTITIES = 25


@dataclass
class Entity:
    name: str
    fields: List[Tuple[str, str, str]]  # (type, name, key PK/FK/"")
    source: str
    group: str = ""


@dataclass
class Relation:
    a: str  # "one" side
    b: str  # "many" side
    card: str  # mermaid cardinality, e.g. ||--o{
    label: str


@dataclass
class Lifecycle:
    name: str
    states: List[str]
    source: str
    entity: str = ""


@dataclass
class Box:
    id: str
    label: str
    tech: str
    kind: str  # web | api | worker | db | queue | proxy | service
    source: str


@dataclass
class Findings:
    entities: List[Entity] = field(default_factory=list)
    relations: List[Relation] = field(default_factory=list)
    lifecycles: List[Lifecycle] = field(default_factory=list)
    containers: List[Box] = field(default_factory=list)
    links: List[Tuple[str, str, str]] = field(default_factory=list)  # container rels (a, b, label)
    externals: Dict[str, str] = field(default_factory=dict)  # name -> what for
    sources: Dict[str, List[str]] = field(default_factory=dict)  # kind -> files


def project_files(root: Path) -> List[str]:
    files = list_files(root)
    if files is None:
        files = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_PARTS and not d.startswith(".")]
            for f in filenames:
                files.append((Path(dirpath) / f).relative_to(root).as_posix())
                if len(files) > MAX_FILES:
                    break
    return [f for f in files[:MAX_FILES] if not SKIP_PARTS & set(f.split("/")[:-1])]


def read(root: Path, rel: str) -> Optional[str]:
    p = root / rel
    try:
        if p.stat().st_size > MAX_BYTES:
            return None
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def collect(root: Union[str, Path]) -> Findings:
    from . import infra, python_ast, schema

    root = Path(root).resolve()
    files = project_files(root)
    out = Findings()
    python_ast.extract(root, files, out)
    schema.extract(root, files, out)
    infra.extract(root, files, out)
    _link_lifecycles(out)
    return out


def _link_lifecycles(f: Findings) -> None:
    names = {e.name.lower(): e.name for e in f.entities}
    seen = set()
    unique = []
    for lc in f.lifecycles:
        base = re.sub(r"(Status|State|Stage|Phase|Choices|Type)+$", "", lc.name) or lc.name
        lc.entity = lc.entity or names.get(base.lower(), base)
        key = (lc.entity.lower(), tuple(lc.states))
        if key not in seen and len(lc.states) >= 2:
            seen.add(key)
            unique.append(lc)
    f.lifecycles = unique


# --------------------------------------------------------------------------- rendering
def _slug(text: str) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", text)
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "entity"


def _ident(text: str) -> str:
    out = re.sub(r"[^A-Za-z0-9_]", "_", text).strip("_") or "x"
    return out if not out[0].isdigit() else "_" + out


def _header(title: str, dtype: str, summary: str, tags: str, code: List[str], note: str) -> str:
    title = re.sub(r"[:#\"'{}\[\]|>]", " ", title).strip()
    code_s = ", ".join(sorted(dict.fromkeys(code))[:8])
    return (f"---\ntitle: {title}\n---\n%% @type: {dtype}\n%% @summary: {summary}\n%% @tags: {tags}\n"
            f"%% @code: {code_s}\n%% @updated: {today()}\n%% @draft: {note}\n")


def render_erd(entities: List[Entity], relations: List[Relation], title: str) -> str:
    names = {e.name for e in entities}
    lines = ["erDiagram"]
    for r in relations:
        if r.a in names and r.b in names:
            label = r.label if re.fullmatch(r"[\w-]+", r.label) else f'"{r.label}"'
            lines.append(f"  {_ident(r.a)} {r.card} {_ident(r.b)} : {label}")
    for e in entities:
        lines.append(f"  {_ident(e.name)} {{")
        for typ, name, key in e.fields[:14]:
            lines.append(f"    {_ident(typ)} {_ident(name)}{' ' + key if key else ''}")
        if not e.fields:
            lines.append("    string id PK")
        lines.append("  }")
    src = sorted({e.source for e in entities})
    return _header(title, "erd", f"Persistent entities and relations ({len(entities)} entities, read from the "
                   "models)", "data, model, " + ", ".join(e.name.lower() for e in entities[:8]), src,
                   "generated from model code; check names, add meaning to relation labels, drop noise") + \
        "\n".join(lines) + "\n"


def render_state(lc: Lifecycle) -> str:
    ids = [_ident(s) for s in lc.states]
    lines = ["stateDiagram-v2", f"  [*] --> {ids[0]}"]
    for raw, sid in zip(lc.states, ids):
        lines.append(f'  state "{raw}" as {sid}' if raw != sid else f"  {sid}")
    lines.append("  %% TODO transitions: `A --> B: event (who triggers it)`; final states `X --> [*]`")
    return _header(f"{lc.entity} lifecycle", "state",
                   f"Statuses of {lc.entity} ({len(ids)} states, from {lc.name}); transitions still to draw",
                   f"{lc.entity.lower()}, status, lifecycle", [lc.source],
                   "states read from the enum; the transitions and who triggers them are NOT known yet") + \
        "\n".join(lines) + "\n"


C4_KIND = {"db": "ContainerDb", "queue": "ContainerQueue"}


def render_containers(f: Findings, system: str) -> str:
    lines = ["C4Container", f"  title {system} containers", '  Person(user, "User")',
             f'  System_Boundary(sys, "{system}") {{']
    for b in f.containers:
        lines.append(f'    {C4_KIND.get(b.kind, "Container")}({_ident(b.id)}, "{b.label}", "{b.tech}", "{b.kind}")')
    lines.append("  }")
    for name in list(f.externals)[:10]:
        lines.append(f'  System_Ext({_ident(name.lower())}, "{name}", "{f.externals[name]}")')
    fronts = [b for b in f.containers if b.kind in ("web", "proxy")] or f.containers[:1]
    for b in fronts[:1]:
        lines.append(f'  Rel(user, {_ident(b.id)}, "Uses", "HTTPS")')
    for a, b, label in f.links:
        lines.append(f'  Rel({_ident(a)}, {_ident(b)}, "{label}")')
    src = sorted({b.source for b in f.containers})
    return _header(f"{system} containers", "c4-container",
                   f"Runnable units of {system} and what they depend on (from compose/manifests)",
                   "architecture, containers, deployment, " + ", ".join(b.id for b in f.containers[:6]), src,
                   "from docker-compose/manifests; check labels, add Rel() for real calls, set technologies") + \
        "\n".join(lines) + "\n"


def render_context(f: Findings, system: str) -> str:
    lines = ["C4Context", f"  title {system} system context", '  Person(user, "User", "TODO who and why")',
             f'  System(sys, "{system}", "TODO what the system does")', '  Rel(user, sys, "Uses", "HTTPS")']
    for name, why in list(f.externals.items())[:12]:
        lines.append(f'  System_Ext({_ident(name.lower())}, "{name}", "{why}")')
        lines.append(f'  Rel(sys, {_ident(name.lower())}, "{why}")')
    return _header(f"{system} system context", "c4-context",
                   f"{system}, its users and the external services it depends on (from dependencies)",
                   "architecture, context, integrations, " + ", ".join(n.lower() for n in list(f.externals)[:6]),
                   f.sources.get("manifests", []),
                   "externals inferred from SDK dependencies; name the real actors and purposes") + \
        "\n".join(lines) + "\n"


def _groups(entities: List[Entity]) -> Dict[str, List[Entity]]:
    if len(entities) <= MAX_ENTITIES:
        return {"": entities}
    out: Dict[str, List[Entity]] = {}
    for e in entities:
        out.setdefault(e.group or "core", []).append(e)
    return out


def plan_drafts(root: Union[str, Path], system: Optional[str] = None) -> Dict[str, str]:
    """rel path in .mermaid/ -> draft text (nothing written)."""
    root = Path(root).resolve()
    f = collect(root)
    system = system or root.name
    drafts: Dict[str, str] = {}
    for group, ents in _groups(f.entities).items():
        if not ents:
            continue
        rel = "data/erd.mmd" if not group else f"data/erd-{_slug(group)}.mmd"
        drafts[rel] = render_erd(ents[:40], f.relations, "Data model" + (f" ({group})" if group else ""))
    for lc in f.lifecycles[:12]:
        drafts.setdefault(f"states/{_slug(lc.entity)}.mmd", render_state(lc))
    if f.containers:
        drafts["c4/containers.mmd"] = render_containers(f, system)
    if f.externals or f.containers:
        drafts["c4/context.mmd"] = render_context(f, system)
    return drafts


@dataclass
class DraftResult:
    path: str
    status: str  # created | replaced | kept (authored diagram exists) | exists (draft, use --force)


def write_drafts(root: Union[str, Path], system: Optional[str] = None, force: bool = False,
                 dry_run: bool = False) -> List[DraftResult]:
    from ..design import design_dir

    base = design_dir(root)
    results = []
    for rel, text in plan_drafts(root, system).items():
        target = base / rel
        if target.exists():
            current = target.read_text(encoding="utf-8")
            if "@draft:" not in current:
                results.append(DraftResult(rel, "kept"))
                continue
            if not force:
                results.append(DraftResult(rel, "exists"))
                continue
            status = "replaced"
        else:
            status = "created"
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        results.append(DraftResult(rel, status))
    return results
