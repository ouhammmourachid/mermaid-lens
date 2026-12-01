"""Ownership-aware writes inside ``.mermaid/``.

Rules (never overwrite unrelated user files):

* A file is *owned* when the previous manifest lists it in ``generated_files``.
* Owned files whose current content still matches the recorded hash may be
  rewritten or deleted.
* Owned files edited by a human (hash mismatch) are left alone unless ``force``.
* Files we do not own are never overwritten unless ``force``.
* ``.mermaid/notes/`` and ``.mermaid/config.json`` are user space and never written
  (config.json is only created when missing).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

USER_SPACE = ("notes/", "config.json")


def _sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class WriteLog:
    written: List[str] = field(default_factory=list)
    unchanged: List[str] = field(default_factory=list)
    skipped_user_file: List[str] = field(default_factory=list)
    skipped_modified: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    kept_obsolete: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, List[str]]:
        return {k: v for k, v in self.__dict__.items() if v}


class SafeWriter:
    def __init__(self, base: Path, previous: Dict[str, str], force: bool = False, dry_run: bool = False):
        self.base = base
        self.previous = dict(previous)
        self.force = force
        self.dry_run = dry_run
        self.generated: Dict[str, str] = {}
        self.log = WriteLog()

    def _allowed(self, rel: str, target: Path) -> bool:
        if any(rel == p or rel.startswith(p) for p in USER_SPACE):
            return False
        if not target.exists():
            return True
        if self.force:
            return True
        recorded = self.previous.get(rel)
        if recorded is None:
            self.log.skipped_user_file.append(rel)
            return False
        if _sha_file(target) != recorded:
            self.log.skipped_modified.append(rel)
            return False
        return True

    def write_text(self, rel: str, content: str) -> bool:
        return self.write_bytes(rel, content.encode("utf-8"))

    def write_bytes(self, rel: str, content: bytes) -> bool:
        target = self.base / rel
        digest = hashlib.sha256(content).hexdigest()
        if target.exists() and _sha_file(target) == digest:
            self.generated[rel] = digest
            self.log.unchanged.append(rel)
            return True
        if not self._allowed(rel, target):
            if rel in self.previous:
                self.generated[rel] = self.previous[rel]  # keep ownership record of the human-edited file
            return False
        if not self.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        self.generated[rel] = digest
        self.log.written.append(rel)
        return True

    def adopt(self, rel: str) -> None:
        """Record an existing file (e.g. an SVG produced by an external renderer) as generated."""
        target = self.base / rel
        if target.exists():
            self.generated[rel] = _sha_file(target)
            if rel not in self.log.written:
                self.log.written.append(rel)

    def keep(self, rel: str) -> None:
        """Preserve an owned file untouched (incremental update)."""
        if rel in self.previous and (self.base / rel).exists():
            self.generated[rel] = self.previous[rel]

    def remove_obsolete(self) -> None:
        for rel, digest in sorted(self.previous.items()):
            if rel in self.generated:
                continue
            target = self.base / rel
            if not target.exists():
                continue
            if self.force or _sha_file(target) == digest:
                if not self.dry_run:
                    target.unlink()
                    parent = target.parent
                    while parent != self.base and parent.exists() and not any(parent.iterdir()):
                        parent.rmdir()
                        parent = parent.parent
                self.log.removed.append(rel)
            else:
                self.log.kept_obsolete.append(rel)
