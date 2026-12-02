"""Design store, index, context retrieval and status."""

from __future__ import annotations

import json
import os
import time

import pytest

from mermaid_lens.context import ContextError, get_context
from mermaid_lens.design import index_is_current, parse_diagram, scan, write_index
from mermaid_lens.rendering import InkRenderer
from mermaid_lens.status import project_status, stale_diagrams
from mermaid_lens.validation import errors, validate_script

from .conftest import EXAMPLE, git


def test_reference_design_is_valid():
    design = scan(EXAMPLE)
    assert len(design.diagrams) == 9
    for d in design.diagrams:
        assert d.valid, (d.path, d.errors)
        assert d.summary and d.tags and d.code and d.updated, d.path
        assert not [i for i in d.issues if i.startswith("missing")], (d.path, d.issues)
    assert {d.type for d in design.diagrams} >= {"c4-context", "c4-container", "c4-component", "user-journey",
                                                  "flowchart", "state", "sequence", "erd"}
    assert [f.slug for f in design.features] == ["cod-fee"]
    assert design.features[0].proposals == ["flows/checkout-validation.mmd"]


def test_metadata_parsing():
    d = scan(EXAMPLE).get("states/order.mmd")
    assert d.title == "Order lifecycle" and d.type == "state"
    assert "cancel" in d.tags and d.code == ["src/lib/customer-orders.ts"]
    assert {"Pending", "Confirmed", "Shipped"} <= set(d.labels)
    j = scan(EXAMPLE).get("journeys/checkout.mmd")
    assert "Choose cash on delivery" in j.labels and "Checkout" in j.labels


def test_type_mismatch_is_reported():
    d = parse_diagram("%% @type: state\n%% @summary: s\n%% @tags: t\nflowchart LR\n  a --> b\n", "x.mmd")
    assert any("does not match" in i for i in d.issues)


def test_index_and_manifest(acme):
    design = write_index(acme)
    index = (acme / ".mermaid/index.md").read_text()
    assert "## User journey" in index and "[Checkout journey](journeys/checkout.mmd)" in index
    assert "## Features in design" in index and "cod-fee" in index
    manifest = json.loads((acme / ".mermaid/manifest.json").read_text())
    assert manifest["schema_version"] == 2 and len(manifest["diagrams"]) == 9
    assert index_is_current(scan(acme))
    (acme / ".mermaid/states/order.mmd").write_text(
        (acme / ".mermaid/states/order.mmd").read_text().replace("Returned", "Refused"))
    assert not index_is_current(scan(acme))
    assert design.diagrams


@pytest.mark.parametrize("topic, expected", [
    ("add a cash on delivery fee to the checkout total", {"flows/checkout-validation.mmd", "journeys/checkout.mmd"}),
    ("order status cancel", {"states/order.mmd"}),
    ("login session", {"sequences/login.mmd"}),
    ("data model products", {"data/erd.mmd"}),
    ("what external systems do we use", {"c4/context.mmd"}),
])
def test_context_finds_relevant_diagrams(acme, topic, expected):
    pkg = get_context(topic, acme)
    top = {d["path"] for d in pkg.diagrams[:3]}
    assert expected & top, (topic, [d["path"] for d in pkg.diagrams])


def test_context_package_contents(acme):
    pkg = get_context("cash on delivery fee checkout", acme)
    assert "## Overview" in pkg.text and "Acme Wear" in pkg.text
    assert any(f["slug"] == "cod-fee" for f in pkg.features)
    assert any(p["ref"].endswith("checkout/page.tsx") for p in pkg.code_pointers)
    assert pkg.sources and "```mermaid" in pkg.text
    assert 'mermaid-py feature start "cash on delivery fee checkout"' in pkg.text
    assert "no graphify-out/" in pkg.text
    assert len(pkg.text) <= 8000 + 200
    l1 = get_context("checkout", acme, level=1)
    assert l1.index and "Design index" in l1.text and not l1.sources
    l3 = get_context("checkout", acme, level=3)
    assert len(l3.sources) >= len(pkg.sources)


def test_context_mentions_graphify_when_present(acme):
    (acme / "graphify-out").mkdir()
    (acme / "graphify-out" / "GRAPH_REPORT.md").write_text("# report\n")
    pkg = get_context("checkout", acme)
    assert pkg.graphify["available"] and 'graphify query "checkout"' in pkg.text


def test_context_errors(tmp_path, acme):
    with pytest.raises(ContextError, match="init"):
        get_context("x", tmp_path)
    pkg = get_context("quantum blockchain", acme)
    assert not pkg.diagrams and "No diagram matches" in pkg.text
    assert pkg.to_dict()["estimated_tokens"] == pkg.token_estimate


def test_status_of_reference(acme):
    write_index(acme)
    st = project_status(acme)
    assert st["initialized"] and st["healthy"] and st["diagram_count"] == 9
    assert st["features"][0]["status"] == "proposed"
    empty = acme.parent / "empty"
    empty.mkdir()
    assert project_status(empty)["initialized"] is False


def test_staleness_with_git(app_with_code):
    root = app_with_code(use_git=True)
    assert stale_diagrams(root) == {}
    time.sleep(1.1)
    (root / "src/lib/shipping.ts").write_text("export function getShippingPrice() { return 35; }\n")
    stale = stale_diagrams(root)
    assert "flows/checkout-validation.mmd" in stale and "states/order.mmd" not in stale
    git(root, "commit", "-qam", "change shipping")
    assert "flows/checkout-validation.mmd" in stale_diagrams(root)
    # updating the diagram (and committing it) clears the warning
    time.sleep(1.1)
    d = root / ".mermaid/flows/checkout-validation.mmd"
    d.write_text(d.read_text().replace("Shipping price", "Shipping price (35)"))
    git(root, "commit", "-qam", "update design")
    assert "flows/checkout-validation.mmd" not in stale_diagrams(root)
    (root / "src/lib/customer-orders.ts").unlink()
    assert "src/lib/customer-orders.ts no longer exists" in stale_diagrams(root)["states/order.mmd"]


def test_staleness_without_git(app_with_code):
    root = app_with_code(use_git=False)
    old = time.time() - 100
    for p in (root / ".mermaid").rglob("*.mmd"):
        os.utime(p, (old, old))
    for p in (root / "src").rglob("*"):
        if p.is_file():
            os.utime(p, (old - 10, old - 10))
    assert stale_diagrams(root) == {}
    (root / "src/contexts/auth-context.tsx").write_text("changed\n")
    # login.mmd references the file; components-web.mmd references its whole folder (src/contexts)
    assert set(stale_diagrams(root)) == {"sequences/login.mmd", "c4/components-web.mmd"}


@pytest.mark.network
def test_reference_design_parses_in_real_mermaid(tmp_path):
    ink = InkRenderer(retries=4, backoff=3)
    for d in scan(EXAMPLE).diagrams:
        assert not errors(validate_script(d.text))
        ink.render_svg(d.text, tmp_path / "x.svg")
