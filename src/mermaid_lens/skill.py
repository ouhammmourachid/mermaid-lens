"""Install the bundled ``project-architecture`` Claude Code skill."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

SKILL_NAME = "project-architecture"


class SkillInstallError(RuntimeError):
    pass


def skill_source() -> Path:
    """Bundled copy (wheel) or the repository's ``skills/`` directory (editable/dev install)."""
    here = Path(__file__).resolve().parent
    candidates = [here / "_skill" / SKILL_NAME, here.parents[1] / "skills" / SKILL_NAME]
    for c in candidates:
        if (c / "SKILL.md").is_file():
            return c
    raise SkillInstallError("bundled skill files not found; reinstall mermaid-lens")


def install_skill(scope: str = "global", project: Optional[Path] = None, dest: Optional[Path] = None,
                  force: bool = False) -> Path:
    if dest is not None:
        skills_dir = dest
    elif scope == "project":
        skills_dir = (project or Path.cwd()) / ".claude" / "skills"
    else:
        skills_dir = Path.home() / ".claude" / "skills"
    target = skills_dir / SKILL_NAME
    src = skill_source()
    if target.exists():
        skill_md = target / "SKILL.md"
        ours = skill_md.is_file() and f"name: {SKILL_NAME}" in skill_md.read_text(encoding="utf-8", errors="replace")
        if not force:
            raise SkillInstallError(f"{target} already exists; use --force to replace it")
        if not ours:
            raise SkillInstallError(f"{target} exists and is not a {SKILL_NAME} skill; refusing to replace it")
        shutil.rmtree(target)
    shutil.copytree(src, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return target
