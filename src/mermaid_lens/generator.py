"""``init``: analyse a project and write the ``.mermaid/`` architecture directory."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union

from .analyzer import AnalysisResult, analyze_project
from .diagrams import DiagramResult, generate_all
from .manifest import (
    CONFIG,
    DEFAULT_CONFIG,
    MANIFEST,
    build_manifest,
    diagram_entry,
    dump,
    load_config,
    load_manifest,
    mermaid_dir,
)
from .rendering import RenderError, get_renderer, svg_path_for
from .reports import render_drift_report, render_generation_report, render_index
from .validation import errors, validate_script
from .writer import SafeWriter


@dataclass
class DocsReport:
    root: Path
    mermaid_dir: Path
    manifest: Dict[str, Any]
    renderer_note: str
    write_log: Dict[str, List[str]]
    invalid: List[str] = field(default_factory=list)
    render_errors: Dict[str, str] = field(default_factory=dict)
    rendered: List[str] = field(default_factory=list)
    drift: Optional[Dict[str, Any]] = None

    @property
    def diagrams(self) -> List[Dict[str, Any]]:
        return self.manifest["diagrams"]

    @property
    def skipped(self) -> List[Dict[str, Any]]:
        return self.manifest["skipped"]


def produce_docs(
    result: AnalysisResult,
    previous: Optional[Dict[str, Any]],
    renderer: str = "auto",
    render: bool = True,
    force: bool = False,
    dry_run: bool = False,
    drift: Optional[Dict[str, Any]] = None,
    precomputed: Optional[tuple] = None,
) -> DocsReport:
    """Shared by init and update: validate, write, render, index, report, manifest."""
    root = result.root
    base = mermaid_dir(root)
    diagrams, skipped = precomputed if precomputed else generate_all(result.model)
    prev_generated: Dict[str, str] = dict((previous or {}).get("generated_files", {}))
    prev_diagrams = {d["path"]: d for d in (previous or {}).get("diagrams", [])}
    writer = SafeWriter(base, prev_generated, force=force, dry_run=dry_run)

    entries: List[Dict[str, Any]] = []
    invalid: List[str] = []
    valid_diagrams: List[DiagramResult] = []
    for d in diagrams:
        issues = validate_script(d.script)
        errs = errors(issues)
        if errs:
            invalid.append(d.path)
            entries.append(diagram_entry(d, False, [str(i) for i in issues], None))
            continue
        writer.write_text(d.path, d.script)
        valid_diagrams.append(d)
        entries.append(diagram_entry(d, True, [str(i) for i in issues], None))

    renderer_obj, renderer_note = (None, "rendering disabled (--no-render)") if not render else get_renderer(renderer)
    render_errors: Dict[str, str] = {}
    rendered: List[str] = []
    by_path = {e["path"]: e for e in entries}
    for d in valid_diagrams:
        svg_rel = svg_path_for(base, d.path).relative_to(base).as_posix()
        prev = prev_diagrams.get(d.path)
        unchanged = prev is not None and prev.get("sha256") == by_path[d.path]["sha256"]
        if unchanged and svg_rel in prev_generated and (base / svg_rel).exists():
            writer.keep(svg_rel)
            by_path[d.path]["rendered"] = svg_rel
            continue
        if renderer_obj is None or dry_run:
            continue
        with tempfile.TemporaryDirectory(prefix="mermaid-lens-svg-") as tmp:
            tmp_svg = Path(tmp) / "out.svg"
            try:
                renderer_obj.render_svg(d.script, tmp_svg)
            except RenderError as exc:
                render_errors[d.path] = str(exc)
                by_path[d.path]["render_error"] = str(exc)[:300]
                continue
            if writer.write_bytes(svg_rel, tmp_svg.read_bytes()):
                by_path[d.path]["rendered"] = svg_rel
                rendered.append(svg_rel)

    # reports + index (content depends on the final manifest, so build it first without them)
    provisional = build_manifest(result, entries, skipped, writer.generated)
    index_md = render_index(provisional)
    writer.write_text("index.md", index_md)
    writer.write_text("reports/generation-report.md",
                      render_generation_report(provisional, renderer_note, writer.log.to_dict(), invalid))
    if drift is not None or previous is None or not (base / "reports/architecture-drift.md").exists():
        writer.write_text("reports/architecture-drift.md", render_drift_report(drift, provisional))
    else:
        writer.keep("reports/architecture-drift.md")
    writer.remove_obsolete()
    manifest = build_manifest(result, entries, skipped, writer.generated)
    manifest_path = base / MANIFEST
    if not dry_run:
        if manifest_path.exists() and previous is None and not force:
            # a manifest we cannot read is not ours to overwrite
            writer.log.skipped_user_file.append(MANIFEST)
        else:
            base.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(dump(manifest), encoding="utf-8")
        config_path = base / CONFIG
        if not config_path.exists():
            config_path.write_text(json.dumps(DEFAULT_CONFIG, indent=2) + "\n", encoding="utf-8")
    return DocsReport(root, base, manifest, renderer_note, writer.log.to_dict(), invalid, render_errors, rendered,
                      drift)


def init_docs(
    root: Union[str, Path],
    renderer: Optional[str] = None,
    render: bool = True,
    force: bool = False,
    dry_run: bool = False,
    exclude: Iterable[str] = (),
) -> DocsReport:
    root = Path(root).resolve()
    config = load_config(root)
    result = analyze_project(root, exclude=list(exclude) or config.get("exclude", []))
    previous = load_manifest(root)
    return produce_docs(result, previous, renderer=renderer or config.get("renderer", "auto"), render=render,
                        force=force, dry_run=dry_run)


def render_existing(
    root: Union[str, Path], renderer: str = "auto", only: Optional[List[str]] = None
) -> "tuple[List[str], Dict[str, str], str]":
    """Re-render the diagrams currently on disk (``mermaid-py render``)."""
    root = Path(root).resolve()
    manifest = load_manifest(root)
    if manifest is None:
        raise FileNotFoundError(f"no manifest in {mermaid_dir(root)}; run `mermaid-py init` first")
    renderer_obj, note = get_renderer(renderer)
    if renderer_obj is None:
        return [], {}, note
    base = mermaid_dir(root)
    writer = SafeWriter(base, manifest.get("generated_files", {}))
    done: List[str] = []
    failed: Dict[str, str] = {}
    for d in manifest.get("diagrams", []):
        if only and d["path"] not in only:
            continue
        src = base / d["path"]
        if not d.get("valid", True) or not src.exists():
            continue
        svg_rel = svg_path_for(base, d["path"]).relative_to(base).as_posix()
        with tempfile.TemporaryDirectory(prefix="mermaid-lens-svg-") as tmp:
            tmp_svg = Path(tmp) / "out.svg"
            try:
                renderer_obj.render_svg(src.read_text(encoding="utf-8"), tmp_svg)
            except RenderError as exc:
                failed[d["path"]] = str(exc)
                continue
            if writer.write_bytes(svg_rel, tmp_svg.read_bytes()):
                d["rendered"] = svg_rel
                d.pop("render_error", None)
                done.append(svg_rel)
    manifest.setdefault("generated_files", {}).update(writer.generated)
    (base / MANIFEST).write_text(dump(manifest), encoding="utf-8")
    return done, failed, note
