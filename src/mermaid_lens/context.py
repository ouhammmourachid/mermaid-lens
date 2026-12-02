"""Topic-based retrieval over the authored design diagrams (no LLM, no network).

LEVEL 1  overview.md + index.md (orientation)
LEVEL 2  overview (trimmed) + the most relevant diagrams, inlined within the budget (default)
LEVEL 3  overview + every relevant diagram in full (+ graphify query output with ``use_graphify``)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union

from . import graphify
from .design import INDEX, Design, Diagram, scan, split_ref
from .knowledge import Rule, Term, decisions_excerpt

# Generic software vocabulary only. Domain words (order, cod, campaign, ...) come from the project glossary
# (overview.md "Key concepts (glossary)" + .mermaid/glossary.md), so retrieval works for any domain.
SYNONYMS: Dict[str, List[str]] = {
    "auth": ["authentication", "login", "signup", "session", "token", "account", "permission"],
    "login": ["auth", "signin", "session", "account"],
    "signup": ["register", "onboarding", "account"],
    "permission": ["role", "access", "auth"],
    "account": ["user", "profile"],
    "user": ["account", "profile"],
    "search": ["filter", "query"],
    "notification": ["email", "sms", "push", "alert", "message"],
    "email": ["notification", "mail"],
    "alert": ["notification", "warning"],
    "warning": ["alert", "notification"],
    "payment": ["pay", "billing", "charge", "invoice"],
    "billing": ["payment", "invoice", "subscription"],
    "deploy": ["deployment", "hosting", "infra"],
    "translation": ["i18n", "language", "locale", "rtl"],
    "language": ["i18n", "translation", "locale", "rtl"],
    "status": ["state", "lifecycle"],
    "state": ["status", "lifecycle"],
    "schedule": ["cron", "job", "periodic", "daily"],
    "job": ["task", "worker", "queue", "cron"],
    "queue": ["job", "worker", "task"],
    "webhook": ["callback", "event", "integration"],
    "data": ["model", "schema", "entity", "database"],
    "model": ["schema", "entity", "data"],
    "audit": ["log", "activity", "history"],
    "api": ["endpoint", "route", "rest"],
    "ui": ["page", "screen", "component", "view"],
    "page": ["screen", "view", "ui"],
}
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "for", "on", "with", "how", "does", "do", "is", "are",
        "what", "where", "when", "add", "fix", "implement", "change", "update", "new", "feature", "we", "want",
        "it", "this", "that", "i", "into", "from", "by", "should", "need", "make"}
FIELD_WEIGHTS = {"title": 5.0, "tags": 4.0, "summary": 2.5, "path": 2.0, "labels": 1.5, "code": 1.0}
CHARS_PER_TOKEN = 4


def stem(word: str) -> str:
    w = word.lower()
    if len(w) > 5 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 5 and w.endswith("ing"):
        return w[:-3]
    if len(w) > 4 and w.endswith("ed") and not w.endswith("eed"):
        return w[:-2]
    if len(w) > 4 and w.endswith("es") and w[-3] in "sxz":
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def tokenize(text: str) -> List[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text))
    return [stem(t) for t in re.split(r"[^A-Za-z0-9؀-ۿ]+", text) if len(t) > 1]


def glossary_synonyms(glossary: Iterable[Term]) -> Dict[str, Set[str]]:
    """Each glossary term and its aliases are mutual synonyms (token level)."""
    out: Dict[str, Set[str]] = {}
    for t in glossary:
        group = {tok for name in [t.term, *t.aliases] for tok in tokenize(name) if tok not in STOP}
        for tok in group:
            out.setdefault(tok, set()).update(group - {tok})
    return out


def query_terms(topic: str, glossary: Iterable[Term] = ()) -> Dict[str, float]:
    terms: Dict[str, float] = {t: 1.0 for t in tokenize(topic) if t not in STOP}
    project = glossary_synonyms(glossary)
    for t in list(terms):
        for syn in project.get(t, ()):
            terms.setdefault(syn, 0.6)
        for syn in SYNONYMS.get(t, []):
            terms.setdefault(stem(syn), 0.4)
    return terms


def _score(fields: Dict[str, Set[str]], terms: Dict[str, float]) -> Tuple[float, Set[str]]:
    score, matched = 0.0, set()
    for term, weight in terms.items():
        best = 0.0
        for name, tokens in fields.items():
            fw = FIELD_WEIGHTS.get(name, 1.0)
            if term in tokens:
                best = max(best, fw)
            elif len(term) >= 4 and any(t.startswith(term) or (len(t) >= max(4, len(term) - 2) and term.startswith(t))
                                        for t in tokens):
                best = max(best, fw * 0.5)
        if best:
            score += best * weight
            matched.add(term)
    return score, matched


def diagram_fields(d: Diagram) -> Dict[str, Set[str]]:
    return {
        "title": set(tokenize(d.title)),
        "tags": set(tokenize(" ".join(d.tags))),
        "summary": set(tokenize(d.summary)),
        "path": set(tokenize(d.path.rsplit(".", 1)[0])),
        "labels": set(tokenize(" ".join(d.labels))),
        "code": set(tokenize(" ".join(d.code))),
    }


class ContextError(RuntimeError):
    pass


@dataclass
class ContextPackage:
    topic: str
    level: int
    diagrams: List[Dict[str, Any]]
    features: List[Dict[str, Any]]
    code_pointers: List[Dict[str, str]]
    stale: Dict[str, List[str]]
    graphify: Dict[str, Any]
    overview: Optional[str] = None
    index: Optional[str] = None
    sources: List[Dict[str, str]] = field(default_factory=list)
    rules: List[Dict[str, Any]] = field(default_factory=list)
    decisions: List[Dict[str, str]] = field(default_factory=list)
    graphify_output: Optional[str] = None
    text: str = ""
    truncated: bool = False

    @property
    def token_estimate(self) -> int:
        return math.ceil(len(self.text) / CHARS_PER_TOKEN)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "topic": self.topic, "level": self.level, "diagrams": self.diagrams, "features": self.features,
            "code_pointers": self.code_pointers, "stale": self.stale, "graphify": self.graphify,
            "rules": self.rules, "decisions": self.decisions,
            "overview": self.overview, "index": self.index, "sources": self.sources,
            "graphify_output": self.graphify_output, "truncated": self.truncated, "text": self.text,
            "estimated_tokens": self.token_estimate,
            "estimated_tokens_note": "rough estimate (characters / 4), not actual Claude token usage",
        }


def rank(design: Design, topic: str) -> List[Tuple[float, Diagram, Set[str]]]:
    terms = query_terms(topic, design.glossary)
    originals = {t for t, w in terms.items() if w >= 1.0}
    ranked = []
    for d in design.diagrams:
        score, matched = _score(diagram_fields(d), terms)
        if score <= 0:
            continue
        coverage = len(matched & originals) / max(1, len(originals))
        score *= 0.4 + coverage
        if not d.valid:
            score *= 0.5
        ranked.append((score, d, matched))
    ranked.sort(key=lambda x: (-x[0], x[1].path))
    return ranked


COMPACT_SKIP = re.compile(r"^\s*(%%|classDef\s|style\s|linkStyle\s|Update\w*Style\(|UpdateLayoutConfig\()")


def compact_mermaid(text: str) -> str:
    """Diagram source without front matter, metadata comments and styling (they are listed elsewhere)."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), 0)
        lines = lines[end + 1:]
    return "\n".join(l for l in lines if l.strip() and not COMPACT_SKIP.match(l))


