from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Dict

import pytest

from mermaid_lens.analyzer import AnalysisResult, analyze_project

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE_NAMES = ["django_celery", "nextjs_ts", "fastapi_pg", "docker_multiservice"]

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def pytest_collection_modifyitems(config, items):
    if os.environ.get("MERMAID_LENS_NETWORK_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="network test; set MERMAID_LENS_NETWORK_TESTS=1 to run (uses mermaid.ink)")
    for item in items:
        if "network" in item.keywords:
            item.add_marker(skip)


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, **GIT_ENV, "HOME": str(cwd)}
    proc = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True)
    return proc.stdout


@pytest.fixture
def make_project(tmp_path: Path) -> Callable[..., Path]:
    """Copy a fixture into a temp dir; optionally turn it into a git repo with one commit."""

    def _make(name: str, use_git: bool = False) -> Path:
        dest = tmp_path / name
        shutil.copytree(FIXTURES / name, dest)
        if use_git:
            if shutil.which("git") is None:
                pytest.skip("git not available")
            git(dest, "init", "-q")
            git(dest, "add", "-A")
            git(dest, "commit", "-qm", "initial")
        return dest

    return _make


_CACHE: Dict[str, AnalysisResult] = {}


@pytest.fixture(scope="session")
def analyzed() -> Callable[[str], AnalysisResult]:
    """Read-only analysis results of the fixtures (cached for the session)."""

    def _get(name: str) -> AnalysisResult:
        if name not in _CACHE:
            _CACHE[name] = analyze_project(FIXTURES / name)
        return _CACHE[name]

    return _get


def rel(model, kind: str, source: str, target: str):
    return model.relations.get((source, target, kind))
