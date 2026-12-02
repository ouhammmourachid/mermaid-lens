"""``mermaid-py`` (alias ``mermaid-lens``): design-first architecture diagrams for AI coding agents.

    mermaid-py init [project_path]                 scaffold .mermaid/ + draft diagrams from code (ERD, states, C4)
    mermaid-py draft [project_path]                (re)generate draft diagrams from models/enums/compose/manifests
    mermaid-py types                               diagram catalog (what to draw, when, where)
    mermaid-py new <type> [name]                   create a diagram from a template
    mermaid-py index [project_path]                rebuild index.md + manifest.json
    mermaid-py context "topic" [project_path]      overview, rules, diagrams, decisions, code anchors for a task
    mermaid-py impact <file|symbol>... | --changed diagrams/rules/features that describe code
    mermaid-py refresh [diagram ...]               after an in-place diagram edit: stamp, validate, index
    mermaid-py status [project_path]               coverage, validity, stale diagrams, features
    mermaid-py validate [project_path]             structural (or --strict) validation + design review
    mermaid-py glossary [--write]                  domain terms missing from the glossary
    mermaid-py render [project_path]               SVG previews into .mermaid/rendered/
    mermaid-py view [project_path]                 one HTML page rendering the whole design (nothing uploaded)
    mermaid-py feature start|review|finish|tests|pr|new|list|diff|approve|reject|merge
    mermaid-py prime                               compact design primer (SessionStart hook)
    mermaid-py install-hooks                       add the prime + impact hooks to .claude/settings.json
    mermaid-py install-skill                       install the Claude Code skill
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from . import __version__
from .rendering import BACKENDS

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2
SCAFFOLD_DIRS = ["c4", "journeys", "flows", "states", "sequences", "data", "features", "notes"]


def _out(text: str = "") -> None:
    try:
        sys.stdout.write(text + "\n")
    except UnicodeEncodeError:  # legacy Windows consoles
        sys.stdout.write(text.encode("ascii", "replace").decode("ascii") + "\n")


def _err(text: str) -> None:
    sys.stderr.write(f"mermaid-py: {text}\n")


class UsageError(Exception):
    pass


def _project(path: Optional[str]) -> Path:
    root = Path(path or ".").expanduser().resolve()
    if not root.is_dir():
        raise UsageError(f"project path does not exist or is not a directory: {root}")
    return root


def _require_design(root: Path) -> Path:
    from .design import design_dir

    base = design_dir(root)
    if not base.is_dir():
        raise UsageError(f"no design in {base}; run `mermaid-py init {root}` first")
    return base


# --------------------------------------------------------------------------- commands
def cmd_init(args: argparse.Namespace) -> int:
    from . import graphify
    from .catalog import OVERVIEW_TEMPLATE, TYPES, default_path
    from .design import CONFIG, DEFAULT_CONFIG, OVERVIEW, design_dir, write_index
    from .knowledge import RULES, RULES_TEMPLATE

    root = _project(args.project_path)
    base = design_dir(root)
    created: List[str] = []
    for d in SCAFFOLD_DIRS:
        p = base / d
        if not p.exists():
            p.mkdir(parents=True)
            created.append(f"{d}/")
    system = args.name or root.name
    cfg = base / CONFIG
    if not cfg.exists():
        cfg.write_text(json.dumps({**DEFAULT_CONFIG, "system_name": system}, indent=2) + "\n", encoding="utf-8")
        created.append(CONFIG)
    ov = base / OVERVIEW
    if not ov.exists():
        ov.write_text(OVERVIEW_TEMPLATE.format(system=system), encoding="utf-8")
        created.append(OVERVIEW)
    readme = base / "notes" / "README.md"
    if not readme.exists():
        readme.write_text("Free-form notes. Never modified by mermaid-py.\n", encoding="utf-8")
    rules = base / RULES
    if not rules.exists():
        rules.write_text(RULES_TEMPLATE.format(system=system), encoding="utf-8")
        created.append(RULES)
    drafts = []
    if not args.no_draft:
        from .extractors import write_drafts

        drafts = [r for r in write_drafts(root, system) if r.status in ("created", "replaced")]
    design = write_index(root)
    g = graphify.info(root)
    plan = []
    for t in TYPES:
        if t.bootstrap and not design.by_type(t.key):
            plan.append({"type": t.key, "path": default_path(t), "purpose": t.purpose, "when": t.when})
    if args.json:
        _out(json.dumps({"design_dir": str(base), "created": created, "graphify": g, "bootstrap_plan": plan,
                         "drafts": [d.path for d in drafts], "existing_diagrams": len(design.diagrams)}, indent=1))
        return EXIT_OK
    _out(f"Design directory: {base}")
    _out("Created: " + (", ".join(created) if created else "nothing (already initialised)"))
    if g["available"]:
        _out(f"graphify: found {g['dir']}. Read GRAPH_REPORT.md / use `graphify query` to understand the code.")
    else:
        _out("graphify: not found (optional). Without it, read README/manifests/entry points to understand the app.")
    if drafts:
        _out(f"Drafted from code ({len(drafts)}): " + ", ".join(d.path for d in drafts))
        _out("  Review each draft (names, relation labels, state transitions), then `mermaid-py refresh <path>`.")
    _out(f"Existing diagrams: {len(design.diagrams)}")
    if plan:
        _out("Bootstrap plan (diagrams still to author):")
        for p in plan:
            _out(f"  - {p['type']:<13} {p['path']:<24} {p['purpose']}")
        _out("Create each with `mermaid-py new <type> [name]`, fill it in, then `mermaid-py validate && mermaid-py index`.")
    return EXIT_OK


def cmd_types(args: argparse.Namespace) -> int:
    from .catalog import TYPES, default_path

    if args.json:
        _out(json.dumps([{"type": t.key, "name": t.name, "mermaid": t.header, "path": default_path(t),
                          "purpose": t.purpose, "when": t.when, "bootstrap": t.bootstrap} for t in TYPES], indent=1))
        return EXIT_OK
    for t in TYPES:
        star = "*" if t.bootstrap else " "
        _out(f"{star} {t.key:<13} {t.header:<16} {default_path(t, None if t.default_file else '<name>'):<28} {t.purpose}")
        _out(f"  {'':<13} {'':<16} {'':<28} when: {t.when}")
    _out("* = part of the initial design set")
    return EXIT_OK


def cmd_new(args: argparse.Namespace) -> int:
    from .catalog import default_path, render_template, resolve
    from .design import design_dir, load_config

    root = _project(args.project)
    base = _require_design(root)
    try:
        dtype = resolve(args.type)
    except KeyError as exc:
        raise UsageError(str(exc).strip("'\"")) from None
    rel = args.path or default_path(dtype, args.name)
    if not rel.endswith(".mmd"):
        rel += ".mmd"
    target_base = base / "features" / args.feature if args.feature else base
    if args.feature and not target_base.is_dir():
        raise UsageError(f"no feature {args.feature!r}; create it with `mermaid-py feature new`")
    target = target_base / rel
    if target.exists() and not args.force:
        raise UsageError(f"{target} already exists (use --force to overwrite)")
    system = load_config(root).get("system_name") or root.name
    title = args.title or (f"{args.name} ({dtype.name})" if args.name else dtype.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_template(dtype, title, system=system, summary=args.summary or "",
                                      tags=args.tags or "", code=args.code or ""), encoding="utf-8")
    _out(str(target.relative_to(design_dir(root)).as_posix() if not args.feature else target.relative_to(base)))
    return EXIT_OK


def cmd_index(args: argparse.Namespace) -> int:
    from .design import write_index

    root = _project(args.project_path)
    _require_design(root)
    design = write_index(root)
    invalid = [d.path for d in design.diagrams if not d.valid]
    _out(f"Indexed {len(design.diagrams)} diagram(s), {len(design.features)} feature(s)"
         + (f"; INVALID: {', '.join(invalid)}" if invalid else ""))
    return EXIT_FAIL if invalid else EXIT_OK


def cmd_context(args: argparse.Namespace) -> int:
    from .context import ContextError, get_context

    root = _project(args.project_path)
    try:
        from .design import load_config

        use_graphify = args.graphify if args.graphify is not None else bool(load_config(root).get("context_graphify"))
        pkg = get_context(args.topic, root, level=args.level, max_chars=args.max_chars, limit=args.limit,
                          use_graphify=use_graphify, include_overview=not args.no_overview)
    except ContextError as exc:
        raise UsageError(str(exc)) from None
    if args.json:
        _out(json.dumps(pkg.to_dict(), indent=1, ensure_ascii=False))
        return EXIT_OK
    _out(pkg.text.rstrip())
    if args.tokens:
        _out(f"\n[≈ {pkg.token_estimate} tokens: rough estimate (characters ÷ 4), not actual Claude token usage]")
    return EXIT_OK


def cmd_status(args: argparse.Namespace) -> int:
    from .status import project_status

    root = _project(args.project_path)
    st = project_status(root)
    if args.json:
        _out(json.dumps(st, indent=1))
    elif not st["initialized"]:
        if not args.quiet_if_ok:
            _out(st["message"])
    elif args.brief:
        if not (args.quiet_if_ok and st["healthy"]):
            _out("mermaid-lens: " + st["summary"])
    else:
        _out(f"Design: {st['summary']}")
        _out("Diagrams by type: " + ", ".join(f"{k}={v}" for k, v in st["counts"].items() if v))
        for path, errs in st["invalid"].items():
            _out(f"  INVALID {path}: {errs[0]}")
        for path, reasons in st["stale"].items():
            _out(f"  STALE   {path}: {'; '.join(reasons)}")
        for path, issues in st["metadata_issues"].items():
            _out(f"  META    {path}: {', '.join(issues)}")
        for f in st["features"]:
            _out(f"  feature {f['slug']}: {f['status']}")
        g = st["graphify"]
        _out(f"graphify: {'available at ' + g['dir'] if g['available'] else 'not found'}")
    if args.check and st.get("initialized") and not st["healthy"]:
        return EXIT_FAIL
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    from .rendering import RenderError, get_renderer
    from .validation import errors, validate_directory

    root = _project(args.project_path)
    base = _require_design(root)
    results = validate_directory(base)
    strict: Dict[str, str] = {}
    note = None
    if args.strict:
        renderer, note = get_renderer(args.renderer or "auto")
        if renderer is None:
            raise UsageError(f"--strict needs a renderer: {note}")
        with tempfile.TemporaryDirectory(prefix="mermaid-lens-") as tmp:
            for rel, issues in results.items():
                if errors(issues):
                    continue
                try:
                    renderer.render_svg((base / rel).read_text(encoding="utf-8"), Path(tmp) / "x.svg")
                except RenderError as exc:
                    strict[rel] = str(exc)
    failed = {rel for rel, issues in results.items() if errors(issues)} | set(strict)
    from .checks import check_design
    from .design import scan

    review = {} if args.no_review else check_design(scan(root))
    if args.review_strict:
        failed |= set(review)
    if args.json:
        _out(json.dumps({"files": {r: [i.to_dict() for i in v] for r, v in results.items()}, "strict": strict,
                         "review": review, "valid": not failed}, indent=1))
    else:
        for rel, issues in results.items():
            _out(f"{'FAIL' if rel in failed else 'ok  '} {rel}")
            for issue in issues:
                _out(f"       {issue}")
            if rel in strict:
                _out(f"       ERROR renderer: {strict[rel]}")
            for msg in review.get(rel, []):
                _out(f"       REVIEW {msg}")
        mode = f"structural + {note}" if args.strict else "structural (use --strict to parse with Mermaid)"
        _out(f"{len(results) - len(failed)}/{len(results)} diagram(s) valid [{mode}]"
             + (f"; {sum(len(v) for v in review.values())} design review note(s)" if review else ""))
    return EXIT_FAIL if failed else EXIT_OK


def cmd_render(args: argparse.Namespace) -> int:
    from .design import scan
    from .rendering import RenderError, get_renderer, svg_path_for

    root = _project(args.project_path)
    base = _require_design(root)
    try:
        renderer, note = get_renderer(args.renderer or "auto")
    except RenderError as exc:
        raise UsageError(str(exc)) from None
    if renderer is None:
        _out(note)
        return EXIT_FAIL
    failed = 0
    for d in scan(root).diagrams:
        if args.only and d.path not in args.only:
            continue
        if not d.valid:
            _out(f"  skip {d.path} (invalid)")
            continue
        try:
            renderer.render_svg(d.text, svg_path_for(base, d.path))
            _out(f"  ok   rendered/{d.path[:-4]}.svg")
        except RenderError as exc:
            failed += 1
            _out(f"  FAIL {d.path}: {exc}")
    _out(f"Rendering: {note}")
    return EXIT_FAIL if failed else EXIT_OK


def cmd_feature(args: argparse.Namespace) -> int:
    from . import feature as feat

    root = _project(args.project)
    _require_design(root)
    try:
        if args.action == "new":
            if not args.name:
                raise UsageError('usage: mermaid-py feature new "<feature name>" [--from DIAGRAM ...]')
            path = feat.new_feature(root, args.name, args.from_ or [])
            _out(f"Created {path.relative_to(root).as_posix()}/design.md")
            for p in sorted(path.rglob("*.mmd")):
                _out(f"  proposal copy: {p.relative_to(root).as_posix()}")
            _out("Edit design.md and the proposal diagrams, then `mermaid-py feature diff "
                 f"{path.name}` and ask for approval.")
        elif args.action == "list":
            items = feat.list_features(root)
            if args.json:
                _out(json.dumps([f.to_dict() for f in items], indent=1))
            for f in items:
                _out(f"{f.slug:<28} {f.status:<12} {len(f.proposals)} proposal(s)  {f.name}")
            if not items:
                _out("no features in design")
        elif args.action == "diff":
            for rel, text in feat.diff(root, _slug(args)).items():
                _out(f"=== {rel}")
                _out(text.rstrip())
        elif args.action in ("approve", "reject"):
            f = feat.set_status(root, _slug(args), "approved" if args.action == "approve" else "rejected")
            _out(f"{f.slug}: {f.status}")
        elif args.action == "merge":
            rep = feat.merge(root, _slug(args), force=args.force)
            _out(f"Merged {rep.slug}: changed {rep.written or '-'}, created {rep.created or '-'}, "
                 f"deleted {rep.deleted or '-'}; status implemented")
        elif args.action == "start":
            _feature_start(root, args)
        elif args.action == "review":
            _feature_review(root, _slug(args), args.json)
        elif args.action == "finish":
            _feature_finish(root, _slug(args), args)
        elif args.action == "tests":
            from .testplan import feature_test_plan

            plan = feature_test_plan(root, _slug(args))
            _out(plan.rstrip() or "No behaviour change detected in the proposal diagrams.")
        elif args.action == "pr":
            from .pr import pr_description

            text = pr_description(root, _slug(args))
            if args.out:
                Path(args.out).write_text(text, encoding="utf-8")
                _out(f"Wrote {args.out}")
            else:
                _out(text.rstrip())
    except feat.FeatureError as exc:
        raise UsageError(str(exc)) from None
    return EXIT_OK


def _feature_start(root: Path, args: argparse.Namespace) -> None:
    from . import feature as feat
    from .context import get_context
    from .design import load_config

    if not args.name:
        raise UsageError('usage: mermaid-py feature start "<feature name>" [--from DIAGRAM ...]')
    path = feat.start(root, args.name, args.from_)
    f = feat.get_feature(root, path.name)
    _out(f"Started feature {f.slug}: .mermaid/{f.path}/design.md")
    _out("Proposal copies: " + (", ".join(f".mermaid/{f.path}/{p}" for p in f.proposals) or "none (add with "
                                 f"`mermaid-py new <type> <name> --feature {f.slug}`)"))
    _out(f"Next: edit the copies + design.md (incl. Decisions), then `mermaid-py feature review {f.slug}` and ask "
         "the user to approve.")
    if args.no_context:
        return
    cfg = load_config(root)
    pkg = get_context(args.name, root, level=2, use_graphify=bool(cfg.get("context_graphify")),
                      include_overview=not args.no_overview)
    _out("")
    _out(pkg.text.rstrip())


def _feature_review(root: Path, slug: str, as_json: bool) -> None:
    from . import feature as feat

    r = feat.review(root, slug)
    if as_json:
        _out(json.dumps(r.__dict__, indent=1))
        return
    _out(f"Feature {slug} [{r.status}]")
    if r.todo_sections:
        _out("design.md sections still TODO: " + ", ".join(r.todo_sections))
    for rel, errs in r.invalid.items():
        _out(f"INVALID {rel}: {errs[0]}")
    for rel, msgs in r.design_issues.items():
        for m in msgs:
            _out(f"REVIEW {rel}: {m}")
    for rel, text in r.diff.items():
        _out(f"=== {rel}")
        _out(text.rstrip())
    if r.test_plan:
        _out("")
        _out(r.test_plan.rstrip())
    _out("")
    _out("Show the user the diff and the design summary and STOP for approval. After approval: implement (write the "
         f"tests above), then `mermaid-py feature finish {slug} --approved`.")


def _feature_finish(root: Path, slug: str, args: argparse.Namespace) -> None:
    from . import feature as feat
    from .status import project_status

    rep = feat.finish(root, slug, approved=args.approved, force=args.force)
    m = rep.merge
    _out(f"{'Approved and merged' if rep.approved_now else 'Merged'} {slug}: changed {m.written or '-'}, "
         f"created {m.created or '-'}, deleted {m.deleted or '-'}; status implemented")
    if rep.test_plan_path:
        _out(f"Test plan: {rep.test_plan_path} (check every item is covered)")
    for rel, msgs in rep.design_issues.items():
        for msg in msgs:
            _out(f"REVIEW {rel}: {msg}")
    _out("Design: " + project_status(root)["summary"])
    _out("If the implementation touched new files, add them to the diagrams' @code (path or path:symbol).")


def _slug(args: argparse.Namespace) -> str:
    if not args.name:
        raise UsageError(f"usage: mermaid-py feature {args.action} <slug>")
    from .catalog import slugify

    return slugify(args.name)


def cmd_install_skill(args: argparse.Namespace) -> int:
    from .skill import SkillInstallError, install_skill

    try:
        dest = install_skill(scope="project" if args.project else "global",
                             project=Path(args.project).resolve() if args.project else None,
                             dest=Path(args.dest).resolve() if args.dest else None, force=args.force)
    except SkillInstallError as exc:
        _err(str(exc))
        return EXIT_FAIL
    _out(f"Installed Claude Code skill 'mermaid-lens' to {dest}")
    _out("Use it in Claude Code: /mermaid-lens init | feature <description> | explain <topic> | sync | status")
    return EXIT_OK


def cmd_draft(args: argparse.Namespace) -> int:
    from .design import load_config, write_index
    from .extractors import write_drafts

    root = _project(args.project_path)
    _require_design(root)
    results = write_drafts(root, load_config(root).get("system_name"), force=args.force, dry_run=args.dry_run)
    if not args.dry_run:
        write_index(root)
    if not results:
        _out("Nothing to draft: no models, status enums, compose file or manifests found.")
    for r in results:
        _out(f"  {r.status:<8} {r.path}")
    if any(r.status in ("created", "replaced") for r in results):
        _out("Review each draft, then `mermaid-py refresh <path>` (clears @draft).")
    return EXIT_OK


def cmd_refresh(args: argparse.Namespace) -> int:
    from . import feature as feat
    from . import gitutils
    from .status import project_status

    root = _project(args.project)
    _require_design(root)
    paths = list(args.diagrams or [])
    if not paths:
        out = gitutils._git(root, "status", "--porcelain", "--", ".mermaid") or ""
        paths = [l[3:].strip().strip('"') for l in out.splitlines()
                 if l[3:].strip().endswith(".mmd") and "/features/" not in l and l[:2].strip() != "D"]
    try:
        done = feat.refresh(root, paths)
    except feat.FeatureError as exc:
        raise UsageError(str(exc)) from None
    st = project_status(root)
    _out(f"Refreshed {len(done)} diagram(s)" + (f": {', '.join(done)}" if done else "") + f". {st['summary']}")
    for path, errs in st["invalid"].items():
        _out(f"  INVALID {path}: {errs[0]}")
    return EXIT_FAIL if st["invalid"] else EXIT_OK


def cmd_impact(args: argparse.Namespace) -> int:
    from . import impact as imp

    if args.hook:
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            return EXIT_OK
        msg = imp.hook_message(Path(args.project).resolve(), payload)
        if msg:
            _out(imp.hook_output(msg))
        return EXIT_OK
    root = _project(args.project)
    _require_design(root)
    targets = list(args.targets or [])
    if args.changed:
        from .gitutils import changes_since

        cs = changes_since(root, None)
        targets += [p for p in (cs.changed_paths if cs else []) if not p.startswith(".mermaid/")]
    if not targets:
        raise UsageError("usage: mermaid-py impact <file|path:symbol|symbol> ... (or --changed)")
    impacts = imp.impact(root, targets)
    if args.json:
        _out(json.dumps([i.to_dict() for i in impacts], indent=1))
    else:
        _out(imp.render([i for i in impacts if not (args.changed and i.empty)]) or "No changed file is described "
             "by the design.")
    return EXIT_OK


def cmd_glossary(args: argparse.Namespace) -> int:
    from .checks import _norm_tokens
    from .design import scan
    from .knowledge import GLOSSARY
    from .testplan import ER_ENTITY_RE, ER_REL_RE, _lines

    root = _project(args.project_path)
    design = scan(root)
    known = {tok for t in design.glossary for n in [t.term, *t.aliases] for tok in _norm_tokens(n)}
    candidates: Dict[str, str] = {}
    for d in design.diagrams:
        if d.type == "erd":
            for line in _lines(d.text):
                for m in (ER_ENTITY_RE.match(line.strip()), ER_REL_RE.match(line.strip())):
                    if m:
                        for name in ([m.group(1)] if m.re is ER_ENTITY_RE else [m.group(1), m.group(3)]):
                            candidates.setdefault(name.replace("_", " ").title(), f"entity in {d.path}")
        if d.type == "state":
            candidates.setdefault(d.title.replace(" lifecycle", ""), f"has a lifecycle ({d.path})")
    counts: Dict[str, int] = {}
    for d in design.diagrams:
        for t in d.tags:
            counts[t] = counts.get(t, 0) + 1
    for tag, n in counts.items():
        if n >= 2:
            candidates.setdefault(tag, f"tag on {n} diagrams")
    missing = {k: v for k, v in candidates.items() if not _norm_tokens(k) & known}
    _out(f"Glossary: {len(design.glossary)} term(s). Missing candidates: {len(missing)}")
    for k, v in sorted(missing.items()):
        _out(f"  - {k} ({v})")
    if args.write and missing:
        path = design.base / GLOSSARY
        text = path.read_text(encoding="utf-8") if path.exists() else (
            "# Glossary\n\n> Domain terms and the words people use for them. Aliases drive `mermaid-py context` "
            "matching.\n> Format: `- **Term** (aka: alias, alias): definition`\n")
        text = text.rstrip() + "\n\n## Candidates (fill in or delete)\n" + "".join(
            f"- **{k}** (aka: ): TODO ({v})\n" for k, v in sorted(missing.items()))
        path.write_text(text, encoding="utf-8")
        _out(f"Appended {len(missing)} candidate(s) to {path.relative_to(root).as_posix()}")
    return EXIT_OK


def cmd_prime(args: argparse.Namespace) -> int:
    from .hooks import prime

    root = _project(args.project_path)
    text = prime(root, max_chars=args.max_chars)
    if not text:
        if not args.quiet_if_missing:
            _out("No .mermaid/ design here. Run `/mermaid-lens init`.")
        return EXIT_OK
    _out(text)
    return EXIT_OK


def cmd_install_hooks(args: argparse.Namespace) -> int:
    from .hooks import install_hooks

    root = _project(args.project)
    try:
        path = install_hooks(root, local=args.local)
    except ValueError as exc:
        raise UsageError(str(exc)) from None
    _out(f"Hooks installed in {path}: SessionStart -> `mermaid-py prime`, PostToolUse(Write|Edit) -> "
         "`mermaid-py impact --hook`. Restart Claude Code to load them.")
    return EXIT_OK


def cmd_view(args: argparse.Namespace) -> int:
    from .view import write

    root = _project(args.project_path)
    _require_design(root)
    target, how = write(root, args.out, args.mermaid_js)
    _out(f"Wrote {target}")
    _out(f"mermaid.js: {how}")
    return EXIT_OK


# --------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mermaid-py", description="Design-first Mermaid architecture diagrams for "
                                "AI coding agents (C4, journeys, flows, states, sequences, ERD).")
    p.add_argument("--version", action="version", version=f"mermaid-lens {__version__}")
    sub = p.add_subparsers(dest="command", metavar="COMMAND")

    sp = sub.add_parser("init", help="scaffold .mermaid/ and print the bootstrap plan")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--name", help="system/product name used in templates")
    sp.add_argument("--no-draft", action="store_true", help="do not generate draft diagrams from code")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("draft", help="generate draft diagrams (ERD, states, C4) from code")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--force", action="store_true", help="regenerate existing drafts (never authored diagrams)")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_draft)

    sp = sub.add_parser("refresh", help="after editing diagrams in place: stamp @updated, clear @draft, index")
    sp.add_argument("diagrams", nargs="*", help="paths inside .mermaid/ (default: changed per git)")
    sp.add_argument("--project", default=".")
    sp.set_defaults(func=cmd_refresh)

    sp = sub.add_parser("impact", help="which diagrams/rules/features describe a file or symbol")
    sp.add_argument("targets", nargs="*")
    sp.add_argument("--changed", action="store_true", help="every file changed in the git working tree")
    sp.add_argument("--hook", action="store_true", help="Claude Code PostToolUse hook mode (JSON on stdin)")
    sp.add_argument("--project", default=".")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_impact)

    sp = sub.add_parser("glossary", help="domain terms missing from the glossary")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--write", action="store_true", help="append candidates to .mermaid/glossary.md")
    sp.set_defaults(func=cmd_glossary)

    sp = sub.add_parser("prime", help="compact design primer for a SessionStart hook")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--max-chars", type=int, default=3500)
    sp.add_argument("--quiet-if-missing", action="store_true")
    sp.set_defaults(func=cmd_prime)

    sp = sub.add_parser("install-hooks", help="add prime + impact hooks to .claude/settings.json")
    sp.add_argument("--project", default=".")
    sp.add_argument("--local", action="store_true", help="write .claude/settings.local.json instead")
    sp.set_defaults(func=cmd_install_hooks)

    sp = sub.add_parser("view", help="one HTML page rendering the whole design")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--out", help="output file (default .mermaid/rendered/view.html)")
    sp.add_argument("--mermaid-js", help="local mermaid.min.js to inline (fully offline page)")
    sp.set_defaults(func=cmd_view)

    sp = sub.add_parser("types", help="list diagram types, purposes and locations")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_types)

    sp = sub.add_parser("new", help="create a diagram from a template")
    sp.add_argument("type", help="c4-context, c4-container, c4-component, deployment, user-journey, flowchart, "
                                 "state, sequence, erd, class")
    sp.add_argument("name", nargs="?", help="diagram name (e.g. checkout, order) -> file name")
    sp.add_argument("--title")
    sp.add_argument("--summary")
    sp.add_argument("--tags")
    sp.add_argument("--code", help="comma separated code paths this diagram describes (for staleness checks)")
    sp.add_argument("--path", help="explicit path inside .mermaid/")
    sp.add_argument("--feature", metavar="SLUG", help="create inside a feature design folder")
    sp.add_argument("--project", default=".", help="project root (default: current directory)")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_new)

    sp = sub.add_parser("index", help="rebuild .mermaid/index.md and manifest.json")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.set_defaults(func=cmd_index)

    sp = sub.add_parser("context", help="overview + diagrams relevant to a topic")
    sp.add_argument("topic")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--level", type=int, choices=(1, 2, 3), default=2)
    sp.add_argument("--max-chars", type=int, default=None)
    sp.add_argument("--limit", type=int, default=5, help="max diagrams")
    sp.add_argument("--graphify", dest="graphify", action="store_true", default=None,
                    help="include `graphify query` output (default: config context_graphify, on)")
    sp.add_argument("--no-graphify", dest="graphify", action="store_false")
    sp.add_argument("--no-overview", action="store_true", help="omit overview.md (already in the session primer)")
    sp.add_argument("--tokens", action="store_true", help="append an estimated token count")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_context)

    sp = sub.add_parser("status", help="coverage, validity, stale diagrams, features")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--check", action="store_true", help="exit 1 when the design needs attention")
    sp.add_argument("--brief", action="store_true", help="one line (for hooks)")
    sp.add_argument("--quiet-if-ok", action="store_true", help="print nothing when healthy / not initialised")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("validate", help="validate every diagram (incl. feature proposals)")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--strict", action="store_true", help="also parse with a real Mermaid renderer")
    sp.add_argument("--renderer", choices=BACKENDS, default=None)
    sp.add_argument("--no-review", action="store_true", help="skip cross-diagram design review notes")
    sp.add_argument("--review-strict", action="store_true", help="fail when design review notes exist")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("render", help="render SVG previews into .mermaid/rendered/")
    sp.add_argument("project_path", nargs="?", default=".")
    sp.add_argument("--renderer", choices=BACKENDS, default=None)
    sp.add_argument("--only", action="append", metavar="DIAGRAM")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("feature", help="feature design workflow")
    sp.add_argument("action", choices=("start", "review", "finish", "tests", "pr", "new", "list", "diff", "approve",
                                       "reject", "merge"))
    sp.add_argument("name", nargs="?", help="feature name (new) or slug")
    sp.add_argument("--from", dest="from_", action="append", metavar="DIAGRAM",
                    help="existing diagram to copy into the proposal (repeatable)")
    sp.add_argument("--project", default=".")
    sp.add_argument("--force", action="store_true", help="merge without approval")
    sp.add_argument("--approved", action="store_true", help="finish: the user approved the proposal")
    sp.add_argument("--no-context", action="store_true", help="start: do not print the design context")
    sp.add_argument("--no-overview", action="store_true", help="start: omit overview.md from the context")
    sp.add_argument("--out", help="pr: write the description to a file")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_feature)

    sp = sub.add_parser("install-skill", help="install the mermaid-lens Claude Code skill")
    group = sp.add_mutually_exclusive_group()
    group.add_argument("--global", dest="global_", action="store_true", help="~/.claude/skills (default)")
    group.add_argument("--project", metavar="PATH")
    group.add_argument("--dest", metavar="DIR")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_install_skill)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return EXIT_USAGE
    try:
        return int(args.func(args) or 0)
    except UsageError as exc:
        _err(str(exc))
        return EXIT_USAGE
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else EXIT_USAGE
    except KeyboardInterrupt:
        _err("interrupted")
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