def match_rules(design: Design, topic: str, diagrams: Iterable[Diagram]) -> List[Tuple[Rule, str]]:
    """Rules that apply: referenced by a relevant diagram, matching the topic, or global."""
    terms = query_terms(topic, design.glossary)
    out: Dict[str, Tuple[Rule, str]] = {}
    for d in diagrams:
        for rid in d.rules:
            r = design.rule(rid)
            if r and r.id not in out:
                out[r.id] = (r, f"via {d.path}")
    for r in design.rules:
        if r.id in out:
            continue
        score, matched = _score({"tags": set(tokenize(" ".join(r.tags))), "summary": set(tokenize(r.text))}, terms)
        if score >= 2.5:
            out[r.id] = (r, "matches " + ", ".join(sorted(matched)[:3]))
        elif r.is_global:
            out[r.id] = (r, "global")
    return list(out.values())


def match_features(design: Design, topic: str, diagram_paths: Set[str]) -> List[Tuple[Any, str]]:
    terms = query_terms(topic, design.glossary)
    found = []
    for f in design.features:
        design_md = design.base / f.path / "design.md"
        body = design_md.read_text(encoding="utf-8") if design_md.exists() else ""
        blob = " ".join([f.name, f.slug, " ".join(str(i) for i in f.meta.get("impacts") or [])])
        score, _ = _score({"title": set(tokenize(blob)), "summary": set(tokenize(decisions_excerpt(body, 2000)))},
                          terms)
        touches = diagram_paths & {str(i) for i in f.meta.get("impacts") or []}
        if score >= 2.5 or touches:
            found.append((f, body))
    return found


