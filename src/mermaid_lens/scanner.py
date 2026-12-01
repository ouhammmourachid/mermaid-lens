"""Project file discovery, hashing and cached parsing."""

from __future__ import annotations

import ast
import fnmatch
import posixpath
import hashlib
import json
import os
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import gitutils

DEFAULT_EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".mermaid",
    "node_modules",
    ".venv",
    "venv",
    "env",
    ".env",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    "dist",
    "build",
    ".next",
    ".nuxt",
    ".turbo",
    ".vercel",
    "coverage",
    "htmlcov",
    ".idea",
    ".vscode",
    "site-packages",
    ".terraform",
    "vendor",
    "target",
    ".cache",
    "staticfiles",
}

LANGUAGE_BY_EXT = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "csharp",
    ".swift": "swift",
    ".tf": "terraform",
    ".sql": "sql",
    ".prisma": "prisma",
    ".vue": "vue",
    ".svelte": "svelte",
}

MAX_PARSE_BYTES = 1_000_000

TEST_FILE_RE = re.compile(
    r"(^|/)(tests?|__tests__|spec|e2e)(/|$)|(^|/)test_[^/]+\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$"
)


CONFIG_NAMES = {"package.json", "pyproject.toml", "requirements.txt", "setup.py", "setup.cfg", "Pipfile",
                "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", "tsconfig.json",
                "jsconfig.json", "serverless.yml", "serverless.yaml", "template.yaml", "template.yml",
                ".gitlab-ci.yml", "Jenkinsfile", "alembic.ini", "cdk.json", "nginx.conf", "Caddyfile"}
CONFIG_EXTS = {".tf", ".prisma", ".conf"}


def is_relevant(rel: str) -> bool:
    """Files whose changes can affect the architecture documentation."""
    if rel.startswith(".mermaid/") or "/.mermaid/" in rel:
        return False
    name = posixpath.basename(rel)
    ext = posixpath.splitext(name)[1].lower()
    if ext in LANGUAGE_BY_EXT or ext in CONFIG_EXTS or name in CONFIG_NAMES:
        return True
    if name.startswith("Dockerfile") or name.endswith(".Dockerfile") or name.startswith("requirements"):
        return True
    if rel.startswith(".github/workflows/") or "/adr/" in rel or rel.startswith(("adr/", "docs/decisions/")):
        return True
    if name.startswith("docker-compose") or name.endswith((".template.yaml", ".template.yml", ".template.json")):
        return True
    return False


def is_test_path(rel: str) -> bool:
    return bool(TEST_FILE_RE.search(rel))


@dataclass
class FileRecord:
    rel: str
    language: Optional[str]
    size: int
    sha256: str


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _walk(root: Path, excluded: set) -> List[str]:
    result: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in excluded and not d.endswith(".egg-info"))
        rel_dir = os.path.relpath(dirpath, root)
        for name in sorted(filenames):
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            result.append(rel.replace(os.sep, "/"))
    return result


