"""Extractor plug-in architecture.

An extractor inspects a :class:`ScanContext` and records technologies,
components, relations and unknowns on an :class:`ArchitectureModel`.

To add support for a new technology, subclass :class:`Extractor`, decorate it
with :func:`register`, and import its module in ``extractors/__init__.py``.
Lower ``priority`` runs earlier; later extractors may rely on facts that
earlier ones stored in ``ctx.facts``.
"""

from __future__ import annotations

import traceback
from typing import Callable, Dict, List, Optional, Type

from ..model import ArchitectureModel
from ..scanner import ScanContext


class Extractor:
    name: str = "base"
    priority: int = 100
    #: human description used in reports
    description: str = ""

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:  # pragma: no cover
        return True

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:  # pragma: no cover
        raise NotImplementedError


REGISTRY: List[Type[Extractor]] = []


def register(cls: Type[Extractor]) -> Type[Extractor]:
    if cls not in REGISTRY:
        REGISTRY.append(cls)
    return cls


def run_extractors(
    ctx: ScanContext,
    model: ArchitectureModel,
    only: Optional[List[str]] = None,
    on_error: Optional[Callable[[str, BaseException], None]] = None,
) -> Dict[str, str]:
    """Run all applicable extractors. Returns ``{name: status}``."""
    status: Dict[str, str] = {}
    for cls in sorted(REGISTRY, key=lambda c: (c.priority, c.name)):
        ext = cls()
        if only and ext.name not in only:
            continue
        try:
            if not ext.applies(ctx, model):
                status[ext.name] = "not-applicable"
                continue
            ext.extract(ctx, model)
            status[ext.name] = "ok"
        except Exception as exc:  # noqa: BLE001 - one extractor must not break analysis
            status[ext.name] = f"error: {exc.__class__.__name__}: {exc}"
            model.add_unknown(
                ext.name,
                f"extractor failed ({exc.__class__.__name__}: {exc}); its results are missing",
            )
            if on_error:
                on_error(ext.name, exc)
            ctx.facts.setdefault("extractor_tracebacks", {})[ext.name] = traceback.format_exc()
    return status
