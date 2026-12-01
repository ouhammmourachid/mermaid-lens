"""Thin, failure-tolerant wrappers around the ``git`` command line."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


def _git(root: Path, *args: str, timeout: int = 30) -> Optional[str]:
    if shutil.which("git") is None:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def is_git_repo(root: Path) -> bool:
    out = _git(root, "rev-parse", "--is-inside-work-tree")
    return bool(out and out.strip() == "true")


def git_toplevel(root: Path) -> Optional[Path]:
    out = _git(root, "rev-parse", "--show-toplevel")
    return Path(out.strip()) if out else None


def head_revision(root: Path) -> Optional[str]:
    out = _git(root, "rev-parse", "HEAD")
    return out.strip() if out else None


def current_branch(root: Path) -> Optional[str]:
    out = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    return out.strip() if out else None


def revision_exists(root: Path, rev: str) -> bool:
    return _git(root, "cat-file", "-e", f"{rev}^{{commit}}") is not None


def list_files(root: Path) -> Optional[List[str]]:
    """Tracked + untracked-but-not-ignored files, relative to ``root``.

    Returns ``None`` when ``root`` is not inside a git work tree.
    """
    if not is_git_repo(root):
        return None
    out = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ".")
    if out is None:
        return None
    files = [f for f in out.split("\0") if f]
    # ls-files is relative to cwd (-C root), which is what we want.
    return sorted(set(files))


@dataclass
class ChangeSet:
    """Files changed between a recorded revision and the working tree."""

    base_revision: Optional[str]
    head_revision: Optional[str]
    added: List[str] = field(default_factory=list)
    modified: List[str] = field(default_factory=list)
    deleted: List[str] = field(default_factory=list)
    renamed: Dict[str, str] = field(default_factory=dict)  # old -> new
    method: str = "git"

    @property
    def changed_paths(self) -> List[str]:
        paths = set(self.added) | set(self.modified) | set(self.deleted)
        paths |= set(self.renamed) | set(self.renamed.values())
        return sorted(paths)

    def is_empty(self) -> bool:
        return not self.changed_paths

    def to_dict(self) -> Dict[str, object]:
        return {
            "method": self.method,
            "base_revision": self.base_revision,
            "head_revision": self.head_revision,
            "added": self.added,
            "modified": self.modified,
            "deleted": self.deleted,
            "renamed": self.renamed,
        }


def _parse_name_status(text: str, changes: ChangeSet) -> None:
    parts = text.split("\0")
    i = 0
    while i < len(parts):
        status = parts[i]
        if not status:
            i += 1
            continue
        code = status[0]
        if code in ("R", "C"):
            old, new = parts[i + 1], parts[i + 2]
            if code == "R":
                changes.renamed[old] = new
            else:
                changes.added.append(new)
            i += 3
            continue
        path = parts[i + 1]
        if code == "A":
            changes.added.append(path)
        elif code == "D":
            changes.deleted.append(path)
        else:
            changes.modified.append(path)
        i += 2


def changes_since(root: Path, base_rev: Optional[str]) -> Optional[ChangeSet]:
    """Committed + staged + unstaged + untracked changes since ``base_rev``.

    Returns ``None`` if git is unavailable or ``base_rev`` is unknown.
    """
    if not is_git_repo(root):
        return None
    head = head_revision(root)
    changes = ChangeSet(base_revision=base_rev, head_revision=head)
    if base_rev:
        if not revision_exists(root, base_rev):
            return None
        # Compare base revision with the *working tree* (covers commits, staged, unstaged).
        out = _git(root, "diff", "--relative", "--name-status", "-z", "-M", base_rev, "--", ".")
        if out is None:
            return None
        _parse_name_status(out, changes)
    else:
        out = _git(root, "diff", "--relative", "--name-status", "-z", "-M", "HEAD", "--", ".")
        if out:
            _parse_name_status(out, changes)
    untracked = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", ".")
    if untracked:
        for path in untracked.split("\0"):
            if path and path not in changes.added:
                changes.added.append(path)
    for lst in (changes.added, changes.modified, changes.deleted):
        lst.sort()
    return changes
