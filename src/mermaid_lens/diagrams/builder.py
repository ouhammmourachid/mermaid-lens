"""Safe, deterministic diagram construction on top of mermaid-py.

The builders never emit raw Mermaid text themselves: nodes, subgraphs, links,
entities and sequence messages are created with mermaid-py classes. The
builders add what generated architecture diagrams need on top:

* stable, unique, syntax-safe node ids (no reserved words, no duplicates)
* label escaping (quotes, angle brackets, ``#``/``;``)
* nested subgraphs with style propagation
* dotted links + a dashed class for INFERRED facts
* node/edge budgets with explicit truncation notes
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple, Union

from .._compat import (
    Alt,
    ArrowTypes,
    Entity,
    ERDiagram,
    ERLink,
    Link,
    Loop,
    Node,
    Note,
    NotePosition,
    Participant,
    SeqLink,
    SeqOptional,
    SequenceDiagram,
    StableFlowChart,
    Style,
)
from ..model import Verification

RESERVED_IDS = {"end", "graph", "subgraph", "flowchart", "style", "class", "classdef", "click", "default",
                "direction", "linkstyle", "call", "href", "o", "x"}
MAX_LABEL = 64

STYLES: Dict[str, Style] = {
    "app": Style("app", fill="#e8f1ff", stroke="#3b6fd8", color="#0b1f44"),
    "frontend": Style("frontend", fill="#eafaf1", stroke="#2e9e5b", color="#0d2e1a"),
    "data": Style("data", fill="#fff4e0", stroke="#c98a1a", color="#3d2800"),
    "external": Style("external", fill="#f4f4f5", stroke="#71717a", color="#27272a"),
    "infra": Style("infra", fill="#f3ecff", stroke="#7c4dce", color="#26124d"),
    "async": Style("async", fill="#fdecef", stroke="#c2415d", color="#4a0d1b"),
    "inferred": Style("inferred", stroke_width="1px", other="stroke-dasharray:4 3"),
    "actor": Style("actor", fill="#ffffff", stroke="#3f3f46", color="#18181b"),
}


def esc(text: str, limit: int = MAX_LABEL) -> str:
    """Escape text for a quoted Mermaid label."""
    text = " ".join(str(text).split())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return (
        text.replace("&", "&amp;")
        .replace('"', "#quot;")
        .replace("<", "#lt;")
        .replace(">", "#gt;")
    )


def esc_multiline(*lines: str) -> str:
    return "<br/>".join(esc(line) for line in lines if line)


def seq_text(text: str, limit: int = 80) -> str:
    """Text safe for sequence-diagram messages, notes and participant aliases."""
    text = " ".join(str(text).split())
    text = text.replace(";", ",").replace("#", "no.").replace(":", " -").replace("%", " pct")
    text = text.replace("<", "(").replace(">", ")").replace("{", "(").replace("}", ")")
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def safe_title(text: str) -> str:
    return re.sub(r"[:#\"'{}\[\]|>&*!%@`]", " ", text).strip() or "diagram"


class IdAllocator:
    def __init__(self) -> None:
        self._by_key: Dict[str, str] = {}
        self._used: Set[str] = set()

    def get(self, key: str, hint: Optional[str] = None) -> str:
        if key in self._by_key:
            return self._by_key[key]
        base = re.sub(r"[^a-z0-9_]+", "_", (hint or key).lower()).strip("_") or "n"
        if base[0].isdigit():
            base = "n_" + base
        if base in RESERVED_IDS:
            base = base + "_node"
        base = base[:40].rstrip("_")
        candidate, i = base, 2
        while candidate in self._used:
            candidate = f"{base}_{i}"
            i += 1
        self._used.add(candidate)
        self._by_key[key] = candidate
        return candidate


@dataclass
class _NodeSpec:
    key: str
    id: str
    label: str
    shape: str
    group: Optional[str]
    style: Optional[str]
    inferred: bool


@dataclass
class _GroupSpec:
    key: str
    id: str
    label: str
    parent: Optional[str]
    direction: str


@dataclass
class FlowBuilder:
    title: str
    direction: str = "LR"
    max_nodes: int = 40
    max_edges: int = 80
    ids: IdAllocator = field(default_factory=IdAllocator)
    nodes: Dict[str, _NodeSpec] = field(default_factory=dict)
    groups: Dict[str, _GroupSpec] = field(default_factory=dict)
    edges: Dict[Tuple[str, str], Tuple[List[str], bool]] = field(default_factory=dict)
    dropped_nodes: List[str] = field(default_factory=list)
    dropped_edges: int = 0

    def group(self, key: str, label: str, parent: Optional[str] = None, direction: str = "TB") -> str:
        """Declare a subgraph. ``label`` is raw text (escaped here)."""
        if key not in self.groups:
            gid = self.ids.get("group:" + key, "sg_" + key)
            self.groups[key] = _GroupSpec(key, gid, esc(label), parent, direction)
        return self.groups[key].id

    def node(self, key: str, label: Union[str, Sequence[str]], shape: str = "normal", group: Optional[str] = None,
             style: Optional[str] = None, inferred: bool = False) -> Optional[str]:
        """Declare a node. ``label`` is raw text or a list of lines (escaped here)."""
        label = esc(label) if isinstance(label, str) else esc_multiline(*label)
        if key in self.nodes:
            spec = self.nodes[key]
            spec.inferred = spec.inferred and inferred
            return spec.id
        if len(self.nodes) >= self.max_nodes:
            self.dropped_nodes.append(key)
            return None
        nid = self.ids.get(key, key.split(":", 1)[-1])
        self.nodes[key] = _NodeSpec(key, nid, label, shape, group, style, inferred)
        return nid

    def has(self, key: str) -> bool:
        return key in self.nodes

    def edge(self, src: str, dst: str, label: str = "", inferred: bool = False) -> bool:
        if src not in self.nodes or dst not in self.nodes or src == dst:
            return False
        k = (src, dst)
        if k in self.edges:
            labels, was_inferred = self.edges[k]
            if label and label not in labels:
                labels.append(label)
            self.edges[k] = (labels, was_inferred and inferred)
            return True
        if len(self.edges) >= self.max_edges:
            self.dropped_edges += 1
            return False
        self.edges[k] = ([label] if label else [], inferred)
        return True

    @property
    def truncated(self) -> bool:
        return bool(self.dropped_nodes or self.dropped_edges)

    def is_empty(self) -> bool:
        return not self.nodes

    def build(self) -> StableFlowChart:
        mm_nodes: Dict[str, Node] = {}
        for spec in self.nodes.values():
            styles = []
            if spec.style and spec.style in STYLES:
                styles.append(STYLES[spec.style])
            if spec.inferred:
                styles.append(STYLES["inferred"])
            mm_nodes[spec.key] = Node(spec.id, spec.label, shape=spec.shape, styles=styles)

        children: Dict[Optional[str], List[Node]] = {}
        for spec in self.nodes.values():
            parent = spec.group if spec.group in self.groups else None
            children.setdefault(parent, []).append(mm_nodes[spec.key])

        built: Dict[str, Node] = {}

        def build_group(key: str) -> Optional[Node]:
            if key in built:
                return built[key]
            g = self.groups[key]
            subs = list(children.get(key, []))
            for other in sorted(self.groups.values(), key=lambda x: x.key):
                if other.parent == key:
                    child = build_group(other.key)
                    if child is not None:
                        subs.append(child)
            if not subs:
                return None
            node = Node(g.id, g.label, sub_nodes=subs, direction=g.direction)
            built[key] = node
            return node

        top: List[Node] = list(children.get(None, []))
        for g in sorted(self.groups.values(), key=lambda x: x.key):
            if g.parent is None or g.parent not in self.groups:
                node = build_group(g.key)
                if node is not None:
                    top.append(node)

        links = []
        for (src, dst), (labels, inferred) in self.edges.items():
            links.append(
                Link(mm_nodes[src], mm_nodes[dst], shape="dotted" if inferred else "normal",
                     message=esc(", ".join(labels[:3]), 40) if labels else "")
            )
        return StableFlowChart(safe_title(self.title), nodes=top, links=links, orientation=self.direction)


@dataclass
class ErBuilder:
    title: str
    max_entities: int = 30
    entities: Dict[str, Entity] = field(default_factory=dict)
    links: List[ERLink] = field(default_factory=list)
    dropped: List[str] = field(default_factory=list)
    _names: Set[str] = field(default_factory=set)

    def entity(self, key: str, name: str, fields: Sequence[dict]) -> Optional[Entity]:
        if key in self.entities:
            return self.entities[key]
        if len(self.entities) >= self.max_entities:
            self.dropped.append(key)
            return None
        ident = re.sub(r"[^A-Za-z0-9_]", "_", name) or "Entity"
        if ident[0].isdigit():
            ident = "E_" + ident
        base, i = ident, 2
        while ident in self._names:
            ident = f"{base}_{i}"
            i += 1
        self._names.add(ident)
        ent = Entity(ident)
        shown = 0
        for f in fields:
            fname = re.sub(r"[^A-Za-z0-9_]", "_", str(f.get("name", "")))
            ftype = re.sub(r"[^A-Za-z0-9_]", "_", str(f.get("type") or "field")) or "field"
            if not fname:
                continue
            constraint = "PK" if f.get("pk") else "FK" if f.get("fk") or f.get("target") else "UK" if f.get("unique") else None
            if f.get("type") in ("ManyToManyField",):
                continue
            ent.add_attribute(fname, ftype, constraint)
            shown += 1
            if shown >= 12:
                break
        if not ent.attributes:
            ent.add_attribute("id", "id", "PK")
        self.entities[key] = ent
        return ent

    def link(self, src: str, dst: str, cardinality: str, label: str) -> bool:
        a, b = self.entities.get(src), self.entities.get(dst)
        if a is None or b is None:
            return False
        label = re.sub(r"[\"]", "", label) or "references"
        if cardinality == "one-to-one":
            self.links.append(ERLink(b, a, "exactly-one", "zero-or-one", label))
        elif cardinality == "many-to-many":
            self.links.append(ERLink(a, b, "zero-or-more", "zero-or-more", label))
        elif cardinality == "one-to-many":
            self.links.append(ERLink(a, b, "exactly-one", "zero-or-more", label))
        else:  # many-to-one (FK on src)
            self.links.append(ERLink(b, a, "exactly-one", "zero-or-more", label))
        return True

    def build(self) -> ERDiagram:
        return ERDiagram(safe_title(self.title), entities=list(self.entities.values()), links=self.links)


@dataclass
class SeqBuilder:
    """Sequence diagram; ``inferred`` steps use dotted arrows and are footnoted."""

    title: str
    participants: Dict[str, Participant] = field(default_factory=dict)
    elements: List[object] = field(default_factory=list)
    inferred_steps: int = 0

    def participant(self, key: str, label: str) -> Participant:
        if key not in self.participants:
            clean = re.sub(r"[^A-Za-z0-9 _().,/\-]", "", seq_text(label, 48)) or key
            part = Participant(clean)
            part.id_ = re.sub(r"[^a-z0-9_]", "_", part.id_.lower()).strip("_") or f"p{len(self.participants)}"
            if part.id_ in RESERVED_IDS or part.id_[0].isdigit():
                part.id_ = "p_" + part.id_
            used = {p.id_ for p in self.participants.values()}
            base, i = part.id_, 2
            while part.id_ in used:
                part.id_ = f"{base}_{i}"
                i += 1
            self.participants[key] = part
            self.elements.append(part)
        return self.participants[key]

    def msg(self, src: str, dst: str, text: str, verification: Verification = Verification.VERIFIED,
            reply: bool = False) -> SeqLink:
        inferred = verification != Verification.VERIFIED
        if inferred:
            self.inferred_steps += 1
        arrow = ArrowTypes.DOTTED_ARROW if (reply or inferred) else ArrowTypes.SOLID_ARROW
        label = seq_text(text) + (" (inferred)" if inferred and not reply else "")
        return SeqLink(self.participants[src], self.participants[dst], arrow, label)

    def add(self, *items: object) -> None:
        self.elements.extend(items)

    def note(self, key: str, text: str) -> None:
        self.elements.append(Note(seq_text(text, 120), self.participants[key], NotePosition.RIGHT_OF))

    def loop(self, condition: str, links: List[SeqLink]) -> None:
        self.elements.append(Loop(seq_text(condition), links))

    def alt(self, branches: Dict[str, List[SeqLink]]) -> None:
        self.elements.append(Alt({seq_text(k): v for k, v in branches.items()}))

    def opt(self, condition: str, links: List[SeqLink]) -> None:
        self.elements.append(SeqOptional(seq_text(condition), links))

    def build(self) -> SequenceDiagram:
        return SequenceDiagram(safe_title(self.title), self.elements)


def shape_for(kind: str) -> str:
    return {
        "database": "cylindrical",
        "cache": "cylindrical",
        "queue": "subroutine-shape",
        "external": "round-edge",
        "route": "stadium-shape",
        "task": "parallelogram",
        "worker": "subroutine-shape",
        "scheduler": "subroutine-shape",
        "auth": "hexagon",
        "page": "normal",
        "container": "normal",
        "ci": "normal",
    }.get(kind, "normal")


def style_for(kind: str, layer: str) -> Optional[str]:
    if kind in ("database", "cache", "model"):
        return "data"
    if kind in ("queue", "worker", "task", "scheduler"):
        return "async"
    if kind == "external":
        return "external"
    if kind in ("infra", "container", "ci"):
        return "infra"
    if layer == "frontend":
        return "frontend"
    return "app"
