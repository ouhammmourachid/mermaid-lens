"""Git change detection, incremental regeneration, drift reports, stale references and file safety."""

from __future__ import annotations

import json
from pathlib import Path

from mermaid_lens.cli import main
from mermaid_lens.generator import init_docs
from mermaid_lens.manifest import load_manifest
from mermaid_lens.status import detect_changes, project_status
from mermaid_lens.updater import update_docs

from .conftest import git


def snapshot(project: Path) -> dict:
    base = project / ".mermaid"
    return {p.relative_to(base).as_posix(): (p.stat().st_mtime_ns, p.read_bytes())
            for p in base.rglob("*.mmd")}


def initialised_repo(make_project, name: str = "django_celery") -> Path:
    project = make_project(name, use_git=True)
    init_docs(project, renderer="none")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "architecture docs")
    return project


def test_no_changes_is_a_no_op(make_project):
    project = initialised_repo(make_project)
    before = snapshot(project)
    report = update_docs(project, renderer="none")
    assert report.drift["up_to_date"] is True
    assert snapshot(project) == before
    assert project_status(project)["fresh"]


def test_git_change_detection_kinds(make_project):
    project = initialised_repo(make_project)
    manifest = load_manifest(project)
    (project / "apps/orders/services.py").write_text("# changed\n")  # unstaged
    (project / "apps/payments/refunds.py").write_text("def refund():\n    pass\n")  # untracked
    git(project, "mv", "apps/accounts/serializers.py", "apps/accounts/schemas.py")  # staged rename
    git(project, "rm", "-q", "apps/payments/views.py")
    (project / "README.md").write_text("docs only\n")  # irrelevant to architecture
    ch = detect_changes(project, manifest)
    assert ch.method == "git"
    assert "apps/orders/services.py" in ch.modified
    assert "apps/payments/refunds.py" in ch.added
    assert ch.renamed == {"apps/accounts/serializers.py": "apps/accounts/schemas.py"}
    assert "apps/payments/views.py" in ch.deleted
    assert "README.md" not in ch.paths
    # committed changes are detected as well
    git(project, "add", "-A")
    git(project, "commit", "-qm", "more")
    assert "apps/payments/refunds.py" in detect_changes(project, manifest).added


def test_incremental_update_only_rewrites_affected(make_project):
    project = initialised_repo(make_project)
    before = snapshot(project)
    with open(project / "apps/payments/models.py", "a") as fh:
        fh.write("\n\nclass Refund(models.Model):\n"
                 "    payment = models.ForeignKey(Payment, on_delete=models.CASCADE)\n"
                 "    amount_cents = models.PositiveIntegerField()\n")
    status = project_status(project)
    assert not status["fresh"]
    assert "data/database-erd.mmd" in status["stale_diagrams"]
    assert status["affected_modules"] == ["mod:py:apps/payments"]

    report = update_docs(project, renderer="none")
    drift = report.drift
    assert drift["method"] == "git"
    assert "model:payments.Refund" in drift["components"]["added"]
    assert "model:payments.Refund --foreign_key--> model:payments.Payment" in drift["relations"]["added"]
    assert "data/database-erd.mmd" in drift["changed_diagrams"]
    after = snapshot(project)
    changed = {p for p in after if after[p] != before.get(p)}
    assert "data/database-erd.mmd" in changed
    # diagrams that do not involve the payments models stay byte-identical (and are not rewritten)
    for untouched in ("architecture/infrastructure.mmd", "workflows/authentication.mmd"):
        assert after[untouched] == before[untouched]
    assert changed <= set(drift["changed_diagrams"]) | set(drift["added_diagrams"])
    text = (project / ".mermaid/reports/architecture-drift.md").read_text()
    assert "model:payments.Refund" in text and "apps/payments/models.py" in text
    assert "Refund" in (project / ".mermaid/data/database-erd.mmd").read_text()
    assert project_status(project)["fresh"]


