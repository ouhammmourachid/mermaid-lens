"""Architecture model: components, relations and the evidence behind them.

Everything the analyser learns about a project is stored here, together with
*where* it was learnt (``Evidence``) and *how sure* we are (``Verification``).

Verification levels
-------------------
VERIFIED  directly established from source code or configuration
          (an import statement, a ``models.ForeignKey``, a compose ``depends_on``).
INFERRED  derived from code relationships or naming conventions
          (a module named ``tasks.py`` used by a view, a URL in an env var).
UNKNOWN   insufficient evidence; recorded so that gaps are explicit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Iterable, Iterator, List, Optional


class Verification(str, Enum):
    VERIFIED = "VERIFIED"
    INFERRED = "INFERRED"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def weakest(cls, *levels: "Verification") -> "Verification":
        order = [cls.UNKNOWN, cls.INFERRED, cls.VERIFIED]
        return min(levels, key=order.index) if levels else cls.UNKNOWN


DEFAULT_CONFIDENCE = {
    Verification.VERIFIED: 0.95,
    Verification.INFERRED: 0.6,
    Verification.UNKNOWN: 0.2,
}


class Kind:
    """Component kinds (plain strings so extractors can add new ones)."""

    MODULE = "module"  # a package/directory-level grouping of source files
    APP = "app"  # a deployable application (backend/frontend/service)
    ROUTE = "route"  # an HTTP endpoint
    PAGE = "page"  # a frontend page/screen
    UI_COMPONENT = "ui_component"
    MODEL = "model"  # a persisted data model / table
    TASK = "task"  # a background job definition
    WORKER = "worker"  # a process consuming jobs
    SCHEDULER = "scheduler"
    QUEUE = "queue"  # broker / queue
    DATABASE = "database"
    CACHE = "cache"
    EXTERNAL = "external"  # third-party system
    AUTH = "auth"  # authentication mechanism
    INFRA = "infra"  # infrastructure resource (cloud resource, proxy, container)
    CONTAINER = "container"  # docker-compose service
    CI = "ci"  # CI/CD pipeline
    TESTS = "tests"
    ENTRYPOINT = "entrypoint"
    MIDDLEWARE = "middleware"
    DECISION = "decision"  # architecture decision record


class Layer:
    BACKEND = "backend"
    FRONTEND = "frontend"
    DATA = "data"
    INFRA = "infra"
    EXTERNAL = "external"
    QUALITY = "quality"
    DOCS = "docs"


_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    return _SLUG_RE.sub("-", text.lower()).strip("-") or "item"


@dataclass
class Evidence:
    file: str
    line: Optional[int] = None
    symbol: Optional[str] = None
    detail: Optional[str] = None

    def key(self) -> tuple:
        return (self.file, self.line, self.symbol)

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"file": self.file}
        if self.line is not None:
            data["line"] = self.line
        if self.symbol:
            data["symbol"] = self.symbol
        if self.detail:
            data["detail"] = self.detail
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Evidence":
        return cls(data["file"], data.get("line"), data.get("symbol"), data.get("detail"))

    def ref(self) -> str:
        return f"{self.file}:{self.line}" if self.line else self.file


@dataclass
class Component:
    id: str
    name: str
    kind: str
    layer: str = Layer.BACKEND
    group: Optional[str] = None  # domain/module this component belongs to
    verification: Verification = Verification.VERIFIED
    confidence: Optional[float] = None
    evidence: List[Evidence] = field(default_factory=list)
    attrs: Dict[str, Any] = field(default_factory=dict)
    keywords: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.confidence is None:
            self.confidence = DEFAULT_CONFIDENCE[self.verification]

    @property
    def files(self) -> List[str]:
        seen: Dict[str, None] = {}
        for ev in self.evidence:
            seen.setdefault(ev.file, None)
        for f in self.attrs.get("files", []):
            seen.setdefault(f, None)
        return list(seen)

    def add_evidence(self, *items: Evidence) -> None:
        known = {e.key() for e in self.evidence}
        for item in items:
            if item.key() not in known:
                self.evidence.append(item)
                known.add(item.key())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "layer": self.layer,
            "group": self.group,
            "verification": self.verification.value,
            "confidence": round(float(self.confidence or 0), 2),
            "files": sorted(self.files),
            "evidence": [e.to_dict() for e in self.evidence[:12]],
            "attrs": {k: v for k, v in sorted(self.attrs.items()) if k != "files"},
            "keywords": sorted(set(self.keywords)),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Component":
        attrs = dict(data.get("attrs", {}))
        attrs["files"] = list(data.get("files", []))
        return cls(
            id=data["id"],
            name=data["name"],
            kind=data["kind"],
            layer=data.get("layer", Layer.BACKEND),
            group=data.get("group"),
            verification=Verification(data.get("verification", "UNKNOWN")),
            confidence=data.get("confidence"),
            evidence=[Evidence.from_dict(e) for e in data.get("evidence", [])],
            attrs=attrs,
            keywords=list(data.get("keywords", [])),
        )


@dataclass
class Relation:
    source: str
    target: str
    kind: str  # imports, depends_on, foreign_key, enqueues, uses, persists, calls, routes_to, ...
    label: str = ""
    verification: Verification = Verification.VERIFIED
    confidence: Optional[float] = None
    evidence: List[Evidence] = field(default_factory=list)
    attrs: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.confidence is None:
            self.confidence = DEFAULT_CONFIDENCE[self.verification]

    def key(self) -> tuple:
        return (self.source, self.target, self.kind)

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "source": self.source,
            "target": self.target,
            "kind": self.kind,
            "label": self.label,
            "verification": self.verification.value,
            "confidence": round(float(self.confidence or 0), 2),
            "evidence": [e.to_dict() for e in self.evidence[:6]],
        }
        if self.attrs:
            data["attrs"] = dict(sorted(self.attrs.items()))
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Relation":
        return cls(
            source=data["source"],
            target=data["target"],
            kind=data["kind"],
            label=data.get("label", ""),
            verification=Verification(data.get("verification", "UNKNOWN")),
            confidence=data.get("confidence"),
            evidence=[Evidence.from_dict(e) for e in data.get("evidence", [])],
            attrs=dict(data.get("attrs", {})),
        )


@dataclass
class Technology:
    name: str
    category: str  # language, framework, database, queue, cache, infra, cloud, ci, auth, testing, orm, library
    verification: Verification = Verification.VERIFIED
    evidence: List[Evidence] = field(default_factory=list)
    version: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "name": self.name,
            "category": self.category,
            "verification": self.verification.value,
            "evidence": [e.to_dict() for e in self.evidence[:6]],
        }
        if self.version:
            data["version"] = self.version
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Technology":
        return cls(
            name=data["name"],
            category=data["category"],
            verification=Verification(data.get("verification", "UNKNOWN")),
            evidence=[Evidence.from_dict(e) for e in data.get("evidence", [])],
            version=data.get("version"),
        )


@dataclass
class Unknown:
    category: str
    reason: str

    def to_dict(self) -> Dict[str, str]:
        return {"category": self.category, "reason": self.reason}


@dataclass
class ArchitectureModel:
    """Mutable container filled by extractors."""

    name: str
    languages: Dict[str, int] = field(default_factory=dict)
    technologies: Dict[str, Technology] = field(default_factory=dict)
    components: Dict[str, Component] = field(default_factory=dict)
    relations: Dict[tuple, Relation] = field(default_factory=dict)
    unknowns: List[Unknown] = field(default_factory=list)
    # rel path -> module/group id it belongs to
    file_modules: Dict[str, str] = field(default_factory=dict)
    # rel path -> internal files it imports (Python + JS/TS); used for role-level diagrams & context
    file_imports: Dict[str, List[str]] = field(default_factory=dict)
    # rel path -> top-level symbols it defines/exports (functions, classes, components, types)
    file_symbols: Dict[str, List[str]] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)

    # -- technologies -------------------------------------------------
    def add_technology(
        self,
        name: str,
        category: str,
        evidence: Iterable[Evidence] = (),
        verification: Verification = Verification.VERIFIED,
        version: Optional[str] = None,
    ) -> Technology:
        tech = self.technologies.get(name)
        if tech is None:
            tech = Technology(name, category, verification, [], version)
            self.technologies[name] = tech
        else:
            # upgrade verification if stronger evidence appears
            if verification == Verification.VERIFIED:
                tech.verification = Verification.VERIFIED
            tech.version = tech.version or version
        known = {e.key() for e in tech.evidence}
        for ev in evidence:
            if ev.key() not in known:
                tech.evidence.append(ev)
                known.add(ev.key())
        return tech

    def has_tech(self, *names: str) -> bool:
        return any(n in self.technologies for n in names)

    def techs(self, category: str) -> List[Technology]:
        return [t for t in self.technologies.values() if t.category == category]

    # -- components ---------------------------------------------------
    def add_component(self, comp: Component) -> Component:
        existing = self.components.get(comp.id)
        if existing is None:
            self.components[comp.id] = comp
            return comp
        existing.add_evidence(*comp.evidence)
        for k, v in comp.attrs.items():
            if k not in existing.attrs:
                existing.attrs[k] = v
            elif isinstance(existing.attrs[k], list) and isinstance(v, list):
                existing.attrs[k] = list(dict.fromkeys(existing.attrs[k] + v))
        existing.keywords = list(dict.fromkeys(existing.keywords + comp.keywords))
        if comp.verification == Verification.VERIFIED and existing.verification != Verification.VERIFIED:
            existing.verification = Verification.VERIFIED
            existing.confidence = max(existing.confidence or 0, comp.confidence or 0)
        if existing.group is None:
            existing.group = comp.group
        return existing

    def get(self, comp_id: str) -> Optional[Component]:
        return self.components.get(comp_id)

    def of_kind(self, *kinds: str) -> List[Component]:
        return sorted(
            (c for c in self.components.values() if c.kind in kinds), key=lambda c: c.id
        )

    # -- relations ----------------------------------------------------
    def add_relation(self, rel: Relation) -> Optional[Relation]:
        if rel.source == rel.target:
            return None
        existing = self.relations.get(rel.key())
        if existing is None:
            self.relations[rel.key()] = rel
            return rel
        known = {e.key() for e in existing.evidence}
        for ev in rel.evidence:
            if ev.key() not in known:
                existing.evidence.append(ev)
                known.add(ev.key())
        if rel.verification == Verification.VERIFIED:
            existing.verification = Verification.VERIFIED
            existing.confidence = max(existing.confidence or 0, rel.confidence or 0)
        existing.attrs["count"] = existing.attrs.get("count", 1) + rel.attrs.get("count", 1)
        if not existing.label and rel.label:
            existing.label = rel.label
        return existing

    def relations_of(self, comp_id: str) -> Iterator[Relation]:
        for rel in self.relations.values():
            if rel.source == comp_id or rel.target == comp_id:
                yield rel

    def outgoing(self, comp_id: str, kind: Optional[str] = None) -> List[Relation]:
        return [
            r
            for r in self.relations.values()
            if r.source == comp_id and (kind is None or r.kind == kind)
        ]

    def incoming(self, comp_id: str, kind: Optional[str] = None) -> List[Relation]:
        return [
            r
            for r in self.relations.values()
            if r.target == comp_id and (kind is None or r.kind == kind)
        ]

    def add_unknown(self, category: str, reason: str) -> None:
        if not any(u.category == category and u.reason == reason for u in self.unknowns):
            self.unknowns.append(Unknown(category, reason))

    def prune_dangling_relations(self) -> None:
        for key in list(self.relations):
            rel = self.relations[key]
            if rel.source not in self.components or rel.target not in self.components:
                del self.relations[key]

    # -- serialisation ------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "languages": dict(sorted(self.languages.items(), key=lambda kv: (-kv[1], kv[0]))),
            "technologies": [
                t.to_dict()
                for t in sorted(self.technologies.values(), key=lambda t: (t.category, t.name))
            ],
            "components": [c.to_dict() for c in sorted(self.components.values(), key=lambda c: c.id)],
            "relations": [
                r.to_dict()
                for r in sorted(self.relations.values(), key=lambda r: (r.source, r.target, r.kind))
            ],
            "unknowns": [u.to_dict() for u in self.unknowns],
        }

    @classmethod
    def from_dict(cls, name: str, data: Dict[str, Any]) -> "ArchitectureModel":
        model = cls(name=name)
        model.languages = dict(data.get("languages", {}))
        for t in data.get("technologies", []):
            tech = Technology.from_dict(t)
            model.technologies[tech.name] = tech
        for c in data.get("components", []):
            comp = Component.from_dict(c)
            model.components[comp.id] = comp
        for r in data.get("relations", []):
            rel = Relation.from_dict(r)
            model.relations[rel.key()] = rel
        model.unknowns = [Unknown(u["category"], u["reason"]) for u in data.get("unknowns", [])]
        return model
