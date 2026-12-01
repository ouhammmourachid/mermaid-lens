"""SVG rendering backends.

* ``mmdc`` - local rendering with mermaid-cli (``npm i -g @mermaid-js/mermaid-cli``).
  Override the executable with ``MERMAID_LENS_MMDC``. Fully offline.
* ``ink`` - mermaid-py's :class:`mermaid.Mermaid` (mermaid.ink HTTP API, or a
  self-hosted instance via ``MERMAID_INK_SERVER``). **Sends diagram text to that
  server**, so it is opt-in only and never chosen by ``auto``.
* ``none`` - do not render.
* ``auto`` (default) - ``mmdc`` when it works, otherwise skip rendering with a hint.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

BACKENDS = ("auto", "mmdc", "ink", "none")


class RenderError(RuntimeError):
    pass


class Renderer:
    name = "base"
    remote = False

    def available(self) -> Tuple[bool, str]:  # pragma: no cover - interface
        raise NotImplementedError

    def render_svg(self, script: str, out_path: Path) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class MmdcRenderer(Renderer):
    name = "mmdc"
    _probe_cache: Dict[str, Tuple[bool, str]] = {}

    def __init__(self, command: Optional[str] = None, timeout: int = 120):
        cmd = command or os.environ.get("MERMAID_LENS_MMDC") or shutil.which("mmdc") or ""
        self.command = shlex.split(cmd) if cmd else []
        self.timeout = timeout

    def available(self) -> Tuple[bool, str]:
        if not self.command:
            return False, "mermaid-cli (mmdc) not found on PATH; install with `npm i -g @mermaid-js/mermaid-cli`"
        key = " ".join(self.command)
        if key not in self._probe_cache:
            try:
                proc = subprocess.run(self.command + ["--version"], capture_output=True, text=True, timeout=60)
                ok = proc.returncode == 0
                if ok:
                    msg = ((proc.stdout or proc.stderr).strip().splitlines() or ["mmdc"])[0]
                else:
                    lines = (proc.stderr or proc.stdout or "").strip().splitlines() or ["?"]
                    err = next((ln.strip() for ln in lines if "Error" in ln), lines[-1].strip())
                    msg = f"mermaid-cli at `{key}` is not working ({err[:160]})"
            except (OSError, subprocess.SubprocessError) as exc:
                ok, msg = False, f"could not run {key}: {exc}"
            self._probe_cache[key] = (ok, msg)
        return self._probe_cache[key]

    def render_svg(self, script: str, out_path: Path) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="mermaid-lens-") as tmp:
            src = Path(tmp) / "diagram.mmd"
            src.write_text(script, encoding="utf-8")
            tmp_out = Path(tmp) / "diagram.svg"
            args = self.command + ["-i", str(src), "-o", str(tmp_out), "-b", "transparent", "-q"]
            cfg = os.environ.get("MERMAID_LENS_PUPPETEER_CONFIG")
            if cfg:
                args += ["-p", cfg]
            try:
                proc = subprocess.run(args, capture_output=True, text=True, timeout=self.timeout)
            except (OSError, subprocess.SubprocessError) as exc:
                raise RenderError(f"mmdc failed to start: {exc}") from exc
            if proc.returncode != 0 or not tmp_out.exists():
                detail = (proc.stderr or proc.stdout or "").strip().splitlines()
                raise RenderError("mmdc: " + (" ".join(detail[-3:]) if detail else f"exit code {proc.returncode}"))
            shutil.copyfile(tmp_out, out_path)


class InkRenderer(Renderer):
    """Rendering through mermaid-py's ``Mermaid`` class (mermaid.ink)."""

    name = "ink"
    remote = True

    def __init__(self, retries: int = 3, backoff: float = 2.0):
        self.retries = retries
        self.backoff = backoff

    def available(self) -> Tuple[bool, str]:
        server = os.environ.get("MERMAID_INK_SERVER", "https://mermaid.ink")
        return True, f"mermaid-py -> {server} (diagram text is sent to this server)"

    def render_svg(self, script: str, out_path: Path) -> None:
        from ._compat import Graph, md

        out_path.parent.mkdir(parents=True, exist_ok=True)
        diagram = None
        for attempt in range(self.retries + 1):
            try:
                diagram = md.Mermaid(Graph("diagram", script))
                break
            except md.MermaidError as exc:
                transient = getattr(exc, "status_code", 0) in (429, 500, 502, 503, 504)
                if not transient or attempt == self.retries:
                    raise RenderError(str(exc).splitlines()[0]) from exc
                time.sleep(self.backoff * (attempt + 1))
            except Exception as exc:  # noqa: BLE001 - network errors etc.
                raise RenderError(f"mermaid.ink request failed: {exc.__class__.__name__}: {exc}") from exc
        assert diagram is not None
        text = diagram.svg_response.text
        if "<svg" not in text[:2000]:
            raise RenderError("mermaid.ink did not return an SVG document")
        diagram.to_svg(out_path)


def get_renderer(backend: str = "auto") -> Tuple[Optional[Renderer], str]:
    """Return ``(renderer or None, explanation)``."""
    backend = (backend or "auto").lower()
    if backend not in BACKENDS:
        raise ValueError(f"unknown renderer {backend!r}; choose one of {', '.join(BACKENDS)}")
    if backend == "none":
        return None, "rendering disabled (--renderer none)"
    if backend == "ink":
        r = InkRenderer()
        return r, r.available()[1]
    mmdc = MmdcRenderer()
    ok, msg = mmdc.available()
    if ok:
        return mmdc, f"mmdc ({msg})"
    if backend == "mmdc":
        raise RenderError(msg)
    return None, f"SVG rendering skipped: {msg}. Use `--renderer ink` to render via mermaid.ink (sends diagram text " \
                 "to that service)."


def svg_path_for(mermaid_dir: Path, diagram_path: str) -> Path:
    return mermaid_dir / "rendered" / (diagram_path[: -len(".mmd")] + ".svg")