def test_deleted_and_renamed_files_drop_stale_references(make_project):
    project = initialised_repo(make_project)
    assert "apps/payments/views.py" in load_manifest(project)["files"]
    git(project, "rm", "-q", "apps/payments/views.py")
    (project / "apps/payments/urls.py").write_text("urlpatterns = []\n")
    git(project, "mv", "apps/notifications/tasks.py", "apps/notifications/jobs.py")
    status = project_status(project)
    assert "apps/payments/views.py" in status["stale_references"]
    report = update_docs(project, renderer="none")
    manifest = load_manifest(project)
    assert "apps/payments/views.py" not in manifest["files"]
    assert "apps/notifications/tasks.py" not in manifest["files"]
    assert "apps/notifications/jobs.py" in manifest["files"]
    assert all("apps/payments/views.py" not in d["sources"] for d in manifest["diagrams"])
    assert "route:django:/api/payments/webhooks/stripe/" in report.drift["components"]["removed"]
    assert "apps/payments/views.py" in report.drift["stale_references"]
    # payments no longer has an HTTP entry point -> its domain workflow is obsolete and removed
    assert "workflows/payments.mmd" in report.drift["removed_diagrams"]
    assert not (project / ".mermaid/workflows/payments.mmd").exists()
    assert project_status(project)["fresh"]


def test_hash_fallback_without_git(make_project):
    project = make_project("fastapi_pg")
    init_docs(project, renderer="none")
    assert project_status(project)["fresh"]
    assert project_status(project)["detection"] == "hash"
    (project / "app/models/item.py").write_text((project / "app/models/item.py").read_text()
                                                .replace("delta: Mapped[int]", "delta: Mapped[int]\n    note: Mapped[str]"))
    (project / "app/api/routes/reports.py").write_text("from fastapi import APIRouter\nrouter = APIRouter()\n")
    st = project_status(project)
    assert st["changes"]["modified"] == ["app/models/item.py"]
    assert st["changes"]["added"] == ["app/api/routes/reports.py"]
    report = update_docs(project, renderer="none")
    assert report.drift["method"] == "hash"
    assert "data/database-erd.mmd" in report.drift["changed_diagrams"]
    assert project_status(project)["fresh"]


def test_user_files_and_hand_edits_are_preserved(make_project):
    project = make_project("django_celery")
    base = project / ".mermaid"
    (base / "notes").mkdir(parents=True)
    (base / "notes" / "mine.md").write_text("my notes")
    (base / "architecture").mkdir()
    (base / "architecture" / "containers.mmd").write_text("flowchart LR\n  mine --> yours\n")  # not ours
    report = init_docs(project, renderer="none")
    assert "architecture/containers.mmd" in report.write_log["skipped_user_file"]
    assert (base / "architecture/containers.mmd").read_text().startswith("flowchart LR\n  mine")
    assert (base / "notes/mine.md").read_text() == "my notes"
    # hand-edit a generated diagram, then regenerate: it is kept
    erd = base / "data/database-erd.mmd"
    erd.write_text(erd.read_text() + "%% my edit\n")
    report = update_docs(project, renderer="none", full=True)
    assert "data/database-erd.mmd" in report.write_log.get("skipped_modified", [])
    assert erd.read_text().endswith("%% my edit\n")
    assert "data/database-erd.mmd" in project_status(project)["modified_generated_files"]
    # --force overwrites both
    init_docs(project, renderer="none", force=True)
    assert not erd.read_text().endswith("%% my edit\n")
    assert "mine --> yours" not in (base / "architecture/containers.mmd").read_text()
    assert (base / "notes/mine.md").read_text() == "my notes"  # never touched, even with --force


def test_config_json_is_created_once_and_respected(make_project):
    project = make_project("django_celery")
    init_docs(project, renderer="none")
    cfg = project / ".mermaid/config.json"
    data = json.loads(cfg.read_text())
    data["exclude"] = ["apps/notifications/*"]
    cfg.write_text(json.dumps(data))
    update_docs(project, renderer="none", full=True)
    assert json.loads(cfg.read_text())["exclude"] == ["apps/notifications/*"]
    manifest = load_manifest(project)
    assert "task:apps.notifications.tasks.send_receipt_email" not in {c["id"] for c in manifest["components"]}


def test_status_check_exit_codes(make_project, capsys):
    project = initialised_repo(make_project)
    assert main(["status", str(project), "--check"]) == 0
    (project / "apps/orders/models.py").write_text("# gone\n")
    assert main(["status", str(project), "--check"]) == 1
    capsys.readouterr()
    assert main(["status", str(project), "--brief"]) == 0
    assert "may be stale" in capsys.readouterr().out
    assert main(["update", str(project), "--renderer", "none"]) == 0
    capsys.readouterr()
    assert main(["status", str(project), "--brief", "--quiet-if-fresh"]) == 0
    assert capsys.readouterr().out == ""
