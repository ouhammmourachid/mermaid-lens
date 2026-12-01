"""CLI behaviour and Claude Code skill installation."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from mermaid_lens.cli import main
from mermaid_lens.skill import SKILL_NAME, install_skill, skill_source

SRC = Path(__file__).resolve().parents[1] / "src"


def test_init_text_output(make_project, capsys):
    project = make_project("django_celery")
    assert main(["init", str(project), "--renderer", "none"]) == 0
    out = capsys.readouterr().out
    assert "Wrote" in out and "workflows/background-jobs.mmd" in out and "skip" in out
    expected = ["index.md", "manifest.json", "config.json", "architecture/system-context.mmd",
                "architecture/containers.mmd", "architecture/backend-components.mmd",
                "architecture/infrastructure.mmd", "data/database-erd.mmd", "data/data-flow.mmd",
                "workflows/authentication.mmd", "workflows/api-lifecycle.mmd", "workflows/background-jobs.mmd",
                "dependencies/module-dependencies.mmd", "reports/generation-report.md",
                "reports/architecture-drift.md"]
    for rel in expected:
        assert (project / ".mermaid" / rel).is_file(), rel
    index = (project / ".mermaid/index.md").read_text()
    assert len(index) < 9000 and "## Diagrams" in index and "Not generated" in index
    report = (project / ".mermaid/reports/generation-report.md").read_text()
    assert "frontend-components" in report and "## Extractors" in report


def test_init_json_and_dry_run(make_project, capsys):
    project = make_project("nextjs_ts")
    assert main(["init", str(project), "--dry-run", "--json", "--renderer", "none"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["diagrams"] and not (project / ".mermaid").exists()
    assert main(["init", str(project), "--json", "--renderer", "none"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {d["path"] for d in data["diagrams"]} >= {"architecture/frontend-components.mmd"}
    assert all(d["valid"] for d in data["diagrams"])


def test_manifest_contents(make_project):
    project = make_project("django_celery")
    main(["init", str(project), "--renderer", "none"])
    m = json.loads((project / ".mermaid/manifest.json").read_text())
    assert m["schema_version"] == 1 and m["generator"]["mermaid_py"]
    assert m["project"]["analyzed_at"] and "git_revision" in m["project"]
    tasks = m["files"]["apps/payments/tasks.py"]
    assert tasks["module"] == "mod:py:apps/payments"
    assert "task:apps.payments.tasks.charge_payment" in tasks["components"]
    assert "workflows/background-jobs.mmd" in tasks["diagrams"]
    mod = m["modules"]["mod:py:apps/payments"]
    assert "mod:py:apps/orders" in mod["depends_on"] and mod["diagrams"]
    for c in m["components"]:
        assert c["verification"] in ("VERIFIED", "INFERRED", "UNKNOWN") and 0 <= c["confidence"] <= 1
    for d in m["diagrams"]:
        assert d["sources"] and d["sha256"] and d["valid"]
        assert d["path"] in m["generated_files"]


def test_validate_and_analyze_commands(make_project, capsys):
    project = make_project("fastapi_pg")
    assert main(["validate", str(project)]) == 2  # not initialised
    assert "mermaid-py init" in capsys.readouterr().err
    main(["init", str(project), "--renderer", "none"])
    capsys.readouterr()
    assert main(["validate", str(project)]) == 0
    assert "diagram(s) valid" in capsys.readouterr().out
    (project / ".mermaid/data/database-erd.mmd").write_text("erDiagram\n  A {\n")
    assert main(["validate", str(project), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["valid"] is False and data["files"]["data/database-erd.mmd"]
    assert main(["analyze", str(project)]) == 0
    assert "FastAPI" in capsys.readouterr().out


def test_errors_are_friendly(tmp_path, capsys):
    assert main(["init", str(tmp_path / "missing")]) == 2
    assert "does not exist" in capsys.readouterr().err
    assert main(["context", "x", str(tmp_path)]) == 2
    assert "mermaid-py init" in capsys.readouterr().err
    assert main(["status", str(tmp_path)]) == 0
    assert "No architecture documentation" in capsys.readouterr().out
    assert main([]) == 2


def test_json_output_is_not_polluted_by_mermaid_py_import(make_project):
    project = make_project("django_celery")
    proc = subprocess.run([sys.executable, "-m", "mermaid_lens", "init", str(project), "--json", "--renderer", "none"],
                          capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(SRC)})
    assert proc.returncode == 0, proc.stderr
    json.loads(proc.stdout)


# --------------------------------------------------------------------------- skill


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "SKILL.md must start with YAML front matter"
    return yaml.safe_load(m.group(1))


def test_skill_structure():
    src = skill_source()
    meta = _frontmatter(src / "SKILL.md")
    assert meta["name"] == SKILL_NAME
    assert 50 < len(meta["description"]) <= 1024
    assert "init" in meta["argument-hint"] and "explain" in meta["argument-hint"]
    body = (src / "SKILL.md").read_text()
    assert "$ARGUMENTS" in body
    for ref in ("architecture-perspectives.md", "source-analysis.md", "context-retrieval.md", "diagram-generation.md"):
        assert (src / "references" / ref).is_file() and f"references/{ref}" in body
    for script in ("analyze_project.py", "build_manifest.py", "validate.py", "render.py", "check_drift.py",
                   "get_context.py"):
        assert (src / "scripts" / script).is_file()
    assert json.loads((src / "templates/manifest.json").read_text())["schema_version"] == 1
    hooks = json.loads((src / "templates/hooks.example.json").read_text())
    assert set(hooks["hooks"]) == {"SessionStart", "PostToolUse"}
    assert len(body.splitlines()) < 80  # concise; details live in references/


def test_install_skill_project_and_global(tmp_path, monkeypatch, capsys):
    project = tmp_path / "proj"
    project.mkdir()
    assert main(["install-skill", "--project", str(project)]) == 0
    installed = project / ".claude/skills/project-architecture"
    assert (installed / "SKILL.md").is_file() and (installed / "scripts/get_context.py").is_file()
    assert main(["install-skill", "--project", str(project)]) == 1  # exists -> needs --force
    assert "--force" in capsys.readouterr().err
    assert main(["install-skill", "--project", str(project), "--force"]) == 0
    other = tmp_path / "skills" / "project-architecture"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("---\nname: something-else\n---\n")
    with pytest.raises(Exception, match="not a project-architecture skill"):
        install_skill(dest=tmp_path / "skills", force=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert main(["install-skill"]) == 0
    assert (tmp_path / "home/.claude/skills/project-architecture/SKILL.md").is_file()


def test_installed_skill_scripts_run(make_project, tmp_path):
    project = make_project("django_celery")
    dest = install_skill(dest=tmp_path / "skills")
    env = {**os.environ, "PYTHONPATH": str(SRC)}

    def run(script: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(dest / "scripts" / script), *args], capture_output=True,
                              text=True, env=env, cwd=project)

    first = run("build_manifest.py", ".", "--renderer", "none")
    assert first.returncode == 0, first.stderr
    assert "Wrote" in first.stdout  # init on first run
    second = run("build_manifest.py", ".", "--renderer", "none")
    assert "up to date" in second.stdout  # update afterwards
    ctx = run("get_context.py", "payment retry")
    assert ctx.returncode == 0 and "apps/payments/tasks.py" in ctx.stdout
    assert run("check_drift.py", "--check").returncode == 0
    assert run("validate.py").returncode == 0
    assert "Django" in run("analyze_project.py").stdout
    assert run("render.py", ".", "--renderer", "none").returncode in (0, 1)
