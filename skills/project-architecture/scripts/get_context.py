#!/usr/bin/env python3
"""Return the architecture context package for a topic.

Usage: get_context.py "topic" [project_path] [--level 1|2|3] [--json] [--max-chars N] [--tokens]
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import run  # noqa: E402


if __name__ == "__main__":
    run(["context", *sys.argv[1:]])
