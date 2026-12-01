"""Mermaid validation and SVG rendering backends."""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from mermaid_lens import rendering
from mermaid_lens.cli import main
from mermaid_lens.diagrams import generate_all
from mermaid_lens.rendering import InkRenderer, MmdcRenderer, RenderError, get_renderer
from mermaid_lens.validation import detect_type, errors, validate_script

from .conftest import FIXTURE_NAMES

VALID = [
    "flowchart LR\n  a[A] --> b(B)\n  b -.->|\"x\"| c{{C}}\n",
    "---\ntitle: T\n---\nflowchart TB\n  subgraph s [\"S\"]\n    a\n  end\n",
    "erDiagram\n  A ||--o{ B : has\n  A {\n    int id PK\n    string name \"comment\"\n  }\n",
    "sequenceDiagram\n  participant a as A\n  a->>b: hi\n  alt ok\n    b-->>a: yes\n  else no\n    b-->>a: no\n  end\n",
    "%%{init: {'theme': 'dark'}}%%\npie\n  \"a\" : 1\n",
]
INVALID = [
    ("", "empty"),
    ("flowhcart LR\n a-->b\n", "unknown diagram type"),
    ("flowchart XY\n a-->b\n", "invalid flowchart direction"),
    ("flowchart LR\n subgraph s\n a\n", "never closed"),
    ("flowchart LR\n a --> end\n", "reserved word"),
    ('flowchart LR\n a["oops]\n', "quotes"),
    ("flowchart LR\n a[(x] --> b\n", "brackets"),
    ("erDiagram\n A {\n int id PK\n", "never closed"),
    ("erDiagram\n A }}--{{ B : x\n", "cannot parse"),
    ("sequenceDiagram\n loop x\n a->>b: y\n", "never closed"),
    ("sequenceDiagram\n a->>b: y\n else\n", "outside alt"),
    ("---\ntitle: [unclosed\n---\nflowchart LR\n a\n", "front matter"),
]


@pytest.mark.parametrize("script", VALID)
def test_valid_scripts(script):
    assert not errors(validate_script(script)), [str(i) for i in validate_script(script)]


@pytest.mark.parametrize("script, needle", INVALID)
def test_invalid_scripts(script, needle):
    issues = errors(validate_script(script))
    assert issues, script
    assert any(needle in i.message for i in issues), [str(i) for i in issues]


def test_detect_type():
    assert detect_type("---\ntitle: x\n---\nerDiagram\n A\n") == "erDiagram"


