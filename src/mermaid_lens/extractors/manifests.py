"""Dependency manifests: requirements*.txt, pyproject.toml, setup.*, Pipfile, package.json."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..knowledge import JS_PACKAGES, PYTHON_PACKAGES, normalize_dist
from ..model import ArchitectureModel, Evidence
from ..scanner import ScanContext, line_of
from .base import Extractor, register

try:  # Python 3.11+
    import tomllib as _toml  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - depends on interpreter
    try:
        import tomli as _toml  # type: ignore[import-not-found,no-redef]
    except ImportError:
        _toml = None  # type: ignore[assignment]

REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._\-]*)(\[[^\]]*\])?")


@dataclass
class JsPackage:
    dir: str  # "" for repository root
    file: str
    name: str
    deps: Dict[str, str] = field(default_factory=dict)
    dev_deps: Dict[str, str] = field(default_factory=dict)
    scripts: Dict[str, str] = field(default_factory=dict)
    main: Optional[str] = None
    workspaces: List[str] = field(default_factory=list)

    def all_deps(self) -> Dict[str, str]:
        return {**self.dev_deps, **self.deps}


@dataclass
class DependencyIndex:
    python: Dict[str, List[Evidence]] = field(default_factory=dict)
    js: Dict[str, List[Evidence]] = field(default_factory=dict)
    js_packages: List[JsPackage] = field(default_factory=list)
    python_scripts: Dict[str, Tuple[str, Evidence]] = field(default_factory=dict)

    def has_py(self, *names: str) -> bool:
        return any(normalize_dist(n) in self.python for n in names)

    def has_js(self, *names: str) -> bool:
        return any(n in self.js for n in names)

    def py_evidence(self, name: str) -> List[Evidence]:
        return self.python.get(normalize_dist(name), [])

    def js_evidence(self, name: str) -> List[Evidence]:
        return self.js.get(name, [])

    def package_for(self, rel: str) -> Optional[JsPackage]:
        """Closest package.json that contains ``rel``."""
        best: Optional[JsPackage] = None
        for pkg in self.js_packages:
            prefix = pkg.dir + "/" if pkg.dir else ""
            if rel.startswith(prefix) and (best is None or len(pkg.dir) > len(best.dir)):
                best = pkg
        return best


def get_deps(ctx: ScanContext) -> DependencyIndex:
    deps = ctx.facts.get("deps")
    if deps is None:
        deps = DependencyIndex()
        ctx.facts["deps"] = deps
    return deps


def _add(index: Dict[str, List[Evidence]], name: str, ev: Evidence) -> None:
    lst = index.setdefault(name, [])
    if ev.key() not in {e.key() for e in lst}:
        lst.append(ev)


def _req_name(spec: str) -> Optional[str]:
    spec = spec.strip()
    if not spec or spec.startswith(("#", "-", "git+", "http")):
        return None
    m = REQ_NAME_RE.match(spec)
    return normalize_dist(m.group(1)) if m else None


@register
class ManifestExtractor(Extractor):
    name = "manifests"
    priority = 10
    description = "Dependency manifests (requirements, pyproject, setup, Pipfile, package.json)"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return True

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        deps = get_deps(ctx)
        for rel in ctx.glob("requirements*.txt", "*/requirements*.txt", "requirements/*.txt", "*/requirements/*.txt"):
            self._requirements(ctx, rel, deps)
        for rel in ctx.glob("pyproject.toml", "*/pyproject.toml"):
            self._pyproject(ctx, rel, deps)
        for rel in ctx.glob("setup.py", "*/setup.py", "setup.cfg", "*/setup.cfg"):
            self._setup(ctx, rel, deps)
        for rel in ctx.glob("Pipfile", "*/Pipfile"):
            self._pipfile(ctx, rel, deps)
        for rel in ctx.glob("package.json"):
            if "/node_modules/" in rel:
                continue
            self._package_json(ctx, rel, deps)
        self._technologies(ctx, model, deps)

    # -- python ---------------------------------------------------------
    def _requirements(self, ctx: ScanContext, rel: str, deps: DependencyIndex) -> None:
        text = ctx.read(rel) or ""
        for i, line in enumerate(text.splitlines(), 1):
            name = _req_name(line.split("#", 1)[0])
            if name:
                _add(deps.python, name, Evidence(rel, i, name, line.strip()))

    def _pyproject(self, ctx: ScanContext, rel: str, deps: DependencyIndex) -> None:
        text = ctx.read(rel) or ""
        specs: List[str] = []
        scripts: Dict[str, str] = {}
        data: Optional[Dict[str, Any]] = None
        if _toml is not None:
            try:
                data = _toml.loads(text)
            except Exception:  # noqa: BLE001
                data = None
        if data is not None:
            project = data.get("project", {})
            specs.extend(project.get("dependencies", []) or [])
            for extra in (project.get("optional-dependencies") or {}).values():
                specs.extend(extra)
            scripts.update(project.get("scripts", {}) or {})
            poetry = data.get("tool", {}).get("poetry", {})
            specs.extend(k for k in (poetry.get("dependencies") or {}) if k != "python")
            specs.extend((poetry.get("dev-dependencies") or {}).keys())
            for group in (poetry.get("group") or {}).values():
                specs.extend((group.get("dependencies") or {}).keys())
            scripts.update(poetry.get("scripts", {}) or {})
            groups = data.get("dependency-groups") or {}
            for items in groups.values():
                specs.extend(i for i in items if isinstance(i, str))
        else:
            specs, scripts = _pyproject_fallback(text)
        for spec in specs:
            name = _req_name(spec)
            if name:
                _add(deps.python, name, Evidence(rel, line_of(text, spec.split()[0].split("[")[0]) or None, name))
        for script, target in scripts.items():
            if isinstance(target, str):
                deps.python_scripts[script] = (target, Evidence(rel, line_of(text, script), script, target))

    def _setup(self, ctx: ScanContext, rel: str, deps: DependencyIndex) -> None:
        text = ctx.read(rel) or ""
        if rel.endswith(".py"):
            m = re.search(r"install_requires\s*=\s*\[(.*?)\]", text, re.S)
            items = re.findall(r"['\"]([^'\"]+)['\"]", m.group(1)) if m else []
        else:
            m = re.search(r"install_requires\s*=\s*\n((?:[ \t]+.+\n?)+)", text)
            items = [ln.strip() for ln in m.group(1).splitlines()] if m else []
        for spec in items:
            name = _req_name(spec)
            if name:
                _add(deps.python, name, Evidence(rel, line_of(text, spec), name))

    def _pipfile(self, ctx: ScanContext, rel: str, deps: DependencyIndex) -> None:
        text = ctx.read(rel) or ""
        section = None
        for i, line in enumerate(text.splitlines(), 1):
            s = line.strip()
            if s.startswith("["):
                section = s.strip("[]")
                continue
            if section in ("packages", "dev-packages") and "=" in s:
                name = _req_name(s.split("=", 1)[0].strip().strip('"'))
                if name:
                    _add(deps.python, name, Evidence(rel, i, name))

    # -- javascript -----------------------------------------------------
    def _package_json(self, ctx: ScanContext, rel: str, deps: DependencyIndex) -> None:
        data = ctx.json(rel)
        if not isinstance(data, dict):
            return
        text = ctx.read(rel) or ""
        pkg_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""
        ws = data.get("workspaces") or []
        if isinstance(ws, dict):
            ws = ws.get("packages", [])
        pkg = JsPackage(
            dir=pkg_dir,
            file=rel,
            name=str(data.get("name") or (pkg_dir.rsplit("/", 1)[-1] if pkg_dir else ctx.root.name)),
            deps=dict(data.get("dependencies") or {}),
            dev_deps={**(data.get("devDependencies") or {}), **(data.get("peerDependencies") or {})},
            scripts=dict(data.get("scripts") or {}),
            main=data.get("main"),
            workspaces=list(ws),
        )
        deps.js_packages.append(pkg)
        for name in pkg.all_deps():
            _add(deps.js, name, Evidence(rel, line_of(text, f'"{name}"'), name))

    # -- technologies ---------------------------------------------------
    def _technologies(self, ctx: ScanContext, model: ArchitectureModel, deps: DependencyIndex) -> None:
        for dist, evs in deps.python.items():
            info = PYTHON_PACKAGES.get(dist)
            if info:
                model.add_technology(info[0], info[1], evs[:3])
        for name, evs in deps.js.items():
            info = JS_PACKAGES.get(name)
            if info:
                model.add_technology(info[0], info[1], evs[:3])
        counts = ctx.language_counts()
        model.languages = counts
        lang_names = {
            "python": "Python",
            "javascript": "JavaScript",
            "typescript": "TypeScript",
            "go": "Go",
            "rust": "Rust",
            "java": "Java",
            "ruby": "Ruby",
            "php": "PHP",
            "terraform": "Terraform",
        }
        for lang, count in counts.items():
            if lang in lang_names:
                sample = next(r for r, f in sorted(ctx.files.items()) if f.language == lang)
                model.add_technology(
                    lang_names[lang], "language", [Evidence(sample, None, None, f"{count} file(s)")]
                )


def _pyproject_fallback(text: str) -> Tuple[List[str], Dict[str, str]]:
    """Minimal TOML reading for Python < 3.11 without ``tomli``."""
    specs: List[str] = []
    scripts: Dict[str, str] = {}
    section = ""
    in_array = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("[") and not in_array:
            section = stripped.strip("[]").strip()
            continue
        if in_array:
            specs.extend(re.findall(r"['\"]([^'\"]+)['\"]", stripped))
            if "]" in stripped:
                in_array = False
            continue
        if section == "project" and re.match(r"dependencies\s*=", stripped):
            body = stripped.split("=", 1)[1]
            specs.extend(re.findall(r"['\"]([^'\"]+)['\"]", body))
            in_array = "[" in body and "]" not in body
        elif section == "project.optional-dependencies" or section == "dependency-groups":
            body = stripped.split("=", 1)[1] if "=" in stripped else stripped
            specs.extend(re.findall(r"['\"]([^'\"]+)['\"]", body))
            in_array = "[" in body and "]" not in body
        elif re.fullmatch(r"tool\.poetry\.(dev-)?dependencies|tool\.poetry\.group\.[^.]+\.dependencies", section):
            m = re.match(r"([A-Za-z0-9_.\-]+)\s*=", stripped)
            if m and m.group(1) != "python":
                specs.append(m.group(1))
        elif section in ("project.scripts", "tool.poetry.scripts"):
            m = re.match(r"['\"]?([A-Za-z0-9_.\-]+)['\"]?\s*=\s*['\"]([^'\"]+)['\"]", stripped)
            if m:
                scripts[m.group(1)] = m.group(2)
    return specs, scripts
