#!/usr/bin/env python3
"""Create .mermaid/ (first run) or update it incrementally (later runs).

Usage: build_manifest.py [project_path] [--renderer auto|mmdc|ink|none] [--force] [--json]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import run  # noqa: E402


def _initialised(args: list) -> bool:
    positional = [a for a in args if not a.startswith("-")]
    root = Path(positional[0]) if positional else Path(".")
    return (root / ".mermaid" / "manifest.json").is_file()


if __name__ == "__main__":
    run([("update" if _initialised(sys.argv[1:]) else "init"), *sys.argv[1:]])
