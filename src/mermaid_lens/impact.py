"""Code -> design: which diagrams, rules and in-progress features describe a file or symbol.

The reverse of ``@code``. Used before editing a file (what design depends on it?), after editing
(``--changed``: which diagrams may now be out of date?) and by the PostToolUse hook.
"""

from __future__ import annotations

import fnmatch
import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Union

from .design import Design, scan, split_ref


def _rel(root: Path, target: str) -> str:
    p = Path(target)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(root).as_posix()
        except ValueError:
            return p.as_posix()
    return PurePosixPath(target.replace("\\", "/")).as_posix().removeprefix("./")


def ref_matches(ref: str, target: str) -> bool:
    """Does a ``@code`` entry cover ``target`` (a repo-relative file path or a bare symbol name)?"""
    path, symbol = split_ref(ref)
    path = path.rstrip("/")
    if "/" not in target and "." not in target:  # bare symbol
        return bool(symbol) and (symbol == target or symbol.split(".")[-1] == target)
    t_path, t_symbol = split_ref(target)
    if any(ch in path for ch in "*?["):
        hit = fnmatch.fnmatch(t_path, path) or fnmatch.fnmatch(t_path, path.replace("**/", ""))
    else:
        hit = t_path == path or t_path.startswith(path + "/")
    if hit and t_symbol and symbol:
        return t_symbol == symbol
    return hit


@dataclass
class Impact:
    target: str
    diagrams: List[Dict[str, str]] = field(default_factory=list)
    rules: List[Dict[str, str]] = field(default_factory=list)
    features: List[Dict[str, str]] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.diagrams or self.rules)

    def to_dict(self) -> Dict[str, Any]:
        return {"target": self.target, "diagrams": self.diagrams, "rules": self.rules, "features": self.features}


def impact(root: Union[str, Path], targets: Iterable[str], design: Optional[Design] = None) -> List[Impact]:
    root = Path(root).resolve()
    design = design or scan(root)
    out = []
    for raw in targets:
        target = _rel(root, raw)
        imp = Impact(target)
        for d in design.diagrams:
            refs = [r for r in d.code if ref_matches(r, target)]
            if refs:
                imp.diagrams.append({"path": d.path, "type": d.type, "summary": d.summary, "via": refs[0]})
                for rid in d.rules:
                    r = design.rule(rid)
                    if r and r.id not in {x["id"] for x in imp.rules}:
                        imp.rules.append({"id": r.id, "text": r.text, "via": d.path})
        for r in design.rules:
            if r.id not in {x["id"] for x in imp.rules} and any(ref_matches(c, target) for c in r.code):
                imp.rules.append({"id": r.id, "text": r.text, "via": "rules.md"})
        paths = {d["path"] for d in imp.diagrams}
        for f in design.features:
            if f.status in ("proposed", "approved") and paths & {str(i) for i in f.meta.get("impacts") or []}:
                imp.features.append({"slug": f.slug, "status": f.status})
        out.append(imp)
    return out


def render(impacts: List[Impact]) -> str:
    lines = []
    for imp in impacts:
        if imp.empty:
            lines.append(f"{imp.target}: not described by any diagram (if it adds behaviour, it may need one)")
            continue
        lines.append(f"{imp.target}:")
        lines += [f"  diagram .mermaid/{d['path']} ({d['type']}): {d['summary']}" for d in imp.diagrams]
        lines += [f"  rule {r['id']}: {r['text']}" for r in imp.rules]
        lines += [f"  feature in progress: {f['slug']} [{f['status']}]" for f in imp.features]
    return "\n".join(lines)


# --------------------------------------------------------------------------- Claude Code hook
def _seen_file(session: str) -> Path:
    safe = "".join(ch for ch in session if ch.isalnum() or ch in "-_")[:64] or "default"
    return Path(tempfile.gettempdir()) / f"mermaid-lens-hook-{safe}.json"


def hook_message(root: Union[str, Path], payload: Dict[str, Any]) -> Optional[str]:
    """One line for a PostToolUse(Edit|Write) hook, at most once per file per session; None when irrelevant."""
    root = Path(payload.get("cwd") or root).resolve()
    if not (root / ".mermaid").is_dir():
        return None
    tool_input = payload.get("tool_input") or {}
    file_path = tool_input.get("file_path") or tool_input.get("path")
    if not file_path:
        return None
    target = _rel(root, file_path)
    if target.startswith(".mermaid/"):
        return None
    seen_path = _seen_file(str(payload.get("session_id") or ""))
    try:
        seen = set(json.loads(seen_path.read_text()))
    except (OSError, ValueError):
        seen = set()
    if target in seen:
        return None
    imp = impact(root, [target])[0]
    if imp.empty:
        return None
    seen.add(target)
    try:
        seen_path.write_text(json.dumps(sorted(seen)))
    except OSError:
        pass
    diagrams = ", ".join(d["path"] for d in imp.diagrams[:3])
    rules = "; ".join(f"{r['id']} {r['text']}" for r in imp.rules[:3])
    msg = f"mermaid-lens: {target} is described by {diagrams}."
    if rules:
        msg += f" Rules: {rules}."
    msg += " If behaviour changed, update the diagram (or the feature proposal) and run `mermaid-py refresh`."
    return msg


def hook_output(message: str, event: str = "PostToolUse") -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}})
