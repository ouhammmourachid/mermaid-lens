"""Context retrieval engine."""

from __future__ import annotations

import json

import pytest

from mermaid_lens.cli import main
from mermaid_lens.context import ContextError, get_context, stem, tokenize
from mermaid_lens.generator import init_docs


@pytest.fixture
def django_docs(make_project):
    project = make_project("django_celery")
    init_docs(project, renderer="none")
    return project


def test_payment_retry(django_docs):
    pkg = get_context("payment retry", django_docs)
    diagrams = [d["path"] for d in pkg.diagrams]
    assert "workflows/background-jobs.mmd" in diagrams[:3] or "workflows/payments.mmd" in diagrams[:2]
    files = [s["file"] for s in pkg.sources]
    assert files[0] == "apps/payments/tasks.py"
    assert "apps/payments/models.py" in files[:4]
    assert any("charge_payment" in s["why"] for s in pkg.sources)
    assert any(d["title"].startswith("1. Use Celery for payment retries") for d in pkg.decisions)
    deps = {d["module"] for d in pkg.dependencies}
    assert {"apps/orders/", "apps/notifications/"} & deps
    assert any("retry_failed_payments enqueues charge_payment" in f["fact"] for f in pkg.facts)
    assert all(f["verification"] in ("VERIFIED", "INFERRED") for f in pkg.facts)
    assert pkg.fresh
    assert "Relevant architecture:" in pkg.text and "Relevant source:" in pkg.text
    assert "Related dependencies:" in pkg.text


@pytest.mark.parametrize("topic, expected_file", [
    ("user login", "config/settings.py"),
    ("Order model", "apps/orders/models.py"),
    ("checkout endpoint", "apps/orders/urls.py"),
    ("email receipt", "apps/notifications/tasks.py"),
])
def test_topics(django_docs, topic, expected_file):
    files = [s["file"] for s in get_context(topic, django_docs).sources]
    assert expected_file in files[:4], files


def test_levels(django_docs):
    l1 = get_context("payments", django_docs, level=1)
    assert l1.index and "Architecture index" in l1.text and "Best matches" in l1.text
    l2 = get_context("payments", django_docs, level=2, max_chars=12000)
    assert l2.diagram_source and "```mermaid" in l2.text
    l3 = get_context("charge payment", django_docs, level=3, max_chars=12000)
    assert l3.excerpts and "@shared_task" in l3.text
    assert len(l1.text) < 12000


def test_budget_and_tokens(django_docs):
    pkg = get_context("payment retry", django_docs, max_chars=700)
    assert len(pkg.text) <= 760 and pkg.truncated
    assert pkg.token_estimate == -(-len(pkg.text) // 4)
    data = pkg.to_dict()
    assert "not actual Claude token usage" in data["estimated_tokens_note"]


def test_staleness_is_flagged(django_docs):
    (django_docs / "apps/payments/tasks.py").write_text("# rewritten\n")
    pkg = get_context("payment retry", django_docs)
    assert not pkg.fresh and "apps/payments/tasks.py (modified since analysis)" in pkg.stale_files
    assert "STALE" in pkg.text and "WARNING" in pkg.text


def test_no_match(django_docs):
    pkg = get_context("quantum blockchain", django_docs)
    assert not pkg.components and "No architecture components match" in pkg.text


def test_not_initialized(tmp_path):
    with pytest.raises(ContextError, match="mermaid-py init"):
        get_context("x", tmp_path)


def test_cli_json_and_tokens(django_docs, capsys):
    assert main(["context", "payment retry", str(django_docs), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {"diagrams", "sources", "dependencies", "facts", "decisions", "estimated_tokens", "text"} <= set(data)
    assert main(["context", "payment retry", str(django_docs), "--tokens"]) == 0
    assert "rough estimate" in capsys.readouterr().out


def test_context_on_other_stacks(make_project):
    nxt = make_project("nextjs_ts")
    init_docs(nxt, renderer="none")
    files = [s["file"] for s in get_context("product reviews", nxt).sources]
    assert "prisma/schema.prisma" in files[:3]
    fa = make_project("fastapi_pg")
    init_docs(fa, renderer="none")
    pkg = get_context("authentication token", fa)
    assert "workflows/authentication.mmd" in [d["path"] for d in pkg.diagrams]
    assert "app/core/security.py" in [s["file"] for s in pkg.sources][:3]


def test_tokenizer():
    assert stem("retries") == "retry" and stem("payments") == "payment"
    assert tokenize("chargePayment retry_failed") == ["charge", "payment", "retry", "fail"]
