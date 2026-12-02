"""Optional integration with graphify (code knowledge graph).

mermaid-lens does not analyse code. When a project has ``graphify-out/``, the design diagrams say *what*
should change and graphify says *where* the code is (``graphify query/path/explain``).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

GRAPHIFY_DIR = "graphify-out"


def info(root: Path) -> Dict[str, Any]:
    out = Path(root) / GRAPHIFY_DIR
    graph = out / "graph.json"
    report = out / "GRAPH_REPORT.md"
    return {
        "available": graph.exists() or report.exists(),
        "dir": str(out) if out.exists() else None,
        "graph": str(graph) if graph.exists() else None,
        "report": str(report) if report.exists() else None,
        "cli": shutil.which("graphify"),
    }


def query(root: Path, question: str, budget: int = 1500, timeout: int = 90) -> Optional[str]:
    """Run ``graphify query`` if the CLI and a graph are available; ``None`` otherwise."""
    meta = info(root)
    if not meta["available"] or not meta["cli"]:
        return None
    try:
        proc = subprocess.run([meta["cli"], "query", question, "--budget", str(budget)], cwd=root,
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 and proc.stdout.strip() else None
