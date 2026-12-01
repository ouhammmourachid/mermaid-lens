"""Diagram generation: relevance, validity, determinism, size limits, verification styling."""

from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

from mermaid_lens.diagrams import generate_all
from mermaid_lens.diagrams.builder import ErBuilder, FlowBuilder, SeqBuilder, esc
from mermaid_lens.model import ArchitectureModel, Component, Evidence, Kind, Relation, Verification
from mermaid_lens.validation import errors, validate_script

from .conftest import FIXTURE_NAMES, FIXTURES

EXPECTED = {
    "django_celery": {
        "generated": {"architecture/system-context.mmd", "architecture/containers.mmd",
                      "architecture/backend-components.mmd", "architecture/infrastructure.mmd",
                      "data/database-erd.mmd", "data/data-flow.mmd", "dependencies/module-dependencies.mmd",
                      "workflows/authentication.mmd", "workflows/api-lifecycle.mmd", "workflows/background-jobs.mmd",
                      "workflows/payments.mmd"},
        "skipped": {"architecture/frontend-components.mmd"},
    },
    "nextjs_ts": {
        "generated": {"architecture/system-context.mmd", "architecture/frontend-components.mmd",
                      "data/database-erd.mmd", "workflows/authentication.mmd", "workflows/api-lifecycle.mmd",
                      "dependencies/module-dependencies.mmd"},
        "skipped": {"architecture/infrastructure.mmd", "workflows/background-jobs.mmd"},
    },
    "fastapi_pg": {
        "generated": {"architecture/backend-components.mmd", "data/database-erd.mmd", "workflows/authentication.mmd",
                      "workflows/api-lifecycle.mmd", "workflows/background-jobs.mmd",
                      "architecture/infrastructure.mmd"},
        "skipped": {"architecture/frontend-components.mmd"},
    },
    "docker_multiservice": {
        "generated": {"architecture/containers.mmd", "architecture/infrastructure.mmd",
                      "workflows/background-jobs.mmd", "workflows/api-lifecycle.mmd"},
        "skipped": {"data/database-erd.mmd", "architecture/frontend-components.mmd"},
    },
}


@pytest.mark.parametrize("fixture", FIXTURE_NAMES)
def test_relevant_diagrams_only(analyzed, fixture):
    results, skipped = generate_all(analyzed(fixture).model)
    paths = {d.path for d in results}
    assert EXPECTED[fixture]["generated"] <= paths, EXPECTED[fixture]["generated"] - paths
    skipped_paths = {s.path for s in skipped}
    assert EXPECTED[fixture]["skipped"] <= skipped_paths
    assert not (paths & skipped_paths)
    for s in skipped:
        assert len(s.reason) > 20  # a real explanation, not a placeholder


@pytest.mark.parametrize("fixture", FIXTURE_NAMES)
def test_all_generated_diagrams_are_valid_and_traceable(analyzed, fixture):
    results, _ = generate_all(analyzed(fixture).model)
    assert results
    for d in results:
        assert not errors(validate_script(d.script)), (d.path, [str(i) for i in validate_script(d.script)])
        assert d.sources, f"{d.path} has no source references"
        assert d.components
        assert d.verified + d.inferred > 0
        assert d.script.startswith("---\ntitle:")
        assert d.kind in ("flowchart", "erDiagram", "sequenceDiagram")


@pytest.mark.parametrize("fixture", FIXTURE_NAMES)
def test_no_duplicate_node_ids(analyzed, fixture):
    results, _ = generate_all(analyzed(fixture).model)
    for d in results:
        if d.kind != "flowchart":
            continue
        ids = re.findall(r"^\s*([A-Za-z0-9_]+)\s*(?:\[|\(|\{)", d.script, re.M)
        dupes = {i for i in ids if ids.count(i) > 1}
        assert not dupes, (d.path, dupes)


