"""Diagram generators: architecture model -> Mermaid diagrams (via mermaid-py).

Each generator returns diagrams *only* when the model contains enough verified
material; otherwise it returns a :class:`Skipped` with the reason, which is
reported in ``reports/generation-report.md`` instead of inventing a diagram.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple, Union

from ..model import ArchitectureModel, Component, Relation, Verification


@dataclass
class DiagramResult:
    path: str  # relative to .mermaid/
    title: str
    category: str  # architecture | data | workflows | dependencies
    kind: str  # flowchart | erDiagram | sequenceDiagram
    description: str
    script: str
    components: List[str] = field(default_factory=list)
    sources: List[str] = field(default_factory=list)
    verified: int = 0
    inferred: int = 0
    notes: List[str] = field(default_factory=list)


@dataclass
class Skipped:
    path: str
    category: str
    reason: str


Outcome = Union[DiagramResult, Skipped]


class Tracker:
    """Collects the components/relations a diagram shows, for evidence & counts."""

    def __init__(self, model: ArchitectureModel):
        self.model = model
        self.components: Dict[str, Component] = {}
        self.relations: Dict[Tuple[str, str, str], Relation] = {}
        self.extra_sources: Set[str] = set()

    def comp(self, comp: Optional[Component]) -> Optional[Component]:
        if comp is not None:
            self.components[comp.id] = comp
        return comp

    def rel(self, rel: Relation) -> Relation:
        self.relations[rel.key()] = rel
        return rel

    def source(self, *files: str) -> None:
        self.extra_sources.update(f for f in files if f)

    def result(self, path: str, title: str, category: str, kind: str, description: str, script: str,
               notes: Iterable[str] = ()) -> DiagramResult:
        sources: Set[str] = set(self.extra_sources)
        verified = inferred = 0
        for c in self.components.values():
            sources.update(e.file for e in c.evidence)
            if c.verification == Verification.VERIFIED:
                verified += 1
            else:
                inferred += 1
        for r in self.relations.values():
            sources.update(e.file for e in r.evidence)
            if r.verification == Verification.VERIFIED:
                verified += 1
            else:
                inferred += 1
        return DiagramResult(
            path=path,
            title=title,
            category=category,
            kind=kind,
            description=description,
            script=script,
            components=sorted(self.components),
            sources=sorted(s for s in sources if s),
            verified=verified,
            inferred=inferred,
            notes=list(notes),
        )


Generator = Callable[[ArchitectureModel], List[Outcome]]
GENERATORS: List[Tuple[str, Generator]] = []


def generator(name: str) -> Callable[[Generator], Generator]:
    def deco(fn: Generator) -> Generator:
        GENERATORS.append((name, fn))
        return fn

    return deco


def generate_all(model: ArchitectureModel, only: Optional[Iterable[str]] = None) -> Tuple[List[DiagramResult], List[Skipped]]:
    from . import architecture, data, dependencies, workflows  # noqa: F401  (registration)

    wanted = set(only) if only else None
    results: List[DiagramResult] = []
    skipped: List[Skipped] = []
    seen_paths: Set[str] = set()
    for name, fn in GENERATORS:
        if wanted and name not in wanted:
            continue
        for outcome in fn(model):
            if isinstance(outcome, Skipped):
                skipped.append(outcome)
            elif outcome.path not in seen_paths:
                seen_paths.add(outcome.path)
                results.append(outcome)
    return results, skipped


__all__ = ["DiagramResult", "Skipped", "Tracker", "generate_all", "generator", "GENERATORS"]
