"""Feature design workflow: propose diagram changes, review, approve, then merge into the main design.

``.mermaid/features/<slug>/`` holds ``design.md`` plus proposed diagrams at the same relative path they
will have in ``.mermaid/`` (``journeys/checkout.mmd`` replaces ``.mermaid/journeys/checkout.mmd``).
"""

from __future__ import annotations

import difflib
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Union

from .catalog import FEATURE_TEMPLATE, slugify, today
from .design import Feature, design_dir, read_front_matter, scan, write_index
from .validation import errors, validate_script

STATUSES = ("proposed", "approved", "implemented", "rejected")
BEFORE_DIR = "_before"
NEW_MARK = "__NEW__\n"


class FeatureError(RuntimeError):
    pass


def feature_dir(root: Union[str, Path], slug: str) -> Path:
    return design_dir(root) / "features" / slug


def get_feature(root: Union[str, Path], slug: str) -> Feature:
    for f in scan(root).features:
        if f.slug == slug:
            return f
    raise FeatureError(f"no feature {slug!r} in {design_dir(root) / 'features'}")


def new_feature(root: Union[str, Path], name: str, from_paths: Iterable[str] = ()) -> Path:
    root = Path(root).resolve()
    base = design_dir(root)
    if not base.is_dir():
        raise FeatureError("no .mermaid/ design; run `mermaid-py init` first")
    slug = slugify(name)
    target = feature_dir(root, slug)
    if target.exists():
        raise FeatureError(f"feature {slug!r} already exists at {target}")
    impacts = []
    copies: Dict[str, Path] = {}
    for rel in from_paths:
        rel = rel.replace("\\", "/").removeprefix(".mermaid/")
        src = base / rel
        if not src.is_file():
            raise FeatureError(f"diagram {rel!r} not found in .mermaid/")
        impacts.append(rel)
        copies[rel] = src
    target.mkdir(parents=True)
    (target / "design.md").write_text(
        FEATURE_TEMPLATE.format(name=name.replace(":", " "), slug=slug, date=today(), impacts=", ".join(impacts)),
        encoding="utf-8")
    for rel, src in copies.items():
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    write_index(root)
    return target


def set_status(root: Union[str, Path], slug: str, status: str) -> Feature:
    if status not in STATUSES:
        raise FeatureError(f"status must be one of {', '.join(STATUSES)}")
    path = feature_dir(root, slug) / "design.md"
    if not path.exists():
        raise FeatureError(f"no feature {slug!r}")
    text = path.read_text(encoding="utf-8")
    text = _set_front_matter(text, "status", status)
    text = _set_front_matter(text, "updated", today())
    path.write_text(text, encoding="utf-8")
    write_index(root)
    return get_feature(root, slug)


def _set_front_matter(text: str, key: str, value: str) -> str:
    if not text.startswith("---"):
        return f"---\n{key}: {value}\n---\n" + text
    head, sep, rest = text[3:].partition("\n---")
    if re.search(rf"^{key}:.*$", head, re.M):
        head = re.sub(rf"^{key}:.*$", f"{key}: {value}", head, count=1, flags=re.M)
    else:
        head = head.rstrip("\n") + f"\n{key}: {value}\n"
    return "---" + head + sep + rest


def diff(root: Union[str, Path], slug: str) -> Dict[str, str]:
    """Unified diff of every proposed diagram against the current main design."""
    root = Path(root).resolve()
    feature = get_feature(root, slug)
    base = design_dir(root)
    out: Dict[str, str] = {}
    for rel in feature.proposals:
        new = (feature_dir(root, slug) / rel).read_text(encoding="utf-8").splitlines(keepends=True)
        main = base / rel
        old = main.read_text(encoding="utf-8").splitlines(keepends=True) if main.exists() else []
        text = "".join(difflib.unified_diff(old, new, f"a/{rel}" if old else "/dev/null", f"b/{rel}"))
        out[rel] = text or "(unchanged)"
    for rel in feature.meta.get("deleted") or []:
        out[str(rel)] = "(deleted)"
    return out


@dataclass
class MergeReport:
    slug: str
    written: List[str] = field(default_factory=list)
    created: List[str] = field(default_factory=list)
    deleted: List[str] = field(default_factory=list)
    unchanged: List[str] = field(default_factory=list)