def get_context(topic: str, root: Union[str, Path] = ".", level: int = 2, max_chars: Optional[int] = None,
                limit: int = 5, use_graphify: bool = False, include_overview: bool = True) -> ContextPackage:
    from .status import stale_diagrams

    root = Path(root).resolve()
    if level not in (1, 2, 3):
        raise ContextError("level must be 1, 2 or 3")
    design = scan(root)
    if not design.diagrams and not design.overview:
        raise ContextError(f"No design diagrams in {design.base}. Run `/mermaid-lens init` "
                           f"(or `mermaid-py init {root}` and author the diagrams) first.")
    budget = max_chars or int(design.config.get("context_max_chars", 8000))
    ranked = rank(design, topic)[:limit]
    stale = stale_diagrams(root, design)
    diagrams = [{
        "path": d.path, "title": d.title, "type": d.type, "summary": d.summary,
        "why": "matches " + ", ".join(sorted(matched)[:5]), "score": round(score, 2),
        "stale": stale.get(d.path, []), "draft": bool(d.draft),
    } for score, d, matched in ranked]
    paths = {d["path"] for d in diagrams}
    features, decisions = [], []
    for f, body in match_features(design, topic, paths):
        features.append(f.to_dict())
        if f.status in ("implemented", "rejected", "approved"):
            excerpt = decisions_excerpt(body)
            if excerpt:
                decisions.append({"feature": f.name, "path": f.path, "status": f.status, "decision": excerpt})
    pointers: List[Dict[str, str]] = []
    for _, d, _ in ranked:
        for ref in d.code:
            if ref not in {p["ref"] for p in pointers}:
                path, symbol = split_ref(ref)
                pointers.append({"ref": ref, "from": d.path, "path": path, "symbol": symbol or ""})
    rules = [{**r.to_dict(), "reason": why} for r, why in match_rules(design, topic, [d for _, d, _ in ranked])]
    for r in rules:
        for ref in r["code"]:
            if ref not in {p["ref"] for p in pointers}:
                path, symbol = split_ref(ref)
                pointers.append({"ref": ref, "from": f"rules.md {r['id']}", "path": path, "symbol": symbol or ""})
    g_info = graphify.info(root)
    pkg = ContextPackage(topic, level, diagrams, features, pointers[:14],
                         {p: r for p, r in stale.items() if p in paths}, g_info, rules=rules, decisions=decisions)
    overview = (design.overview or "") if include_overview else ""
    if level == 1:
        pkg.overview = overview
        idx = design.base / INDEX
        pkg.index = idx.read_text(encoding="utf-8") if idx.exists() else None
    else:
        pkg.overview = overview if level == 3 or len(overview) < budget * 0.3 else overview[: int(budget * 0.3)]
        if use_graphify and g_info.get("available"):
            pkg.graphify_output = graphify.query(root, topic, budget=1500)
        head, _ = _render(pkg, 10 ** 9)  # everything but the diagram sources: sources fill what is left
        room = budget - len(head) - 60
        for _, d, _ in ranked:
            src = d.text if level == 3 else compact_mermaid(d.text)
            cost = len(src) + len(d.path) + 25
            if level == 2 and cost > room:
                continue
            pkg.sources.append({"path": d.path, "mermaid": src})
            room -= cost
    if level == 1 and use_graphify and g_info.get("available"):
        pkg.graphify_output = graphify.query(root, topic, budget=1500)
    pkg.text, pkg.truncated = _render(pkg, budget if level < 3 else max(budget, 10 ** 9))
    return pkg


