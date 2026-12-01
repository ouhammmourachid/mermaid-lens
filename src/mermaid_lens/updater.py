"""``update``: incremental regeneration driven by git change detection.

1. Detect changed files since the recorded revision (git; hash fallback).
2. Map them to affected modules and diagrams using the *previous* manifest.
3. Re-analyse (deterministic, local) and regenerate diagrams in memory.
4. Write only diagrams whose content changed; unchanged files are left
   byte-for-byte untouched and are not re-validated by a renderer or re-rendered.
5. Update manifest + source references (deleted/renamed files drop out).
6. Write ``reports/architecture-drift.md`` describing the architectural changes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Union

from .analyzer import analyze_project
from .diagrams import generate_all
from .generator import DocsReport, init_docs, produce_docs
from .manifest import load_config, load_manifest, sha256_text
from .status import affected, detect_changes


class UpToDate(Exception):
    """Raised internally when nothing relevant changed."""


def _rel_key(r: Dict[str, Any]) -> str:
    return f"{r['source']} --{r['kind']}--> {r['target']}"


def update_docs(
    root: Union[str, Path],
    renderer: Optional[str] = None,
    render: bool = True,
    force: bool = False,
    dry_run: bool = False,
    full: bool = False,
    exclude: Iterable[str] = (),
) -> DocsReport:
    root = Path(root).resolve()
    previous = load_manifest(root)
    config = load_config(root)
    renderer = renderer or config.get("renderer", "auto")
    if previous is None:
        return init_docs(root, renderer=renderer, render=render, force=force, dry_run=dry_run, exclude=exclude)
    changes = detect_changes(root, previous)
    impact = affected(previous, changes)
    if changes.is_empty() and not full and not force:
        report = DocsReport(root, root / ".mermaid", previous, "not needed", {}, drift={
            "up_to_date": True, "method": changes.method, "base_revision": changes.base_revision})
        return report
    result = analyze_project(root, exclude=list(exclude) or config.get("exclude", []))
    diagrams, skipped = generate_all(result.model)
    prev_diagrams = {d["path"]: d for d in previous.get("diagrams", [])}
    new_paths = {d.path for d in diagrams}
    changed = sorted(d.path for d in diagrams if d.path in prev_diagrams
                     and prev_diagrams[d.path].get("sha256") != sha256_text(d.script))
    added = sorted(p for p in new_paths if p not in prev_diagrams)
    removed = sorted(p for p in prev_diagrams if p not in new_paths)
    new_model = result.model.to_dict()
    old_ids = {c["id"] for c in previous.get("components", [])}
    new_ids = {c["id"] for c in new_model["components"]}
    old_rels = {_rel_key(r) for r in previous.get("relations", [])}
    new_rels = {_rel_key(r) for r in new_model["relations"]}
    stale_refs = sorted(p for p in changes.deleted + list(changes.renamed) if p in previous.get("files", {}))
    drift = {
        "method": changes.method,
        "base_revision": changes.base_revision,
        "base_analyzed_at": previous.get("project", {}).get("analyzed_at"),
        "changes": changes.to_dict(),
        "affected_modules": impact["modules"],
        "predicted_diagrams": impact["diagrams"],
        "changed_diagrams": changed,
        "added_diagrams": added,
        "removed_diagrams": removed,
        "components": {"added": sorted(new_ids - old_ids), "removed": sorted(old_ids - new_ids)},
        "relations": {"added": sorted(new_rels - old_rels), "removed": sorted(old_rels - new_rels)},
        "stale_references": stale_refs,
    }
    return produce_docs(result, previous, renderer=renderer, render=render, force=force, dry_run=dry_run,
                        drift=drift, precomputed=(diagrams, skipped))
