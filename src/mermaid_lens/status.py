"""Freshness checks: what changed since the documentation was generated, and which diagrams are stale."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

from . import gitutils
from .manifest import load_manifest, mermaid_dir
from .scanner import ScanContext, is_relevant

@dataclass
class Changes:
    method: str
    base_revision: Optional[str]
    head_revision: Optional[str]
    added: List[str] = field(default_factory=list)
    modified: List[str] = field(default_factory=list)
    deleted: List[str] = field(default_factory=list)
    renamed: Dict[str, str] = field(default_factory=dict)

    @property
    def paths(self) -> List[str]:
        return sorted(set(self.added) | set(self.modified) | set(self.deleted) | set(self.renamed)
                      | set(self.renamed.values()))

    def is_empty(self) -> bool:
        return not self.paths

    def to_dict(self) -> Dict[str, Any]:
        return {"added": self.added, "modified": self.modified, "deleted": self.deleted, "renamed": self.renamed}


def _sha(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def detect_changes(root: Path, manifest: Dict[str, Any]) -> Changes:
    """Git diff since the recorded revision (plus untracked files), verified by content hashes.

    Falls back to hashing when the project is not a git repository or the recorded
    revision no longer exists (e.g. after a rebase).
    """
    base_rev = manifest.get("project", {}).get("git_revision")
    tracked: Dict[str, Dict[str, Any]] = manifest.get("files", {})
    git_changes = gitutils.changes_since(root, base_rev) if base_rev else None
    if git_changes is not None:
        ch = Changes("git", base_rev, git_changes.head_revision)
        ch.added = [p for p in git_changes.added if is_relevant(p)]
        ch.modified = [p for p in git_changes.modified if is_relevant(p)]
        ch.deleted = [p for p in git_changes.deleted if is_relevant(p)]
        ch.renamed = {a: b for a, b in git_changes.renamed.items() if is_relevant(a) or is_relevant(b)}
        # files that were already dirty at analysis time and have not changed since are not new changes
        dirty = set(manifest.get("project", {}).get("dirty_files", []))
        if dirty:
            scanned = manifest.get("scanned_files") or {}
            for lst in (ch.added, ch.modified):
                for p in list(lst):
                    recorded = tracked.get(p, {}).get("sha256") or scanned.get(p)
                    if p in dirty and recorded and _sha(root / p) == recorded:
                        lst.remove(p)
            # already deleted/renamed when analysed, and still absent -> not a new change
            ch.deleted = [p for p in ch.deleted if not (p in dirty and p not in tracked and p not in scanned)]
            ch.renamed = {a: b for a, b in ch.renamed.items()
                          if not (a in dirty and b in dirty and _sha(root / b) == scanned.get(b))}
        return ch
    # hash-based detection over every relevant file seen at analysis time
    method = "hash" if not gitutils.is_git_repo(root) else "hash (recorded git revision not found)"
    ch = Changes(method, base_rev, gitutils.head_revision(root))
    recorded: Dict[str, str] = dict(manifest.get("scanned_files") or {})
    for rel, rec in tracked.items():
        recorded.setdefault(rel, rec.get("sha256"))
    scan = ScanContext.scan(root)
    current = {rel: f.sha256 for rel, f in scan.files.items() if is_relevant(rel)}
    for rel, digest in sorted(recorded.items()):
        if rel not in current:
            ch.deleted.append(rel)
        elif current[rel] != digest:
            ch.modified.append(rel)
    ch.added = sorted(rel for rel in current if rel not in recorded)
    return ch


def affected(manifest: Dict[str, Any], changes: Changes) -> Dict[str, List[str]]:
    files = manifest.get("files", {})
    modules = manifest.get("modules", {})
    mods: Set[str] = set()
    diagrams: Set[str] = set()
    for path in changes.paths:
        rec = files.get(path)
        if rec:
            if rec.get("module"):
                mods.add(rec["module"])
            diagrams.update(rec.get("diagrams", []))
        else:  # new file: belongs to the module whose directory contains it
            best = None
            for mid, m in modules.items():
                mp = m.get("path") or ""
                if mp and (path.startswith(mp + "/")) and (best is None or len(mp) > len(modules[best]["path"])):
                    best = mid
            if best:
                mods.add(best)
    for mid in mods:
        diagrams.update(modules.get(mid, {}).get("diagrams", []))
    return {"modules": sorted(mods), "diagrams": sorted(diagrams)}


def project_status(root: Union[str, Path] = ".") -> Dict[str, Any]:
    root = Path(root).resolve()
    manifest = load_manifest(root)
    if manifest is None:
        return {"initialized": False, "root": str(root),
                "message": f"No architecture documentation. Run `mermaid-py init {root}`."}
    changes = detect_changes(root, manifest)
    impact = affected(manifest, changes)
    base = mermaid_dir(root)
    modified_generated, missing_generated = [], []
    for rel, digest in manifest.get("generated_files", {}).items():
        current = _sha(base / rel)
        if current is None:
            missing_generated.append(rel)
        elif current != digest:
            modified_generated.append(rel)
    stale_refs = sorted(p for p in changes.deleted if p in manifest.get("files", {}))
    invalid = [d["path"] for d in manifest.get("diagrams", []) if not d.get("valid", True)]
    head = gitutils.head_revision(root)
    stale = not changes.is_empty()
    project = manifest["project"]
    summary = (
        f"architecture docs are up to date (analyzed {project['analyzed_at']}"
        + (f", rev {project['git_revision'][:10]}" if project.get("git_revision") else "") + ")"
        if not stale else
        f"{len(changes.paths)} relevant file(s) changed since analysis; {len(impact['diagrams'])} diagram(s) may be "
        f"stale. Run `mermaid-py update`."
    )
    return {
        "initialized": True,
        "root": str(root),
        "fresh": not stale,
        "summary": summary,
        "project": project,
        "head_revision": head,
        "detection": changes.method,
        "changes": changes.to_dict(),
        "affected_modules": impact["modules"],
        "stale_diagrams": impact["diagrams"],
        "stale_references": stale_refs,
        "modified_generated_files": sorted(modified_generated),
        "missing_generated_files": sorted(missing_generated),
        "invalid_diagrams": invalid,
        "diagram_count": len(manifest.get("diagrams", [])),
    }
