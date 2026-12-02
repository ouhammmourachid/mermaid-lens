from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable

import pytest

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "examples" / "acme-shop"
GIT_ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid", "GIT_COMMITTER_NAME": "test",
           "GIT_COMMITTER_EMAIL": "test@example.invalid", "GIT_CONFIG_NOSYSTEM": "1"}


def pytest_collection_modifyitems(config, items):
    if os.environ.get("MERMAID_LENS_NETWORK_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="network test; set MERMAID_LENS_NETWORK_TESTS=1 to run (uses mermaid.ink)")
    for item in items:
        if "network" in item.keywords:
            item.add_marker(skip)


def git(cwd: Path, *args: str) -> str:
    env = {**os.environ, **GIT_ENV, "HOME": str(cwd)}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def acme(tmp_path: Path) -> Path:
    """A copy of the reference design set (design only, no code)."""
    dest = tmp_path / "acme"
    shutil.copytree(EXAMPLE, dest)
    return dest


@pytest.fixture
def app_with_code(tmp_path: Path) -> Callable[..., Path]:
    """A tiny app with real code files plus the reference design pointing at them (staleness checks on)."""

    def _make(use_git: bool = True) -> Path:
        root = tmp_path / "app"
        shutil.copytree(EXAMPLE, root)
        cfg = root / ".mermaid" / "config.json"
        cfg.write_text('{"system_name": "Acme Wear", "check_code_refs": true}\n')
        files = {
            "src/lib/pocketbase.ts": "export const pb = {};\n",
            "src/lib/shipping.ts": "export function getShippingPrice(city: string) { return 30; }\n",
            "src/lib/customer-orders.ts": "export type OrderStatus = 'pending';\n",
            "src/app/(main)/checkout/page.tsx": "export default function Checkout() { return null; }\n",
            "src/app/(main)/cart/page.tsx": "export default function Cart() { return null; }\n",
            "src/app/(main)/page.tsx": "export default function Home() { return null; }\n",
            "src/contexts/auth-context.tsx": "export const AuthContext = {};\n",
            "src/services/api.ts": "export const api = {};\n",
            "src/types/order.ts": "export interface Order { id: string }\n",
        }
        for rel, text in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        if use_git:
            if shutil.which("git") is None:
                pytest.skip("git not available")
            git(root, "init", "-q")
            git(root, "add", "-A")
            git(root, "commit", "-qm", "app with design")
        return root

    return _make
