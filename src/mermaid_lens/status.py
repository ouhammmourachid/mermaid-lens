"""Health of the design: coverage, validity, metadata, index freshness and diagrams whose code moved on."""

from __future__ import annotations

import glob
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from . import gitutils, graphify
from .catalog import TYPES
from .design import DESIGN_DIR, Design, index_is_current, scan, split_ref
from .knowledge import RULES


def _git_time(root: Path, rel: str) -> Optional[int]:
    out = gitutils._git(root, "log", "-1", "--format=%ct", "--", rel)
    return int(out.strip()) if out and out.strip() else None


def _dirty(root: Path, rel: str) -> bool:
    out = gitutils._git(root, "status", "--porcelain", "--", rel)
    return bool(out and out.strip())


def _mtime(path: Path) -> float:
    if path.is_dir():
        times = [p.stat().st_mtime for p in path.rglob("*") if p.is_file()][:5000]
        return max(times) if times else path.stat().st_mtime
    return path.stat().st_mtime


def _expand(root: Path, ref: str) -> List[Path]:
    if any(ch in ref for ch in "*?["):
        return [Path(p) for p in glob.glob(str(root / ref), recursive=True)]
    p = root / ref
    return [p] if p.exists() else []


def stale_diagrams(root: Union[str, Path], design: Optional[Design] = None) -> Dict[str, List[str]]:
    """Diagrams whose ``@code`` references changed after the diagram was last updated."""
    root = Path(root).resolve()
    design = design or scan(root)
    if design.config.get("check_code_refs") is False:
        return {}
    use_git = gitutils.is_git_repo(root)
    out: Dict[str, List[str]] = {}
    for d in design.diagrams:
        if not d.code:
            continue
        rel_diagram = f"{DESIGN_DIR}/{d.path}"
        if use_git and not _dirty(root, rel_diagram):
            base_time = _git_time(root, rel_diagram) or _mtime(root / rel_diagram)
        else:
            base_time = _mtime(root / rel_diagram)
        reasons: List[str] = []
        for ref in dict.fromkeys(split_ref(r)[0] for r in d.code):
            paths = _expand(root, ref)
            if not paths:
                reasons.append(f"{ref} no longer exists")
                continue
            if use_git:
                changed = _dirty(root, ref) and max(_mtime(p) for p in paths) > base_time
                t = _git_time(root, ref)
                changed = changed or (t is not None and t > base_time)
            else:
                changed = max(_mtime(p) for p in paths) > base_time + 1
            if changed:
                reasons.append(f"{ref} changed after the diagram")
        if reasons:
            out[d.path] = reasons
    return out


def project_status(root: Union[str, Path] = ".") -> Dict[str, Any]:
    root = Path(root).resolve()
    design = scan(root)
    if not design.base.is_dir():
        return {"initialized": False, "root": str(root),
                "message": "No .mermaid/ design yet. Run `/mermaid-lens init` (or `mermaid-py init`)."}
    counts = {t.key: len(design.by_type(t.key)) for t in TYPES}
    missing = [t.key for t in TYPES if t.bootstrap and not counts[t.key]]
    invalid = {d.path: d.errors for d in design.diagrams if d.errors}
    metadata = {d.path: d.issues for d in design.diagrams if any(i.startswith("missing @") for i in d.issues)}
    stale = stale_diagrams(root, design)
    overview_todo = design.overview is None or "TODO" in design.overview
    current = index_is_current(design)
    drafts = [d.path for d in design.diagrams if d.draft]
    rules_path = design.base / RULES
    rules_todo = rules_path.exists() and not design.rules
    healthy = not invalid and not stale and current and not overview_todo and not drafts
    problems = []
    if invalid:
        problems.append(f"{len(invalid)} invalid diagram(s)")
    if stale:
        problems.append(f"{len(stale)} diagram(s) may be stale")
    if not current:
        problems.append("index out of date (run `mermaid-py index`)")
    if overview_todo:
        problems.append("overview.md missing or unfinished")
    if drafts:
        problems.append(f"{len(drafts)} generated draft(s) to review")
    if rules_todo:
        problems.append("rules.md has no rules yet")
    if missing:
        problems.append("not yet designed: " + ", ".join(missing))
    summary = (f"design OK: {len(design.diagrams)} diagram(s)" if healthy and not missing
               else f"{len(design.diagrams)} diagram(s); " + "; ".join(problems))
    return {
        "initialized": True,
        "root": str(root),
        "healthy": healthy,
        "summary": summary,
        "diagram_count": len(design.diagrams),
        "counts": counts,
        "missing_types": missing,
        "invalid": invalid,
        "metadata_issues": metadata,
        "stale": stale,
        "index_current": current,
        "overview_complete": not overview_todo,
        "drafts": drafts,
        "rules": len(design.rules),
        "glossary_terms": len(design.glossary),
        "features": [f.to_dict() for f in design.features],
        "graphify": graphify.info(root),
    }

