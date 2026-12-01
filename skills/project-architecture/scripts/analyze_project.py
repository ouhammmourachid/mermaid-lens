#!/usr/bin/env python3
"""Print the detected stack, components and unknowns without writing anything.

Usage: analyze_project.py [project_path] [--json]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import run  # noqa: E402


if __name__ == "__main__":
    run(["analyze", *sys.argv[1:]])