def _render(pkg: ContextPackage, budget: int) -> Tuple[str, bool]:
    lines = [f'Design context for "{pkg.topic}" (level {pkg.level})', ""]
    if pkg.level == 1:
        if pkg.overview:
            lines += ["## .mermaid/overview.md", pkg.overview.strip(), ""]
        if pkg.index:
            lines += ["## .mermaid/index.md", pkg.index.strip(), ""]
        if pkg.diagrams:
            lines += ["Best matches: " + ", ".join(d["path"] for d in pkg.diagrams), ""]
        return _fit(lines, budget)
    if pkg.overview:
        lines += ["## Overview (.mermaid/overview.md)", pkg.overview.strip(), ""]
    if pkg.rules:
        lines.append("## Rules that apply (.mermaid/rules.md): respect these in design, code and tests")
        lines += [f"- {r['id']}: {r['text']}" + (f" (why: {r['why']})" if r["why"] else "") for r in pkg.rules]
        lines.append("")
    if pkg.diagrams:
        lines.append("## Relevant diagrams")
        for d in pkg.diagrams:
            stale = f"  ⚠ STALE: {'; '.join(d['stale'])}" if d["stale"] else ""
            draft = "  ✎ DRAFT (generated, unreviewed)" if d.get("draft") else ""
            lines.append(f"- .mermaid/{d['path']} ({d['type']}): {d['summary'] or d['title']} [{d['why']}]"
                         f"{stale}{draft}")
        lines.append("")
    else:
        lines += [f'No diagram matches "{pkg.topic}". Read the overview and index (--level 1); if this area '
                  "is not designed yet, design it before coding.", ""]
    if pkg.decisions:
        lines.append("## Past decisions (do not re-litigate without a reason)")
        lines += [f"- {d['feature']} [{d['status']}] ({d['path']}/design.md): {d['decision']}" for d in pkg.decisions]
        lines.append("")
    open_features = [f for f in pkg.features if f["status"] in ("proposed", "approved")]
    if open_features:
        lines.append("## Features in progress")
        lines += [f"- .mermaid/{f['path']}/design.md: {f['name']} [{f['status']}]" for f in open_features]
        lines.append("")
    if pkg.code_pointers:
        lines.append("## Code anchors (path[:symbol], from @code / rules)")
        lines += [f"- {p['ref']} (via {p['from']})" for p in pkg.code_pointers]
        lines.append("")
    lines.append("## Next steps")
    lines.append("- Small change (inside one component; no new container, entity, state or external system): "
                 "implement, update the diagram in place, then `mermaid-py refresh <diagram>`.")
    from_args = " ".join(f"--from {d['path']}" for d in pkg.diagrams[:3])
    lines.append(f'- Larger change: mermaid-py feature start "{pkg.topic}" {from_args}'.rstrip())
    if pkg.graphify_output:
        lines.append("- Code locations: see the graphify section below; `graphify explain <symbol>` for one symbol")
    elif pkg.graphify.get("available"):
        lines.append(f'- Locate code: graphify query "{pkg.topic}" --budget 1500  (graphify-out/ detected)')
    else:
        lines.append("- Locate code: no graphify-out/ found; use the code anchors above, then Grep/Read narrowly")
    lines.append("")
    if pkg.graphify_output:
        lines += ["## graphify query", pkg.graphify_output.strip()[:3000], ""]
    for s in pkg.sources:
        lines += [f"## {s['path']}", "```mermaid", s["mermaid"].strip(), "```", ""]
    return _fit(lines, budget)


def _fit(lines: List[str], budget: int) -> Tuple[str, bool]:
    text = "\n".join(lines).rstrip() + "\n"
    if len(text) <= budget:
        return text, False
    cut = text[: budget - 120].rsplit("\n", 1)[0]
    return cut + f"\n… (truncated to {budget} characters; use --max-chars or --level 3 for more)\n", True