@dataclass
class ScanContext:
    """Files of a project plus memoised readers shared by all extractors."""

    root: Path
    files: Dict[str, FileRecord] = field(default_factory=dict)
    exclude_globs: List[str] = field(default_factory=list)
    git: bool = False
    _text: Dict[str, Optional[str]] = field(default_factory=dict, repr=False)
    _ast: Dict[str, Optional[ast.AST]] = field(default_factory=dict, repr=False)
    parse_errors: List[str] = field(default_factory=list)
    #: shared scratch space for extractors (e.g. dependency index, python module index)
    facts: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def scan(cls, root: Path, exclude_globs: Iterable[str] = ()) -> "ScanContext":
        root = root.resolve()
        excluded_dirs = set(DEFAULT_EXCLUDED_DIRS)
        globs = list(exclude_globs)
        git_files = gitutils.list_files(root)
        paths = git_files if git_files is not None else _walk(root, excluded_dirs)
        ctx = cls(root=root, exclude_globs=globs, git=git_files is not None)
        for rel in paths:
            parts = rel.split("/")
            if any(p in excluded_dirs for p in parts[:-1]):
                continue
            if any(fnmatch.fnmatch(rel, g) for g in globs):
                continue
            full = root / rel
            if not full.is_file() or full.is_symlink():
                continue
            try:
                size = full.stat().st_size
                sha = file_sha256(full)
            except OSError:
                continue
            ext = full.suffix.lower()
            ctx.files[rel] = FileRecord(rel, LANGUAGE_BY_EXT.get(ext), size, sha)
        return ctx

    # -- queries ------------------------------------------------------
    def paths(self, language: Optional[str] = None) -> List[str]:
        if language is None:
            return sorted(self.files)
        return sorted(r for r, f in self.files.items() if f.language == language)

    def glob(self, *patterns: str) -> List[str]:
        out = []
        for rel in sorted(self.files):
            name = rel.rsplit("/", 1)[-1]
            for pat in patterns:
                if fnmatch.fnmatch(rel, pat) or ("/" not in pat and fnmatch.fnmatch(name, pat)):
                    out.append(rel)
                    break
        return out

    def exists(self, rel: str) -> bool:
        return rel in self.files

    def language_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for rec in self.files.values():
            if rec.language:
                counts[rec.language] = counts.get(rec.language, 0) + 1
        return counts

    # -- readers ------------------------------------------------------
    def read(self, rel: str) -> Optional[str]:
        if rel in self._text:
            return self._text[rel]
        text: Optional[str] = None
        rec = self.files.get(rel)
        if rec is not None and rec.size <= MAX_PARSE_BYTES:
            try:
                text = (self.root / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = None
        self._text[rel] = text
        return text

    def python_ast(self, rel: str) -> Optional[ast.AST]:
        if rel in self._ast:
            return self._ast[rel]
        tree: Optional[ast.AST] = None
        text = self.read(rel)
        if text is not None:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    tree = ast.parse(text, filename=rel)
            except (SyntaxError, ValueError):
                self.parse_errors.append(rel)
                tree = None
        self._ast[rel] = tree
        return tree

    def json(self, rel: str) -> Optional[Any]:
        text = self.read(rel)
        if text is None:
            return None
        try:
            return json.loads(text)
        except ValueError:
            try:
                return json.loads(strip_json_comments(text))
            except ValueError:
                return None

    def yaml(self, rel: str) -> Optional[Any]:
        text = self.read(rel)
        if text is None:
            return None
        return load_yaml(text)


def strip_json_comments(text: str) -> str:
    """Remove // and /* */ comments and trailing commas (tsconfig-style JSON)."""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j == -1 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
        else:
            out.append(ch)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def load_yaml(text: str) -> Optional[Any]:
    """Load YAML, tolerating CloudFormation-style custom tags (!Ref, !GetAtt...)."""
    try:
        import yaml
    except ImportError:  # pragma: no cover - pyyaml is a declared dependency
        return None

    class _Loader(yaml.SafeLoader):
        pass

    def _unknown(loader: Any, suffix: str, node: Any) -> Any:
        if isinstance(node, yaml.ScalarNode):
            return {"!" + suffix: loader.construct_scalar(node)}
        if isinstance(node, yaml.SequenceNode):
            return {"!" + suffix: loader.construct_sequence(node)}
        return {"!" + suffix: loader.construct_mapping(node)}

    _Loader.add_multi_constructor("!", _unknown)
    try:
        return yaml.load(text, Loader=_Loader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError:
        return None


def line_of(text: str, needle: str, start: int = 0) -> Optional[int]:
    """1-based line number of the first occurrence of ``needle``."""
    idx = text.find(needle, start)
    if idx < 0:
        return None
    return text.count("\n", 0, idx) + 1


def line_at(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1
