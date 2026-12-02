"""``mermaid-py view``: one self-contained HTML page that renders the whole design in the browser.

Diagrams are embedded in the page and rendered client-side by mermaid.js: nothing is uploaded anywhere.
mermaid.js itself is inlined when a local copy is found (``--mermaid-js``, ``node_modules/mermaid``, or the
user cache), which makes the page fully offline; otherwise the page loads the library from a CDN.
"""

from __future__ import annotations

import html
import os
from pathlib import Path
from typing import Optional, Tuple, Union

from .catalog import BY_KEY, TYPES
from .design import scan

CDN = "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js"
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "mermaid-lens" / "mermaid.min.js"

CSS = """
:root{--bg:#fbfaf8;--fg:#1d1d1f;--muted:#6b6b70;--line:#e4e2dd;--card:#fff;--accent:#3b5bdb;--warn:#b54708}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--fg:#ececf0;--muted:#9a9aa3;--line:#2c2c31;--card:#1c1c20;
--accent:#8ea6ff;--warn:#f5a35c}}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);
color:var(--fg);display:grid;grid-template-columns:260px 1fr;min-height:100vh}
nav{border-right:1px solid var(--line);padding:20px 16px;position:sticky;top:0;height:100vh;overflow:auto;font-size:13px}
nav h1{font-size:15px;margin:0 0 14px}nav h2{font-size:11px;text-transform:uppercase;letter-spacing:.06em;
color:var(--muted);margin:18px 0 6px}nav a{display:block;color:var(--fg);text-decoration:none;padding:3px 6px;
border-radius:5px}nav a:hover{background:var(--line)}
main{padding:28px 40px;max-width:1200px}section{margin:0 0 40px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin:0 0 22px}
.card h3{margin:0 0 4px;font-size:16px}.meta{color:var(--muted);font-size:13px;margin:0 0 10px}
.tag{display:inline-block;border:1px solid var(--line);border-radius:99px;padding:0 8px;margin:0 4px 0 0;font-size:12px}
.flag{color:var(--warn);font-weight:600}.diagram{overflow:auto;text-align:center}
details{margin-top:8px}summary{cursor:pointer;color:var(--muted);font-size:13px}
pre{white-space:pre-wrap;font:12.5px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;margin:0}
.doc{white-space:pre-wrap;font-size:14px}h2.sec{font-size:20px;margin:0 0 14px}
"""


def find_mermaid_js(root: Path, explicit: Optional[str] = None) -> Optional[Path]:
    for p in [Path(explicit)] if explicit else [root / "node_modules/mermaid/dist/mermaid.min.js", CACHE]:
        if p.is_file():
            return p
    return None


def build(root: Union[str, Path], mermaid_js: Optional[str] = None) -> Tuple[str, str]:
    """(html, how mermaid.js is provided)."""
    root = Path(root).resolve()
    design = scan(root)
    name = design.config.get("system_name") or root.name
    js_path = find_mermaid_js(root, mermaid_js)
    if js_path:
        js = js_path.read_text(encoding="utf-8").replace("</script", "<\\/script")
        script = f"<script>{js}</script>"
        how = f"inlined from {js_path} (fully offline)"
    else:
        script = f'<script src="{CDN}"></script>'
        how = f"loaded from {CDN} (only the library; diagrams stay in the page). Use --mermaid-js for offline"
    e = html.escape
    nav = [f"<h1>{e(name)}</h1>", '<a href="#overview">Overview</a>']
    if design.rules:
        nav.append('<a href="#rules">Rules</a>')
    body = []
    if design.overview:
        body.append(f'<section id="overview"><h2 class="sec">Overview</h2><div class="card doc">'
                    f"{e(design.overview)}</div></section>")
    if design.rules:
        items = "".join(f"<p><b>{e(r.id)}</b> {e(r.text)}" + (f'<br><span class="meta">why: {e(r.why)}</span>'
                                                              if r.why else "") + "</p>" for r in design.rules)
        body.append(f'<section id="rules"><h2 class="sec">Rules</h2><div class="card">{items}</div></section>')
    order = [t.key for t in TYPES]
    groups = {}
    for d in design.diagrams:
        groups.setdefault(d.type, []).append(d)
    for key in order + sorted(k for k in groups if k not in order):
        items = groups.get(key)
        if not items:
            continue
        label = BY_KEY[key].name if key in BY_KEY else key
        nav.append(f"<h2>{e(label)}</h2>")
        cards = []
        for d in items:
            anchor = "d-" + d.path.replace("/", "-").replace(".", "-")
            nav.append(f'<a href="#{anchor}">{e(d.title)}</a>')
            flags = (' <span class="flag">invalid</span>' if not d.valid else "") + \
                    (' <span class="flag">draft</span>' if d.draft else "")
            tags = "".join(f'<span class="tag">{e(t)}</span>' for t in d.tags[:8])
            code = f"<br>code: {e(', '.join(d.code))}" if d.code else ""
            rules = f"<br>rules: {e(', '.join(d.rules))}" if d.rules else ""
            cards.append(f'<div class="card" id="{anchor}"><h3>{e(d.title)}{flags}</h3>'
                         f'<p class="meta">{e(d.path)} · {e(d.summary)}{code}{rules}</p><p>{tags}</p>'
                         f'<div class="diagram"><pre class="mermaid">{e(d.text)}</pre></div>'
                         f"<details><summary>source</summary><pre>{e(d.text)}</pre></details></div>")
        body.append(f'<section><h2 class="sec">{e(label)}</h2>{"".join(cards)}</section>')
    if design.features:
        nav.append("<h2>Features</h2>")
        cards = []
        for f in design.features:
            anchor = "f-" + f.slug
            nav.append(f'<a href="#{anchor}">{e(f.name)} [{e(f.status)}]</a>')
            md = design.base / f.path / "design.md"
            text = md.read_text(encoding="utf-8") if md.exists() else ""
            props = "".join(
                f'<p class="meta">{e(p)}</p><div class="diagram"><pre class="mermaid">'
                f"{e((design.base / f.path / p).read_text(encoding='utf-8'))}</pre></div>" for p in f.proposals)
            cards.append(f'<div class="card" id="{anchor}"><h3>{e(f.name)} <span class="tag">{e(f.status)}</span>'
                         f'</h3><details><summary>design.md</summary><div class="doc">{e(text)}</div></details>'
                         f"{props}</div>")
        body.append(f'<section><h2 class="sec">Features</h2>{"".join(cards)}</section>')
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(name)}: design</title>
<style>{CSS}</style></head><body><nav>{''.join(nav)}</nav><main>{''.join(body)}</main>{script}
<script>
const dark = matchMedia('(prefers-color-scheme: dark)').matches;
if (window.mermaid) {{ mermaid.initialize({{startOnLoad: false, theme: dark ? 'dark' : 'default',
  securityLevel: 'strict'}}); mermaid.run({{querySelector: '.diagram .mermaid', suppressErrors: true}}); }}
</script></body></html>"""
    return page, how


def write(root: Union[str, Path], out: Optional[str] = None, mermaid_js: Optional[str] = None) -> Tuple[Path, str]:
    root = Path(root).resolve()
    target = Path(out) if out else root / ".mermaid" / "rendered" / "view.html"
    page, how = build(root, mermaid_js)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page, encoding="utf-8")
    return target, how
