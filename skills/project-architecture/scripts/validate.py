#!/usr/bin/env python3
"""Validate every diagram in .mermaid/ (add --strict to parse with a Mermaid renderer).

Usage: validate.py [project_path] [--strict] [--json]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import run  # noqa: E402


if __name__ == "__main__":
    run(["validate", *sys.argv[1:]])