def _fake_mmdc(tmp_path: Path, fail_on: str = "") -> str:
    script = tmp_path / "fake_mmdc.py"
    script.write_text(
        "import sys\n"
        "args = sys.argv[1:]\n"
        "if args == ['--version']:\n    print('11.0.0-fake'); sys.exit(0)\n"
        "src = args[args.index('-i') + 1]; out = args[args.index('-o') + 1]\n"
        "text = open(src, encoding='utf-8').read()\n"
        f"if {fail_on!r} and {fail_on!r} in text:\n    sys.stderr.write('Parse error on line 2'); sys.exit(1)\n"
        "open(out, 'w', encoding='utf-8').write('<svg xmlns=\"http://www.w3.org/2000/svg\"><!--' + str(len(text)) + '--></svg>')\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return f"{sys.executable} {script}"


def test_auto_prefers_local_mmdc_and_never_uploads(tmp_path, monkeypatch):
    MmdcRenderer._probe_cache.clear()
    monkeypatch.setenv("MERMAID_LENS_MMDC", _fake_mmdc(tmp_path))
    r, note = get_renderer("auto")
    assert isinstance(r, MmdcRenderer) and "11.0.0-fake" in note
    MmdcRenderer._probe_cache.clear()
    monkeypatch.setenv("MERMAID_LENS_MMDC", str(tmp_path / "does-not-exist"))
    monkeypatch.setattr(rendering.shutil, "which", lambda _: None)
    r, note = get_renderer("auto")
    assert r is None and "skipped" in note and "--renderer ink" in note
    with pytest.raises(RenderError):
        get_renderer("mmdc")
    assert isinstance(get_renderer("ink")[0], InkRenderer)
    assert get_renderer("none")[0] is None
    with pytest.raises(ValueError):
        get_renderer("png")


def test_init_renders_svgs_with_local_backend(make_project, tmp_path, monkeypatch, capsys):
    MmdcRenderer._probe_cache.clear()
    monkeypatch.setenv("MERMAID_LENS_MMDC", _fake_mmdc(tmp_path))
    project = make_project("fastapi_pg")
    assert main(["init", str(project), "--renderer", "mmdc"]) == 0
    rendered = sorted((project / ".mermaid" / "rendered").rglob("*.svg"))
    assert len(rendered) >= 6
    assert (project / ".mermaid/rendered/data/database-erd.svg").read_text().startswith("<svg")
    import json

    manifest = json.loads((project / ".mermaid/manifest.json").read_text())
    for d in manifest["diagrams"]:
        assert d["rendered"] == "rendered/" + d["path"][:-4] + ".svg"
        assert d["rendered"] in manifest["generated_files"]
    # re-running does not re-render unchanged diagrams
    before = {p: p.stat().st_mtime_ns for p in rendered}
    assert main(["update", str(project), "--renderer", "mmdc", "--full"]) == 0
    assert {p: p.stat().st_mtime_ns for p in rendered} == before


def test_render_errors_are_reported_not_fatal(make_project, tmp_path, monkeypatch, capsys):
    MmdcRenderer._probe_cache.clear()
    monkeypatch.setenv("MERMAID_LENS_MMDC", _fake_mmdc(tmp_path, fail_on="erDiagram"))
    project = make_project("fastapi_pg")
    assert main(["init", str(project), "--renderer", "mmdc"]) == 0
    out = capsys.readouterr().out
    assert "render failed for data/database-erd.mmd" in out
    assert not (project / ".mermaid/rendered/data/database-erd.svg").exists()
    assert (project / ".mermaid/rendered/workflows/authentication.svg").exists()


def test_render_command_and_strict_validate(make_project, tmp_path, monkeypatch, capsys):
    MmdcRenderer._probe_cache.clear()
    project = make_project("nextjs_ts")
    assert main(["init", str(project), "--renderer", "none"]) == 0
    monkeypatch.setenv("MERMAID_LENS_MMDC", _fake_mmdc(tmp_path))
    assert main(["render", str(project), "--only", "data/database-erd.mmd"]) == 0
    assert (project / ".mermaid/rendered/data/database-erd.svg").exists()
    assert not (project / ".mermaid/rendered/workflows/authentication.svg").exists()
    assert main(["validate", str(project), "--strict"]) == 0
    MmdcRenderer._probe_cache.clear()
    monkeypatch.setenv("MERMAID_LENS_MMDC", _fake_mmdc(tmp_path, fail_on="sequenceDiagram"))
    capsys.readouterr()
    assert main(["validate", str(project), "--strict", "--renderer", "mmdc"]) == 1
    assert "ERROR renderer" in capsys.readouterr().out


def test_ink_renderer_maps_api_errors(monkeypatch, tmp_path):
    from mermaid_lens._compat import md

    def boom(*_a, **_k):
        raise md.MermaidError(400, "Syntax error in graph", "https://mermaid.ink/svg/x")

    monkeypatch.setattr(md, "Mermaid", boom)
    with pytest.raises(RenderError, match="400"):
        InkRenderer(retries=0).render_svg("flowchart LR\n a-->b\n", tmp_path / "x.svg")


@pytest.mark.network
@pytest.mark.parametrize("fixture", FIXTURE_NAMES)
def test_generated_diagrams_parse_in_real_mermaid(analyzed, fixture, tmp_path):
    """Renders every generated diagram through mermaid.ink (mermaid-py) to prove real Mermaid parses it."""
    results, _ = generate_all(analyzed(fixture).model)
    ink = InkRenderer(retries=4, backoff=3.0)
    for d in results:
        out = tmp_path / (d.path.replace("/", "_") + ".svg")
        ink.render_svg(d.script, out)
        assert "<svg" in out.read_text(encoding="utf-8")[:2000], d.path
