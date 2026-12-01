"""Locate the mermaid-lens engine for the skill scripts.

Order:
1. ``mermaid_lens`` importable by this interpreter (pip install into the active environment);
2. a ``mermaid-py`` / ``mermaid-lens`` executable on PATH (e.g. installed with pipx);
3. ``MERMAID_LENS_SRC`` or a repository checkout (``skills/`` next to ``src/``), when its
   dependencies (mermaid-py, PyYAML) are importable.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List

INSTALL_HINT = ("mermaid-lens is not installed for this Python. Install it with `pip install mermaid-lens` "
                "or `pipx install mermaid-lens` (from a checkout: `pip install -e <repo>`), then retry.\n")


def run(command: List[str]) -> None:
    try:
        from mermaid_lens.cli import main
    except ImportError:
        main = None
    if main is not None:
        raise SystemExit(main(command))
    for exe in ("mermaid-py", "mermaid-lens"):
        path = shutil.which(exe)
        if path:
            raise SystemExit(subprocess.call([path, *command]))
    here = Path(__file__).resolve()
    candidates = [os.environ.get("MERMAID_LENS_SRC", "")] + [str(p / "src") for p in list(here.parents)[:5]]
    for cand in candidates:
        if cand and (Path(cand) / "mermaid_lens" / "cli.py").is_file():
            sys.path.insert(0, cand)
            try:
                from mermaid_lens.cli import main as src_main

                raise SystemExit(src_main(command))
            except ModuleNotFoundError as exc:
                sys.stderr.write(f"missing dependency {exc.name!r}. " + INSTALL_HINT)
                raise SystemExit(2) from None
    sys.stderr.write(INSTALL_HINT)
    raise SystemExit(2)
