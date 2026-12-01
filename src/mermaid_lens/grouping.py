"""Group files into architectural modules at a sensible granularity."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, Iterable, List, Set

from .knowledge import ROLE_BY_STEM

MAX_GROUPS = 14
MIN_SPLIT_FILES = 3


def _dir(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _under(path: str, group: str) -> bool:
    return group == "" or path == group or path.startswith(group + "/")


def assign_groups(paths: Iterable[str], max_groups: int = MAX_GROUPS) -> Dict[str, str]:
    """Map each file path to a directory-level *module* group.

    Starts from top-level directories and repeatedly splits the largest group
    that has two or more code-bearing sub-directories, collapsing pass-through
    directories (``src/`` with a single child). Files at the repository root
    belong to group ``""``. Deterministic for a given input.
    """
    files = sorted(set(paths))
    if not files:
        return {}

    def children_of(group: str, members: List[str]) -> Dict[str, List[str]]:
        kids: Dict[str, List[str]] = defaultdict(list)
        depth = 0 if group == "" else group.count("/") + 1
        for f in members:
            d = _dir(f)
            parts = d.split("/") if d else []
            if len(parts) > depth:
                kids["/".join(parts[: depth + 1])].append(f)
        return kids

    # initial groups: top-level dirs + root
    groups: Dict[str, List[str]] = defaultdict(list)
    for f in files:
        d = _dir(f)
        groups[d.split("/")[0] if d else ""].append(f)

    def collapse(group: str, members: List[str]) -> str:
        while True:
            direct = [f for f in members if _dir(f) == group]
            kids = children_of(group, members)
            if group and not direct and len(kids) == 1:
                group = next(iter(kids))
                continue
            return group

    groups = defaultdict(list, {collapse(g, m): m for g, m in groups.items()})

    while len(groups) < max_groups:
        candidates = []
        for g, members in groups.items():
            if g == "":
                continue
            kids = children_of(g, members)
            if len(kids) >= 2 and len(members) >= MIN_SPLIT_FILES:
                candidates.append((-len(members), g, kids))
        if not candidates:
            break
        candidates.sort()
        _, g, kids = candidates[0]
        members = groups.pop(g)
        direct = [f for f in members if _dir(f) == g]
        if direct:
            groups[g] = direct
        for kid, kid_members in kids.items():
            groups[collapse(kid, kid_members)] = kid_members

    out: Dict[str, str] = {}
    for g, members in groups.items():
        for f in members:
            out[f] = g
    return out


def group_label(group: str) -> str:
    return group + "/" if group else "(project root)"


def role_of(path: str) -> str:
    """Architectural role of a file from its name (or its parent directory name)."""
    parts = path.replace("\\", "/").split("/")
    stem = parts[-1].rsplit(".", 1)[0].lower()
    if stem in ("__init__", "index") and len(parts) > 1:
        stem = parts[-2].lower()
    if stem in ROLE_BY_STEM:
        return ROLE_BY_STEM[stem]
    for parent in reversed(parts[:-1]):
        p = parent.lower()
        if p in ROLE_BY_STEM:
            return ROLE_BY_STEM[p]
    return "Core"


def common_dirs(paths: Iterable[str]) -> Set[str]:
    return {_dir(p) for p in paths}
