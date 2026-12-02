"""Feature workflow, CLI and skill packaging."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from mermaid_lens import feature as feat
from mermaid_lens.cli import main
from mermaid_lens.design import scan
from mermaid_lens.skill import SKILL_NAME, install_skill, skill_source

SRC = Path(__file__).resolve().parents[1] / "src"


def test_feature_lifecycle(acme):
    path = feat.new_feature(acme, "Express shipping", ["journeys/checkout.mmd", "states/order.mmd"])
    assert (path / "design.md").exists() and (path / "journeys/checkout.mmd").exists()
    f = feat.get_feature(acme, "express-shipping")
    assert f.status == "proposed" and set(f.meta["impacts"]) == {"journeys/checkout.mmd", "states/order.mmd"}
    # edit a proposal and add a new diagram
    j = path / "journeys/checkout.mmd"
    j.write_text(j.read_text().replace("Choose cash on delivery: 5: Shopper",
                                       "Choose cash on delivery: 5: Shopper\n    Choose express shipping: 4: Shopper"))
    assert main(["new", "sequence", "express-dispatch", "--feature", "express-shipping", "--project", str(acme),
                 "--summary", "Dispatch of express orders", "--tags", "express, shipping"]) == 0
    d = feat.diff(acme, "express-shipping")
    assert "+    Choose express shipping: 4: Shopper" in d["journeys/checkout.mmd"]
    assert d["states/order.mmd"] == "(unchanged)"
    assert d["sequences/express-dispatch.mmd"].startswith("--- /dev/null")
    with pytest.raises(feat.FeatureError, match="approve it first"):
        feat.merge(acme, "express-shipping")
    feat.set_status(acme, "express-shipping", "approved")
    report = feat.merge(acme, "express-shipping")
    assert report.written == ["journeys/checkout.mmd"] and report.created == ["sequences/express-dispatch.mmd"]
    assert report.unchanged == ["states/order.mmd"]
    main_j = (acme / ".mermaid/journeys/checkout.mmd").read_text()
    assert "Choose express shipping" in main_j
    assert feat.get_feature(acme, "express-shipping").status == "implemented"
    assert scan(acme).get("sequences/express-dispatch.mmd") is not None


def test_merge_refuses_invalid_proposals_and_handles_deletes(acme):
    path = feat.new_feature(acme, "Drop login", ["sequences/login.mmd"])
    (path / "sequences/login.mmd").write_text("sequenceDiagram\n  loop forever\n  a->>b: x\n")
    feat.set_status(acme, "drop-login", "approved")
    with pytest.raises(feat.FeatureError, match="invalid"):
        feat.merge(acme, "drop-login")
    (path / "sequences/login.mmd").unlink()
    design_md = path / "design.md"
    design_md.write_text(design_md.read_text().replace("deleted: []", "deleted: [sequences/login.mmd]"))
    report = feat.merge(acme, "drop-login")
    assert report.deleted == ["sequences/login.mmd"] and not (acme / ".mermaid/sequences/login.mmd").exists()


def test_feature_errors(acme, tmp_path):
    with pytest.raises(feat.FeatureError, match="not found"):
        feat.new_feature(acme, "x", ["journeys/nope.mmd"])
    with pytest.raises(feat.FeatureError, match="already exists"):
        feat.new_feature(acme, "COD fee")
    with pytest.raises(feat.FeatureError, match="init"):
        feat.new_feature(tmp_path, "x")


def test_cli_init_new_index_status(tmp_path, capsys):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src/order.ts").write_text("export type Order = {};\n")
    assert main(["init", str(root), "--name", "Shop"]) == 0
    out = capsys.readouterr().out
    assert "Bootstrap plan" in out and "c4-context" in out and "graphify: not found" in out
    overview = (root / ".mermaid/overview.md").read_text()
    assert overview.startswith("# Shop: design overview")
    (root / ".mermaid/overview.md").write_text("custom")
    assert main(["init", str(root)]) == 0  # never overwrites
    assert (root / ".mermaid/overview.md").read_text() == "custom"
    capsys.readouterr()
    assert main(["new", "state", "order", "--project", str(root), "--summary", "Order lifecycle",
                 "--tags", "order, status", "--code", "src/order.ts"]) == 0
    assert capsys.readouterr().out.strip() == "states/order.mmd"
    text = (root / ".mermaid/states/order.mmd").read_text()
    assert "%% @summary: Order lifecycle" in text and "stateDiagram-v2" in text
    assert main(["new", "state", "order", "--project", str(root)]) == 2  # exists
    assert main(["new", "gantt", "x", "--project", str(root)]) == 2
    assert main(["index", str(root)]) == 0
    capsys.readouterr()
    assert main(["status", str(root), "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["overview_complete"] and "c4-context" in st["missing_types"]
    assert main(["status", str(root), "--check"]) == 0  # missing optional types are reported, not fatal
    (root / ".mermaid/overview.md").write_text("# Shop\nTODO purpose\n")
    assert main(["status", str(root), "--check"]) == 1  # unfinished overview needs attention
    assert main(["validate", str(root)]) == 0


def test_cli_context_feature_and_types(acme, capsys):
    assert main(["types"]) == 0
    assert "user-journey" in capsys.readouterr().out
    assert main(["context", "order status", str(acme), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["diagrams"][0]["path"] == "states/order.mmd"
    assert main(["feature", "list", "--project", str(acme)]) == 0
    assert "cod-fee" in capsys.readouterr().out
    assert main(["feature", "diff", "cod-fee", "--project", str(acme)]) == 0
    assert "+  cod --> |" not in capsys.readouterr().out
    assert main(["feature", "merge", "cod-fee", "--project", str(acme)]) == 2  # not approved
    assert main(["feature", "approve", "cod-fee", "--project", str(acme)]) == 0
    assert main(["feature", "merge", "cod-fee", "--project", str(acme)]) == 0
    assert "COD fee = 15 MAD" in (acme / ".mermaid/flows/checkout-validation.mmd").read_text()
    assert main(["context", "x", str(acme.parent / "missing")]) == 2


def test_render_with_fake_mmdc(acme, tmp_path, monkeypatch):
    from mermaid_lens.rendering import MmdcRenderer

    fake = tmp_path / "mmdc.py"
    fake.write_text("import sys\nargs=sys.argv[1:]\nif args==['--version']:\n    print('fake'); sys.exit(0)\n"
                    "open(args[args.index('-o')+1],'w').write('<svg/>')\n")
    MmdcRenderer._probe_cache.clear()
    monkeypatch.setenv("MERMAID_LENS_MMDC", f"{sys.executable} {fake}")
    assert main(["render", str(acme)]) == 0
    assert (acme / ".mermaid/rendered/states/order.svg").read_text() == "<svg/>"
    assert main(["validate", str(acme), "--strict"]) == 0


def _frontmatter(path: Path) -> dict:
    m = re.match(r"^---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.S)
    assert m
    return yaml.safe_load(m.group(1))


def test_skill_structure():
    src = skill_source()
    meta = _frontmatter(src / "SKILL.md")
    assert meta["name"] == SKILL_NAME and len(meta["description"]) <= 1024
    assert {"init", "feature", "explain", "sync", "status"} <= set(re.findall(r"\w+", meta["argument-hint"]))
    body = (src / "SKILL.md").read_text()
    for ref in ("diagram-catalog.md", "authoring-guide.md", "bootstrap.md", "feature-workflow.md"):
        assert (src / "references" / ref).is_file() and f"references/{ref}" in body
    assert "approval" in body and "graphify" in body
    assert len(body.splitlines()) < 70
    hooks = json.dumps(json.loads((src / "templates/hooks.example.json").read_text())["hooks"])
    assert "mermaid-py prime" in hooks and "mermaid-py impact --hook" in hooks
    for cmd in ("feature start", "feature review", "feature finish", "refresh", "impact"):
        assert cmd in body


def test_install_and_run_skill_script(acme, tmp_path):
    dest = install_skill(dest=tmp_path / "skills")
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    proc = subprocess.run([sys.executable, str(dest / "scripts/mermaid_py.py"), "context", "order status"],
                          cwd=acme, capture_output=True, text=True, env=env)
    assert proc.returncode == 0 and "states/order.mmd" in proc.stdout
    with pytest.raises(Exception, match="--force"):
        install_skill(dest=tmp_path / "skills")
