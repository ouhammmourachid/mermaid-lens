"""manifest.json: the machine-readable architecture index.

Schema (version 1)::

    {
      "schema_version": 1,
      "generator": {...},
      "project": {"name", "git_revision", "git_branch", "analyzed_at", "dirty_files"},
      "summary": {"languages", "frameworks", "counts"},
      "technologies": [...], "components": [...], "relations": [...],
      "diagrams": [{"path", "title", "category", "kind", "description", "components", "sources",
                    "verification": {"verified", "inferred"}, "sha256", "valid", "issues", "rendered", "notes"}],
      "skipped": [{"path", "category", "reason"}],
      "modules": {"<component id>": {"path", "files", "depends_on", "dependents", "diagrams", "roles"}},
      "files": {"<rel path>": {"sha256", "module", "components", "diagrams", "imports"}},
      "unknowns": [...],
      "generated_files": {"<path inside .mermaid>": "<sha256>"}
    }
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__
from .analyzer import AnalysisResult
from .diagrams import DiagramResult, Skipped
from .model import ArchitectureModel, Kind
from .scanner import is_relevant

SCHEMA_VERSION = 1
MERMAID_DIR = ".mermaid"
MANIFEST = "manifest.json"
CONFIG = "config.json"
DEFAULT_CONFIG: Dict[str, Any] = {
    "renderer": "auto",
    "exclude": [],
    "context_max_chars": 6000,
    "hooks": {"session_start": False, "post_tool_use": False},
}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def mermaid_dir(root: Path) -> Path:
    return Path(root) / MERMAID_DIR


def load_manifest(root: Path) -> Optional[Dict[str, Any]]:
    path = mermaid_dir(root) / MANIFEST
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("schema_version") else None


def load_config(root: Path) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    path = mermaid_dir(root) / CONFIG
    if path.exists():
        try:
            user = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(user, dict):
                cfg.update(user)
        except ValueError:
            pass
    return cfg


def model_from_manifest(manifest: Dict[str, Any]) -> ArchitectureModel:
    return ArchitectureModel.from_dict(manifest.get("project", {}).get("name", "project"), manifest)


def build_manifest(
    result: AnalysisResult,
    diagrams: List[Dict[str, Any]],
    skipped: List[Skipped],
    generated_files: Dict[str, str],
) -> Dict[str, Any]:
    model = result.model
    data = model.to_dict()
    file_components: Dict[str, List[str]] = defaultdict(list)
    for comp in model.components.values():
        for f in comp.files:
            file_components[f].append(comp.id)
    file_diagrams: Dict[str, List[str]] = defaultdict(list)
    module_diagrams: Dict[str, List[str]] = defaultdict(list)
    for d in diagrams:
        for f in d["sources"]:
            file_diagrams[f].append(d["path"])
        for c in d["components"]:
            module_diagrams[c].append(d["path"])
    files: Dict[str, Dict[str, Any]] = {}
    tracked = set(model.file_modules) | set(file_components) | set(file_diagrams) | set(model.file_symbols)
    for rel in sorted(tracked):
        rec = result.ctx.files.get(rel)
        if rec is None:
            continue
        entry: Dict[str, Any] = {"sha256": rec.sha256}
        if rel in model.file_modules:
            entry["module"] = model.file_modules[rel]
        if file_components.get(rel):
            entry["components"] = sorted(set(file_components[rel]))[:30]
        if file_diagrams.get(rel):
            entry["diagrams"] = sorted(set(file_diagrams[rel]))
        if model.file_imports.get(rel):
            entry["imports"] = model.file_imports[rel][:30]
        if model.file_symbols.get(rel):
            entry["symbols"] = model.file_symbols[rel]
        files[rel] = entry
    modules: Dict[str, Dict[str, Any]] = {}
    for comp in model.of_kind(Kind.MODULE):
        deps = sorted({r.target for r in model.outgoing(comp.id, "imports")})
        dependents = sorted({r.source for r in model.incoming(comp.id, "imports")})
        modules[comp.id] = {
            "path": comp.attrs.get("path", ""),
            "language": comp.attrs.get("language"),
            "files": sorted(comp.attrs.get("files", [])),
            "roles": {k: sorted(v) for k, v in sorted(comp.attrs.get("roles", {}).items())},
            "depends_on": deps,
            "dependents": dependents,
            "diagrams": sorted(set(module_diagrams.get(comp.id, []))),
        }
    from ._compat import MERMAID_PY_VERSION

    counts: Dict[str, int] = defaultdict(int)
    for comp in model.components.values():
        counts[comp.kind] += 1
    return {
        "schema_version": SCHEMA_VERSION,
        "generator": {"name": "mermaid-lens", "version": __version__, "mermaid_py": MERMAID_PY_VERSION},
        "project": {
            "name": model.name,
            "git_revision": result.revision,
            "git_branch": result.branch,
            "analyzed_at": result.analyzed_at,
            "dirty_files": result.dirty_files[:200],
        },
        "summary": {
            "languages": data["languages"],
            "frameworks": sorted(t.name for t in model.techs("framework")),
            "counts": dict(sorted(counts.items())),
            "extractors": result.extractor_status,
        },
        "technologies": data["technologies"],
        "components": data["components"],
        "relations": data["relations"],
        "diagrams": diagrams,
        "skipped": [{"path": s.path, "category": s.category, "reason": s.reason} for s in skipped],
        "modules": modules,
        "files": files,
        "unknowns": data["unknowns"],
        "scanned_files": {rel: f.sha256 for rel, f in sorted(result.ctx.files.items()) if is_relevant(rel)},
        "generated_files": dict(sorted(generated_files.items())),
    }


def diagram_entry(d: DiagramResult, valid: bool, issues: List[str], rendered: Optional[str],
                  render_error: Optional[str] = None) -> Dict[str, Any]:
    entry: Dict[str, Any] = {
        "path": d.path,
        "title": d.title,
        "category": d.category,
        "kind": d.kind,
        "description": d.description,
        "components": d.components,
        "sources": d.sources,
        "verification": {"verified": d.verified, "inferred": d.inferred},
        "sha256": sha256_text(d.script),
        "valid": valid,
        "issues": issues,
        "rendered": rendered,
        "notes": d.notes,
    }
    if render_error:
        entry["render_error"] = render_error
    return entry


def dump(manifest: Dict[str, Any]) -> str:
    return json.dumps(manifest, indent=1, sort_keys=False, ensure_ascii=False) + "\n"
