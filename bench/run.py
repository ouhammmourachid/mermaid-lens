#!/usr/bin/env python3
"""A/B benchmark: Claude Code with and without the mermaid-lens skill, on your own repository.

For each task x variant x run it copies the repository into a scratch directory, prepares the variant
(baseline: no .mermaid/, no skill; skill: .mermaid/ + skill + hooks), runs one headless
``claude -p`` session, optionally runs a check command (tests), and records cost, tokens, turns and
duration from the stream-json result. The report gives the median per task and variant.

    python bench/run.py --repo ~/code/myapp --tasks bench/tasks.example.yaml --runs 3
    python bench/run.py ... --dry-run            # show the plan, spend nothing
    python bench/run.py --report bench/results/<stamp>   # re-print a report

Costs real money (a feature task is ~$3-4 per run). The source repository is never modified.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

HEAVY = {"node_modules", ".venv", "venv", ".next", "dist", "build", "__pycache__", ".pytest_cache", "coverage"}
DEFAULT_VARIANTS = {
    "baseline": {"design": False, "skill": False, "hooks": False, "prefix": ""},
    "skill": {"design": True, "skill": True, "hooks": True,
              "prefix": "Use the mermaid-lens skill (the .mermaid/ design) before exploring code. "},
}
DEFAULT_TOOLS = ["Read", "Grep", "Glob", "Edit", "Write", "Skill", "Bash(mermaid-py:*)", "Bash(graphify:*)",
                 "Bash(python3:*)", "Bash(pytest:*)", "Bash(npm test:*)", "Bash(ls:*)", "Bash(git diff:*)",
                 "Bash(git status:*)"]


def copy_repo(src: Path, dest: Path) -> None:
    def ignore(dirpath: str, names: List[str]) -> List[str]:
        return [n for n in names if n in HEAVY or n == ".git"]

    shutil.copytree(src, dest, ignore=ignore, symlinks=True)
    for heavy in ("node_modules", ".venv", "venv"):  # share dependencies instead of copying them
        for p in src.rglob(heavy):
            if p.is_dir() and not any(part in HEAVY for part in p.relative_to(src).parts[:-1]):
                target = dest / p.relative_to(src)
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.symlink_to(p, target_is_directory=True)
    subprocess.run(["git", "init", "-q"], cwd=dest, check=False)
    subprocess.run(["git", "add", "-A"], cwd=dest, check=False, capture_output=True)
    subprocess.run(["git", "-c", "user.name=bench", "-c", "user.email=bench@example.invalid", "commit", "-qm",
                    "bench baseline"], cwd=dest, check=False, capture_output=True)


def prepare(dest: Path, variant: Dict[str, Any]) -> None:
    if not variant.get("design"):
        shutil.rmtree(dest / ".mermaid", ignore_errors=True)
    skill_dir = dest / ".claude" / "skills" / "mermaid-lens"
    if variant.get("skill"):
        subprocess.run(["mermaid-py", "install-skill", "--project", str(dest), "--force"], check=True,
                       capture_output=True)
    else:
        shutil.rmtree(skill_dir, ignore_errors=True)
    if variant.get("hooks"):
        subprocess.run(["mermaid-py", "install-hooks", "--project", str(dest)], check=True, capture_output=True)


def run_claude(cwd: Path, prompt: str, log: Path, cfg: Dict[str, Any]) -> None:
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--max-turns", str(cfg.get("max_turns", 120)), "--permission-mode", "acceptEdits",
           "--allowedTools", " ".join(cfg.get("allowed_tools", DEFAULT_TOOLS))]
    if cfg.get("model"):
        cmd += ["--model", cfg["model"]]
    env = {**os.environ, "ECC_GATEGUARD": "off"}
    with log.open("w") as out:
        subprocess.run(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, env=env,
                       timeout=cfg.get("timeout_s", 3600))


def summarize(log: Path) -> Dict[str, Any]:
    """Metrics from a stream-json log: cost, tokens, turns, duration, tool calls, tool output size."""
    result: Dict[str, Any] = {}
    tools: Dict[str, int] = {}
    tool_chars = 0
    for line in log.read_text(errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "result":
            result = ev
        elif ev.get("type") == "assistant":
            for block in ev.get("message", {}).get("content", []) or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tools[block["name"]] = tools.get(block["name"], 0) + 1
        elif ev.get("type") == "user":
            content = ev.get("message", {}).get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    c = block.get("content")
                    tool_chars += len(c) if isinstance(c, str) else len(json.dumps(c))
    usage = result.get("usage") or {}
    tokens = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                   "cache_read_input_tokens", "output_tokens"))
    return {"ok": bool(result) and not result.get("is_error"), "cost_usd": result.get("total_cost_usd"),
            "turns": result.get("num_turns"), "duration_s": round((result.get("duration_ms") or 0) / 1000, 1),
            "tokens": tokens, "output_tokens": usage.get("output_tokens"), "tool_calls": sum(tools.values()),
            "tool_output_chars": tool_chars, "tools": tools}


def check(cwd: Path, command: Optional[str]) -> Optional[bool]:
    if not command:
        return None
    proc = subprocess.run(command, cwd=cwd, shell=True, capture_output=True, text=True, timeout=1800)
    return proc.returncode == 0


def median(values: List[Optional[float]]) -> Optional[float]:
    vals = [v for v in values if isinstance(v, (int, float))]
    return round(statistics.median(vals), 3) if vals else None


def report(rows: List[Dict[str, Any]]) -> str:
    tasks = list(dict.fromkeys(r["task"] for r in rows))
    variants = list(dict.fromkeys(r["variant"] for r in rows))
    lines = ["| Task | Kind | Variant | Runs | Cost $ (median) | Tokens | Turns | Duration s | Check passed |",
             "|---|---|---|---|---|---|---|---|---|"]
    for t in tasks:
        for v in variants:
            rs = [r for r in rows if r["task"] == t and r["variant"] == v]
            if not rs:
                continue
            checks = [r["check"] for r in rs if r["check"] is not None]
            lines.append(f"| {t} | {rs[0]['kind']} | {v} | {len(rs)} | {median([r['cost_usd'] for r in rs])} | "
                         f"{median([r['tokens'] for r in rs])} | {median([r['turns'] for r in rs])} | "
                         f"{median([r['duration_s'] for r in rs])} | "
                         f"{f'{sum(checks)}/{len(checks)}' if checks else '-'} |")
    if len(variants) == 2:
        a, b = variants
        lines += ["", f"Median cost change {a} -> {b} per task:"]
        for t in tasks:
            ca = median([r["cost_usd"] for r in rows if r["task"] == t and r["variant"] == a])
            cb = median([r["cost_usd"] for r in rows if r["task"] == t and r["variant"] == b])
            if ca and cb:
                lines.append(f"- {t}: {ca} -> {cb} ({(cb - ca) / ca * 100:+.1f}%)")
    lines += ["", "One run varies by roughly ±10%; trust differences larger than that across 3+ runs."]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", help="repository to benchmark (must already contain an initialised .mermaid/)")
    p.add_argument("--tasks", help="YAML task file (see bench/tasks.example.yaml)")
    p.add_argument("--runs", type=int, default=None, help="runs per task and variant (default: file or 3)")
    p.add_argument("--only", action="append", help="task id(s) to run")
    p.add_argument("--out", default=str(Path(__file__).parent / "results"))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--report", metavar="RESULT_DIR", help="print the report of an earlier run")
    args = p.parse_args(argv)
    if args.report:
        rows = [json.loads(l) for l in (Path(args.report) / "runs.jsonl").read_text().splitlines() if l.strip()]
        print(report(rows))
        return 0
    if not (args.repo and args.tasks):
        p.error("--repo and --tasks are required")
    cfg = yaml.safe_load(Path(args.tasks).read_text()) or {}
    repo = Path(args.repo).expanduser().resolve()
    if not (repo / ".mermaid").is_dir():
        p.error(f"{repo} has no .mermaid/; run /mermaid-lens init there first (init cost is not benchmarked)")
    variants = cfg.get("variants") or DEFAULT_VARIANTS
    runs = args.runs or cfg.get("runs", 3)
    tasks = [t for t in cfg.get("tasks", []) if not args.only or t["id"] in args.only]
    plan = [(t, v, i) for t in tasks for v in variants for i in range(1, runs + 1)]
    print(f"{len(plan)} session(s): {len(tasks)} task(s) x {len(variants)} variant(s) x {runs} run(s)")
    if args.dry_run:
        for t, v, i in plan:
            print(f"  {t['id']:<24} {t.get('kind', '?'):<9} {v:<10} run {i}: {(variants[v].get('prefix', '') + t['prompt'])[:90]}")
        return 0
    if shutil.which("claude") is None or shutil.which("mermaid-py") is None:
        p.error("needs `claude` and `mermaid-py` on PATH")
    out = Path(args.out) / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    rows = []
    for t, v, i in plan:
        work = out / "work" / f"{t['id']}-{v}-{i}"
        copy_repo(repo, work)
        prepare(work, variants[v])
        log = out / f"{t['id']}-{v}-{i}.jsonl"
        print(f"-> {t['id']} / {v} / run {i}", flush=True)
        try:
            run_claude(work, variants[v].get("prefix", "") + t["prompt"], log, cfg)
        except subprocess.TimeoutExpired:
            print("   timeout")
        row = {"task": t["id"], "kind": t.get("kind", ""), "variant": v, "run": i, **summarize(log),
               "check": check(work, t.get("check"))}
        rows.append(row)
        with (out / "runs.jsonl").open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"   ${row['cost_usd']} {row['turns']} turns {row['tokens']} tokens check={row['check']}")
        if not cfg.get("keep_work"):
            shutil.rmtree(work, ignore_errors=True)
    text = report(rows)
    (out / "report.md").write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
