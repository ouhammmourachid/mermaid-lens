#!/usr/bin/env python3
"""Run any mermaid-py command when the CLI is not on PATH.

Usage: python3 scripts/mermaid_py.py <command> [args...]   e.g.  context "checkout fee" --level 2
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import run  # noqa: E402

if __name__ == "__main__":
    run(sys.argv[1:])
