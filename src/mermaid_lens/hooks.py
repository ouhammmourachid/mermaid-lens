"""Claude Code hooks: a compact design primer at session start and design impact after edits.

``mermaid-py prime`` prints a < ~1k-token orientation (purpose, architecture, rules, diagram list, health)
for a SessionStart hook, so the agent knows the app before its first turn without spending a turn on it.
``mermaid-py install-hooks`` merges the hooks into ``.claude/settings.json`` idempotently.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Union

from .design import scan
from .knowledge import section

PRIME_CMD = "mermaid-py prime --quiet-if-missing"
IMPACT_CMD = "mermaid-py impact --hook"


def _first(text: str, limit: int) -> str:
    text = " ".join(l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith(("<!--", ">")))
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def prime(root: Union[str, Path], max_chars: int = 3500) -> str:
    from .status import project_status

    design = scan(root)
    if not design.base.is_dir():
        return ""
    name = design.config.get("system_name") or design.root.name
    ov = design.overview or ""
    lines = [f"# Design primer: {name} (.mermaid/, mermaid-lens)",
             "Use the design before reading code: `mermaid-py context \"<task>\"` returns the relevant diagrams, "
             "rules, past decisions and code anchors in one call."]
    purpose = _first(section(ov, "purpose"), 450)
    arch = _first(section(ov, "architecture"), 650)
    if purpose and "TODO" not in purpose:
        lines.append(f"Purpose: {purpose}")
    if arch and "TODO" not in arch:
        lines.append(f"Architecture: {arch}")
    if design.rules:
        ordered = sorted(design.rules, key=lambda r: (not r.is_global, r.id))
        lines.append("Rules (rules.md): " + " | ".join(f"{r.id} {r.text}" for r in ordered[:12]))
    if design.diagrams:
        lines.append("Diagrams:")
        for d in design.diagrams[:30]:
            summary = d.summary if len(d.summary) <= 90 else d.summary[:89] + "…"
            lines.append(f"- {d.path}: {summary or d.title}")
    open_features = [f for f in design.features if f.status in ("proposed", "approved")]
    if open_features:
        lines.append("Features in progress: " + ", ".join(f"{f.slug} [{f.status}]" for f in open_features))
    st = project_status(root)
    if not st.get("healthy"):
        lines.append(f"Design health: {st.get('summary')}")
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[: max_chars - 40].rsplit("\n", 1)[0] + "\n… (see .mermaid/index.md)"


def _has(entries: List[Dict[str, Any]], command: str) -> bool:
    return any(h.get("command") == command for e in entries for h in e.get("hooks", []))


def install_hooks(project: Union[str, Path], local: bool = False) -> Path:
    project = Path(project).resolve()
    path = project / ".claude" / ("settings.local.json" if local else "settings.json")
    data: Dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8") or "{}")
        except ValueError as exc:
            raise ValueError(f"{path} is not valid JSON ({exc}); fix it or merge the hooks by hand") from None
    hooks = data.setdefault("hooks", {})
    session = hooks.setdefault("SessionStart", [])
    if not _has(session, PRIME_CMD):
        session.append({"hooks": [{"type": "command", "command": PRIME_CMD}]})
    post = hooks.setdefault("PostToolUse", [])
    if not _has(post, IMPACT_CMD):
        post.append({"matcher": "Write|Edit|MultiEdit", "hooks": [{"type": "command", "command": IMPACT_CMD}]})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path
