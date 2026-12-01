"""Technology detection, manifests, scanning and module extraction."""

from __future__ import annotations

from pathlib import Path

import pytest

from mermaid_lens.analyzer import analyze_project
from mermaid_lens.extractors.manifests import _pyproject_fallback
from mermaid_lens.grouping import assign_groups, role_of
from mermaid_lens.model import Kind, Verification
from mermaid_lens.scanner import ScanContext, is_relevant, strip_json_comments

from .conftest import git


def techs(result):
    return {t.name: t for t in result.model.technologies.values()}


@pytest.mark.parametrize(
    "fixture, expected",
    [
        ("django_celery", {"Django", "Django REST Framework", "Celery", "PostgreSQL", "Redis", "Docker",
                           "Docker Compose", "GitHub Actions", "pytest", "Python", "JWT"}),
        ("nextjs_ts", {"Next.js", "React", "TypeScript", "Prisma", "PostgreSQL", "NextAuth.js", "Jest"}),
        ("fastapi_pg", {"FastAPI", "SQLAlchemy", "PostgreSQL", "Alembic", "JWT", "Docker", "Uvicorn", "pytest"}),
        ("docker_multiservice", {"Express", "BullMQ", "PostgreSQL", "Redis", "nginx", "Docker Compose", "AWS",
                                 "Terraform", "GitLab CI", "Vitest", "JavaScript", "Python"}),
    ],
)
def test_technology_detection(analyzed, fixture, expected):
    found = techs(analyzed(fixture))
    missing = expected - set(found)
    assert not missing, f"missing technologies: {missing}"
    for name in expected:
        assert found[name].evidence, f"{name} has no evidence"


def test_no_false_frameworks(analyzed):
    assert "Django" not in techs(analyzed("fastapi_pg"))
    assert "FastAPI" not in techs(analyzed("django_celery"))
    assert "Next.js" not in techs(analyzed("docker_multiservice"))
    assert "Celery" not in techs(analyzed("nextjs_ts"))


def test_all_extractors_succeed(analyzed):
    for name in ("django_celery", "nextjs_ts", "fastapi_pg", "docker_multiservice"):
        status = analyzed(name).extractor_status
        assert not [k for k, v in status.items() if v.startswith("error")], status


def test_python_modules_and_imports(analyzed):
    model = analyzed("django_celery").model
    modules = {c.id for c in model.of_kind(Kind.MODULE)}
    assert {"mod:py:apps/orders", "mod:py:apps/payments", "mod:py:apps/accounts", "mod:py:config"} <= modules
    assert "mod:py:apps" not in modules  # empty package __init__ does not create a module
    imports = {(r.source, r.target) for r in model.relations.values() if r.kind == "imports"}
    assert ("mod:py:apps/orders", "mod:py:apps/payments") in imports
    # `from celery import shared_task` must not resolve to the project's config/celery.py
    assert ("mod:py:apps/payments", "mod:py:config") not in imports
    assert ("mod:py:apps/notifications", "mod:py:config") not in imports
    imp = model.relations[("mod:py:apps/orders", "mod:py:apps/payments", "imports")]
    assert imp.verification == Verification.VERIFIED
    assert imp.evidence[0].file == "apps/orders/services.py" and imp.evidence[0].line


def test_entry_points_and_tests(analyzed):
    model = analyzed("django_celery").model
    assert model.get("entry:manage.py") and model.get("entry:config/wsgi.py")
    tests = model.get("tests:python")
    assert tests is not None and "tests/test_orders.py" in tests.attrs["files"]
    fa = analyzed("fastapi_pg").model
    assert fa.get("entry:script:inventory-admin").attrs["target"] == "app.cli:main"


def test_integrations_have_import_evidence(analyzed):
    model = analyzed("django_celery").model
    stripe = model.get("ext:stripe")
    assert stripe is not None and stripe.verification == Verification.VERIFIED
    assert any(e.file.startswith("apps/payments/") for e in stripe.evidence)
    fa = analyzed("fastapi_pg").model
    assert fa.get("ext:aws-s3") is not None
    assert fa.get("ext:hooks-example-com") is not None


def test_unsupported_project_is_graceful(tmp_path: Path):
    (tmp_path / "main.go").write_text("package main\nfunc main() {}\n")
    (tmp_path / "README.md").write_text("# hi\n")
    result = analyze_project(tmp_path)
    cats = {u.category for u in result.model.unknowns}
    assert "languages" in cats
    assert not result.model.of_kind(Kind.APP)


def test_empty_project(tmp_path: Path):
    result = analyze_project(tmp_path)
    assert result.model.components == {}


def test_missing_project_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        analyze_project(tmp_path / "nope")


def test_scanner_respects_gitignore_and_excludes(tmp_path: Path):
    (tmp_path / "node_modules" / "x").mkdir(parents=True)
    (tmp_path / "node_modules" / "x" / "index.js").write_text("module.exports = 1;\n")
    (tmp_path / "app.py").write_text("print(1)\n")
    (tmp_path / "secret_dir").mkdir()
    (tmp_path / "secret_dir" / "gen.py").write_text("x = 1\n")
    (tmp_path / ".gitignore").write_text("secret_dir/\n")
    ctx = ScanContext.scan(tmp_path)
    assert "app.py" in ctx.files and "node_modules/x/index.js" not in ctx.files
    git(tmp_path, "init", "-q")
    ctx = ScanContext.scan(tmp_path)
    assert ctx.git and "secret_dir/gen.py" not in ctx.files and "app.py" in ctx.files
    ctx = ScanContext.scan(tmp_path, exclude_globs=["app.py"])
    assert "app.py" not in ctx.files


def test_pyproject_fallback_parser():
    text = """
[project]
dependencies = [
  "fastapi>=0.1",
  "sqlalchemy[asyncio]>=2",
]
[project.scripts]
tool = "pkg.cli:main"
[tool.poetry.dependencies]
python = "^3.11"
django = "^5"
"""
    specs, scripts = _pyproject_fallback(text)
    assert {"fastapi>=0.1", "sqlalchemy[asyncio]>=2", "django"} <= set(specs)
    assert "python" not in specs
    assert scripts == {"tool": "pkg.cli:main"}


def test_strip_json_comments_keeps_strings():
    text = '{"url": "http://x//y", /* c */ "a": [1,2,], // tail\n}'
    import json

    assert json.loads(strip_json_comments(text)) == {"url": "http://x//y", "a": [1, 2]}


def test_grouping_is_adaptive():
    files = ["manage.py", "apps/orders/models.py", "apps/orders/views.py", "apps/payments/tasks.py",
             "config/settings.py", "src/pkg/a.py", "src/pkg/b.py"]
    groups = assign_groups(files)
    assert groups["apps/orders/models.py"] == "apps/orders"
    assert groups["apps/payments/tasks.py"] == "apps/payments"
    assert groups["config/settings.py"] == "config"
    assert groups["src/pkg/a.py"] == "src/pkg"  # pass-through src/ collapsed
    assert groups["manage.py"] == ""


def test_role_of():
    assert role_of("apps/orders/views.py") == "API"
    assert role_of("app/api/routes/users.py") == "API"
    assert role_of("apps/payments/tasks.py") == "Tasks"
    assert role_of("app/models/user.py") == "Models"
    assert role_of("lib/utils.py") == "Core"


def test_is_relevant():
    assert is_relevant("apps/x.py") and is_relevant("docker-compose.yml") and is_relevant("infra/main.tf")
    assert is_relevant(".github/workflows/ci.yml") and is_relevant("api/Dockerfile")
    assert not is_relevant("README.md") and not is_relevant(".mermaid/index.md")