def test_deterministic_across_hash_seeds():
    code = (
        "import sys; from mermaid_lens.analyzer import analyze_project; from mermaid_lens.diagrams import generate_all;"
        "r=analyze_project(sys.argv[1]); res,_=generate_all(r.model);"
        "print('\\n'.join(d.path+'\\n'+d.script for d in res))"
    )
    outputs = []
    for seed in ("1", "2"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run([sys.executable, "-c", code, str(FIXTURES / "django_celery")], env=env,
                             capture_output=True, text=True, check=True).stdout
        outputs.append(out)
    assert outputs[0] == outputs[1]


def test_erd_content(analyzed):
    results, _ = generate_all(analyzed("django_celery").model)
    erd = next(d for d in results if d.path == "data/database-erd.mmd").script
    assert "erDiagram" in erd
    assert 'User||--o{Order : "customer"' in erd
    assert 'Order||--o|Payment : "order"' in erd
    assert "TimeStampedModel" not in erd


def test_inferred_facts_are_styled_differently(analyzed):
    results, _ = generate_all(analyzed("nextjs_ts").model)
    fe = next(d for d in results if d.path == "architecture/frontend-components.mmd").script
    assert re.search(r"dashboard -\.->\|\"fetch\"\|", fe), fe  # fetch() link is inferred -> dotted
    auth = next(d for d in results if d.path == "workflows/authentication.mmd").script
    assert "(inferred)" in auth or "-->>" in auth


def test_api_lifecycle_uses_traced_route(analyzed):
    results, _ = generate_all(analyzed("django_celery").model)
    life = next(d for d in results if d.path == "workflows/api-lifecycle.mmd")
    assert "POST /api/orders/checkout/" in life.title or "checkout" in life.script
    assert "enqueue charge_payment" in life.script
    assert "place_order()" in life.script


def test_background_jobs_shows_retry_policy(analyzed):
    results, _ = generate_all(analyzed("django_celery").model)
    jobs = next(d for d in results if d.path == "workflows/background-jobs.mmd").script
    assert "loop retry on failure" in jobs and "max_retries=5" in jobs
    assert "Celery beat scheduler" in jobs


def _big_model(n: int) -> ArchitectureModel:
    m = ArchitectureModel("big")
    for i in range(n):
        top = f"pkg{i % 4}"
        m.add_component(Component(f"mod:py:{top}/m{i}", f"{top}/m{i}/", Kind.MODULE,
                                  evidence=[Evidence(f"{top}/m{i}/a.py")],
                                  attrs={"path": f"{top}/m{i}", "language": "python", "files": [f"{top}/m{i}/a.py"],
                                         "roles": {"Core": [f"{top}/m{i}/a.py"], "Models": [f"{top}/m{i}/models.py"]}}))
    for i in range(n - 1):
        m.add_relation(Relation(f"mod:py:pkg{i % 4}/m{i}", f"mod:py:pkg{(i + 1) % 4}/m{i + 1}", "imports",
                                evidence=[Evidence(f"pkg{i % 4}/m{i}/a.py", 1)]))
    for i in range(n - 4):  # imports inside the same top-level package
        m.add_relation(Relation(f"mod:py:pkg{i % 4}/m{i}", f"mod:py:pkg{i % 4}/m{i + 4}", "imports",
                                evidence=[Evidence(f"pkg{i % 4}/m{i}/a.py", 2)]))
    return m


def test_large_projects_are_split_not_truncated():
    results, _ = generate_all(_big_model(60), only=["module-dependencies", "backend-components"])
    paths = {d.path for d in results}
    assert "dependencies/module-dependencies.mmd" in paths
    assert {"dependencies/pkg0.mmd", "dependencies/pkg1.mmd"} <= paths
    assert any(p.startswith("architecture/backend/") for p in paths)
    for d in results:
        assert not errors(validate_script(d.script))
        nodes = re.findall(r"^\s*[a-z0-9_]+\[", d.script, re.M)
        assert len(nodes) <= 40


def test_flow_builder_escapes_and_budgets():
    fb = FlowBuilder('Title: "x"', max_nodes=3)
    fb.node("a", 'say "hi" <b>')
    fb.node("b", "end")
    fb.node("c", "c")
    assert fb.node("d", "d") is None and fb.truncated
    fb.edge("a", "b", "x")
    fb.edge("a", "b", "y")
    script = fb.build().script
    assert "#quot;hi#quot;" in script and "#lt;b#gt;" in script
    assert '|"x, y"|' in script
    assert not errors(validate_script(script))
    assert esc("a" * 100).endswith("…")


def test_sequence_and_er_builders():
    s = SeqBuilder("t")
    s.participant("a", "Client; #1")
    s.participant("b", "API: v2")
    s.add(s.msg("a", "b", "GET /x: y; z"), s.msg("b", "a", "ok", reply=True))
    s.loop("retry", [s.msg("b", "b", "again", Verification.INFERRED)])
    script = s.build().script
    assert "(inferred)" in script and ";" not in script.split("sequenceDiagram", 1)[1]
    assert not errors(validate_script(script))
    er = ErBuilder("e")
    er.entity("a", "Order", [{"name": "id", "type": "int", "pk": True}])
    er.entity("b", "Order", [])  # duplicate display names get unique identifiers
    assert er.link("a", "b", "many-to-one", "x")
    script = er.build().script
    assert "Order_2" in script and not errors(validate_script(script))