def _stamp(text: str) -> str:
    if re.search(r"^%%\s*@updated:.*$", text, re.M):
        return re.sub(r"^%%\s*@updated:.*$", f"%% @updated: {today()}", text, count=1, flags=re.M)
    return text


def merge(root: Union[str, Path], slug: str, force: bool = False) -> MergeReport:
    root = Path(root).resolve()
    feature = get_feature(root, slug)
    if feature.status != "approved" and not force:
        raise FeatureError(f"feature {slug!r} is {feature.status!r}; approve it first "
                           f"(`mermaid-py feature approve {slug}`) or pass --force")
    fdir = feature_dir(root, slug)
    problems = {}
    for rel in feature.proposals:
        errs = errors(validate_script((fdir / rel).read_text(encoding="utf-8")))
        if errs:
            problems[rel] = [str(e) for e in errs]
    if problems:
        raise FeatureError("proposed diagrams are invalid: " + "; ".join(f"{k}: {v[0]}" for k, v in problems.items()))
    base = design_dir(root)
    report = MergeReport(slug)
    for rel in feature.proposals:
        proposed = (fdir / rel).read_text(encoding="utf-8")
        dest = base / rel
        snap = fdir / BEFORE_DIR / (rel + ".before")
        if not snap.exists():  # keep the pre-merge design for PR descriptions and test plans
            snap.parent.mkdir(parents=True, exist_ok=True)
            snap.write_text(dest.read_text(encoding="utf-8") if dest.exists() else NEW_MARK, encoding="utf-8")
        if dest.exists() and dest.read_text(encoding="utf-8") == proposed:  # compare before re-stamping @updated
            report.unchanged.append(rel)
            continue
        new_text = _stamp(proposed)
        (report.written if dest.exists() else report.created).append(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(new_text, encoding="utf-8")
    for rel in feature.meta.get("deleted") or []:
        target = base / str(rel)
        if target.is_file() and not str(rel).startswith("features/"):
            target.unlink()
            report.deleted.append(str(rel))
    set_status(root, slug, "implemented")
    return report


def list_features(root: Union[str, Path], status: Optional[str] = None) -> List[Feature]:
    return [f for f in scan(root).features if status is None or f.status == status]


def read_design(root: Union[str, Path], slug: str) -> Dict[str, object]:
    path = feature_dir(root, slug) / "design.md"
    return read_front_matter(path.read_text(encoding="utf-8")) if path.exists() else {}


# --------------------------------------------------------------------------- compound commands (fewer agent turns)
def overlay_texts(root: Union[str, Path], slug: str) -> Dict[str, str]:
    """The main design as it will be after merging ``slug``: path -> text (proposals replace, deletions removed)."""
    root = Path(root).resolve()
    feature = get_feature(root, slug)
    texts = {d.path: d.text for d in scan(root).diagrams}
    for rel in feature.meta.get("deleted") or []:
        texts.pop(str(rel), None)
    for rel in feature.proposals:
        texts[rel] = (feature_dir(root, slug) / rel).read_text(encoding="utf-8")
    return texts


def suggest_impacts(root: Union[str, Path], name: str, limit: int = 3) -> List[str]:
    from .context import rank

    ranked = rank(scan(root), name)
    if not ranked:
        return []
    top = ranked[0][0]
    return [d.path for score, d, _ in ranked[:limit] if score >= top * 0.45]


def start(root: Union[str, Path], name: str, from_paths: Optional[Iterable[str]] = None) -> Path:
    """``feature new`` with impacted diagrams chosen from the context ranking when none are given."""
    paths = list(from_paths or []) or suggest_impacts(root, name)
    return new_feature(root, name, paths)


def validate_proposals(root: Union[str, Path], slug: str) -> Dict[str, List[str]]:
    fdir = feature_dir(root, slug)
    out = {}
    for rel in get_feature(root, slug).proposals:
        errs = errors(validate_script((fdir / rel).read_text(encoding="utf-8")))
        if errs:
            out[rel] = [str(e) for e in errs]
    return out


@dataclass
class Review:
    slug: str
    status: str
    invalid: Dict[str, List[str]]
    design_issues: Dict[str, List[str]]
    diff: Dict[str, str]
    test_plan: str
    rules: List[str]
    todo_sections: List[str]


def review(root: Union[str, Path], slug: str) -> Review:
    """Everything needed to present a proposal for approval, in one call."""
    from .checks import check_texts
    from .testplan import feature_test_plan

    root = Path(root).resolve()
    feature = get_feature(root, slug)
    proposals = set(feature.proposals)
    issues = {p: v for p, v in check_texts(overlay_texts(root, slug), scan(root)).items() if p in proposals}
    design_md = (feature_dir(root, slug) / "design.md").read_text(encoding="utf-8")
    todo = re.findall(r"^## (.+)\n+TODO", design_md, re.M)
    plan = feature_test_plan(root, slug)
    rules = sorted({r for rel in proposals for r in re.findall(r"R[\w-]+", _meta_line(
        (feature_dir(root, slug) / rel).read_text(encoding="utf-8"), "rules"))})
    return Review(slug, feature.status, validate_proposals(root, slug), issues, diff(root, slug), plan, rules, todo)


def _meta_line(text: str, key: str) -> str:
    m = re.search(rf"^%%\s*@{key}\s*:(.*)$", text, re.M)
    return m.group(1) if m else ""


@dataclass
class FinishReport:
    merge: MergeReport
    approved_now: bool
    test_plan_path: Optional[str]
    design_issues: Dict[str, List[str]]


def finish(root: Union[str, Path], slug: str, approved: bool = False, force: bool = False) -> FinishReport:
    """validate -> (approve) -> write test plan -> merge -> index, in one call."""
    from .checks import check_texts
    from .testplan import feature_test_plan

    root = Path(root).resolve()
    feature = get_feature(root, slug)
    problems = validate_proposals(root, slug)
    if problems:
        raise FeatureError("proposed diagrams are invalid: " + "; ".join(f"{k}: {v[0]}" for k, v in problems.items()))
    approved_now = False
    if feature.status == "proposed":
        if not (approved or force):
            raise FeatureError(f"feature {slug!r} is not approved. Show `mermaid-py feature review {slug}` to the "
                               "user; after they approve, rerun with --approved")
        set_status(root, slug, "approved")
        approved_now = True
    elif feature.status in ("rejected", "implemented") and not force:
        raise FeatureError(f"feature {slug!r} is {feature.status!r}")
    issues = {p: v for p, v in check_texts(overlay_texts(root, slug), scan(root)).items()
              if p in set(feature.proposals)}
    plan = feature_test_plan(root, slug)
    plan_path = None
    if plan.strip():
        target = feature_dir(root, slug) / "tests.md"
        target.write_text(plan, encoding="utf-8")
        plan_path = target.relative_to(root).as_posix()
    report = merge(root, slug, force=True)
    return FinishReport(report, approved_now, plan_path, issues)


def refresh(root: Union[str, Path], paths: Iterable[str]) -> List[str]:
    """Stamp ``@updated`` and drop ``@draft`` on diagrams edited in place (small-change mode)."""
    root = Path(root).resolve()
    base = design_dir(root)
    done = []
    for rel in paths:
        rel = rel.replace("\\", "/").removeprefix(".mermaid/")
        target = base / rel
        if not target.is_file():
            raise FeatureError(f"diagram {rel!r} not found in .mermaid/")
        text = target.read_text(encoding="utf-8")
        new = re.sub(r"^%%\s*@draft:.*\n", "", _stamp(text), flags=re.M)
        if "@updated:" not in new:
            new = re.sub(r"^(%%\s*@type:.*)$", rf"\1\n%% @updated: {today()}", new, count=1, flags=re.M)
        if new != text:
            target.write_text(new, encoding="utf-8")
        done.append(rel)
    write_index(root)
    return done


def before_text(root: Union[str, Path], slug: str, rel: str) -> Optional[str]:
    """The main-design version of ``rel`` before this feature (snapshot after merge, live file before)."""
    snap = feature_dir(root, slug) / BEFORE_DIR / (rel + ".before")
    if snap.exists():
        text = snap.read_text(encoding="utf-8")
        return None if text == NEW_MARK else text
    main = design_dir(root) / rel
    return main.read_text(encoding="utf-8") if main.exists() else None
