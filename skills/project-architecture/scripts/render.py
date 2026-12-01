#!/usr/bin/env python3
"""Render SVG previews into .mermaid/rendered/.

Usage: render.py [project_path] [--renderer auto|mmdc|ink] [--only DIAGRAM]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import run  # noqa: E402


if __name__ == "__main__":
    run(["render", *sys.argv[1:]])
