#!/usr/bin/env python3
"""Report whether the architecture docs are stale (exit 1 with --check when stale).

Usage: check_drift.py [project_path] [--check] [--brief] [--json]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import run  # noqa: E402


if __name__ == "__main__":
    run(["status", *sys.argv[1:]])
