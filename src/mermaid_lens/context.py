"""Topic-based architecture context retrieval (no LLM, no network).

Progressive loading:

LEVEL 1  the compact ``index.md`` (plus the best matches' names when a topic is given)
LEVEL 2  relevant diagrams, source files, dependencies, decisions and key facts (default)
LEVEL 3  LEVEL 2 + source excerpts around the evidence lines

Only ``manifest.json`` (and, at level 3, the few referenced source files) is read;
the project is never re-analysed and ``.mermaid/`` is never loaded wholesale.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union

from .manifest import load_config, load_manifest, mermaid_dir

SYNONYMS: Dict[str, List[str]] = {
    "payment": ["pay", "billing", "charge", "checkout", "stripe", "invoice"],
    "pay": ["payment", "charge"],
    "billing": ["payment", "invoice", "subscription"],
    "retry": ["backoff", "attempt"],
    "auth": ["authentication", "login", "token", "jwt", "session", "oauth", "password", "signin"],
    "authentication": ["auth", "login", "token", "jwt", "session", "oauth"],
    "login": ["auth", "signin", "session", "token", "password"],
    "user": ["account", "customer", "profile"],
    "account": ["user", "profile"],
    "job": ["task", "worker", "celery", "queue", "background"],
    "task": ["job", "worker", "celery", "background", "queue"],
    "background": ["task", "job", "worker", "async", "queue"],
    "queue": ["broker", "task", "job", "worker"],
    "email": ["mail", "notification", "sendgrid", "smtp", "receipt"],
    "notification": ["email", "notify", "mail"],
    "database": ["db", "model", "table", "schema", "sql", "postgresql"],
    "db": ["database", "model", "table", "postgresql"],
    "model": ["table", "entity", "schema"],
    "schema": ["model", "table", "entity"],
    "deploy": ["docker", "infra", "ci", "pipeline", "container"],
    "deployment": ["docker", "infra", "ci", "pipeline", "container"],
    "infrastructure": ["docker", "infra", "aws", "terraform", "container"],
    "api": ["route", "endpoint", "view", "handler"],
    "endpoint": ["route", "api", "view"],
    "route": ["endpoint", "api", "url"],
    "order": ["checkout", "cart", "item"],
    "checkout": ["order", "payment", "cart"],
    "frontend": ["page", "ui", "component", "react", "next"],
    "ui": ["page", "component", "frontend"],
    "upload": ["s3", "storage", "file", "bucket"],
    "storage": ["s3", "bucket", "upload"],
    "cache": ["redis", "cached"],
    "test": ["tests", "testing", "pytest", "jest"],
    "fee": ["shipping", "cost", "price", "total"],
    "delivery": ["shipping"],
    "shipping": ["delivery"],
    "cart": ["basket", "checkout"],
    "price": ["total", "cost", "discount"],
    "total": ["price", "subtotal"],
    "cash": ["payment"],
    "translation": ["i18n", "locale", "language"],
    "i18n": ["translation", "locale", "language"],
}
STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "for", "on", "with", "how", "does", "do", "is", "are",
        "what", "where", "when", "add", "fix", "implement", "change", "update", "new", "feature", "flow", "work",
        "works", "into", "from", "by", "it", "this", "that", "we", "i"}
FIELD_WEIGHTS = {"name": 5.0, "id": 2.0, "keywords": 2.0, "group": 2.0, "files": 1.5, "attrs": 1.5}
KIND_BOOST = {"task": 1.2, "route": 1.1, "model": 1.1, "module": 1.0, "external": 0.9, "decision": 0.9,
              "auth": 1.1, "page": 1.0, "container": 0.7, "infra": 0.8, "ci": 0.6, "tests": 0.5,
              "entrypoint": 0.5, "database": 0.8, "queue": 0.9, "worker": 0.9}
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
    return [stem(t) for t in re.split(r"[^A-Za-z0-9]+", text) if len(t) > 1]


def _query_terms(topic: str) -> Dict[str, float]:
    terms: Dict[str, float] = {}
    for tok in tokenize(topic):
        if tok in STOP:
            continue
        terms[tok] = 1.0
    for tok in list(terms):
        for syn in SYNONYMS.get(tok, []):
            s = stem(syn)
            terms.setdefault(s, 0.45)
    return terms


def _flatten(value: Any, depth: int = 0) -> Iterable[str]:
    if depth > 3:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for v in value[:40]:
            yield from _flatten(v, depth + 1)
    elif isinstance(value, dict):
        for k, v in list(value.items())[:40]:
            yield str(k)
            yield from _flatten(v, depth + 1)


@dataclass
class Scored:
    score: float
    matched: Set[str] = field(default_factory=set)


def _score_fields(fields: Dict[str, Set[str]], terms: Dict[str, float]) -> Scored:
    score = 0.0
    matched: Set[str] = set()
    for term, weight in terms.items():
        best = 0.0
        for fname, tokens in fields.items():
            fw = FIELD_WEIGHTS.get(fname, 1.0)
            if term in tokens:
                best = max(best, fw)
            elif len(term) >= 4 and any(
                t.startswith(term) or (len(t) >= max(4, len(term) - 2) and term.startswith(t)) for t in tokens
            ):
                best = max(best, fw * 0.5)
        if best:
            score += best * weight
            if weight >= 1.0:
                matched.add(term)
    return Scored(score, matched)


def _component_fields(c: Dict[str, Any], comp_names: Dict[str, str]) -> Dict[str, Set[str]]:
    attrs = {k: v for k, v in c.get("attrs", {}).items() if k not in ("fields", "roles", "options", "call_chain")}
    attr_text = " ".join(_flatten(attrs))
    fields_text = " ".join(f.get("name", "") for f in c.get("attrs", {}).get("fields", [])[:20])
    opts = " ".join(c.get("attrs", {}).get("options", {}).keys()) if isinstance(c.get("attrs", {}).get("options"), dict) else ""
    return {
        "name": set(tokenize(c["name"])),
        "id": set(tokenize(c["id"])),
        "keywords": set(tokenize(" ".join(c.get("keywords", [])))),
        "group": set(tokenize(comp_names.get(c.get("group") or "", ""))),
        "files": set(tokenize(" ".join(c.get("files", [])[:10]))),
        "attrs": set(tokenize(attr_text + " " + fields_text + " " + opts)),
    }


@dataclass
class ContextPackage:
    topic: str
    level: int
    project: Dict[str, Any]
    fresh: bool
    stale_files: List[str]
    diagrams: List[Dict[str, Any]]
    sources: List[Dict[str, Any]]
    dependencies: List[Dict[str, Any]]
    decisions: List[Dict[str, Any]]
    facts: List[Dict[str, Any]]
    unknowns: List[Dict[str, Any]]
    components: List[Dict[str, Any]]
    index: Optional[str] = None
    diagram_source: Optional[Dict[str, str]] = None
    excerpts: List[Dict[str, Any]] = field(default_factory=list)
    text: str = ""
    truncated: bool = False

    @property
    def token_estimate(self) -> int:
        return math.ceil(len(self.text) / CHARS_PER_TOKEN)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "topic": self.topic,
            "level": self.level,
            "project": self.project,
            "fresh": self.fresh,
            "stale_files": self.stale_files,
            "diagrams": self.diagrams,
            "sources": self.sources,
            "dependencies": self.dependencies,
            "decisions": self.decisions,
            "facts": self.facts,
            "unknowns": self.unknowns,
            "components": self.components,
            "index": self.index,
            "diagram_source": self.diagram_source,
            "excerpts": self.excerpts,
            "truncated": self.truncated,
            "estimated_tokens": self.token_estimate,
            "estimated_tokens_note": "rough estimate (characters / 4), not actual Claude token usage",
        }


class ContextError(RuntimeError):
    pass


def _file_sha(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def get_context(topic: str, root: Union[str, Path] = ".", level: int = 2, max_chars: Optional[int] = None,
                limit: int = 8) -> ContextPackage:
    root = Path(root).resolve()
    manifest = load_manifest(root)
    if manifest is None:
        raise ContextError(f"No architecture manifest at {mermaid_dir(root)}. Run `mermaid-py init {root}` first.")
    if level not in (1, 2, 3):
        raise ContextError("level must be 1, 2 or 3")
    budget = max_chars or int(load_config(root).get("context_max_chars", 6000))
    comps = {c["id"]: c for c in manifest["components"]}
    names = {cid: c["name"] for cid, c in comps.items()}
    terms = _query_terms(topic)
    originals = {t for t, w in terms.items() if w >= 1.0}

    # ---- score components
    scored: Dict[str, Scored] = {}
    for cid, c in comps.items():
        s = _score_fields(_component_fields(c, names), terms)
        if s.score <= 0:
            continue
        coverage = len(s.matched) / max(1, len(originals))
        s.score *= (0.5 + coverage) * KIND_BOOST.get(c["kind"], 1.0)
        if c.get("verification") != "VERIFIED":
            s.score *= 0.85
        scored[cid] = s
    # propagate a little relevance across verified relations (1 hop)
    boosts: Dict[str, float] = defaultdict(float)
    for r in manifest["relations"]:
        for a, b in ((r["source"], r["target"]), (r["target"], r["source"])):
            if a in scored and b in comps and r["kind"] not in ("imports", "stored_in", "exposes", "executes"):
                boosts[b] += 0.15 * scored[a].score
    for cid, boost in boosts.items():
        if cid in scored:
            scored[cid].score += boost
        elif boost >= 1.0:
            scored[cid] = Scored(boost)
    ranked = sorted(scored.items(), key=lambda kv: (-kv[1].score, kv[0]))
    top = [cid for cid, _ in ranked[: max(limit * 2, 12)]]
    top_set = set(top)
    top_scores = {cid: s.score for cid, s in ranked}

    # ---- diagrams
    diagram_scores: List[Tuple[float, Dict[str, Any], List[str]]] = []
    for d in manifest["diagrams"]:
        hits = [cid for cid in d["components"] if cid in top_set]
        own = _score_fields({"name": set(tokenize(d["title"] + " " + d["path"])),
                             "attrs": set(tokenize(d["description"]))}, terms).score
        score = sum(top_scores.get(cid, 0) for cid in hits) / math.log(len(d["components"]) + 3) + own
        if score > 0:
            diagram_scores.append((score, d, hits))
    diagram_scores.sort(key=lambda x: (-x[0], x[1]["path"]))
    diagrams_out = []
    for score, d, hits in diagram_scores[:4]:
        shown = ", ".join(names[c] for c in sorted(hits, key=lambda c: -top_scores.get(c, 0))[:4])
        diagrams_out.append({
            "path": d["path"],
            "title": d["title"],
            "why": f"shows {shown}" if shown else f"title/description match ({d['title']})",
            "verified": d["verification"]["verified"],
            "inferred": d["verification"]["inferred"],
            "score": round(score, 2),
        })

    # ---- source files: evidence of matching components + files whose path/symbols match the topic
    file_scores: Dict[str, float] = defaultdict(float)
    file_reasons: Dict[str, List[str]] = defaultdict(list)
    file_lines: Dict[str, List[int]] = defaultdict(list)
    for cid in top:
        c = comps[cid]
        if c["kind"] == "module":  # modules contribute through dependencies, not by listing all their files
            continue
        if c["kind"] in ("container", "ci", "tests", "entrypoint", "database") and top_scores[cid] < 3:
            continue
        for ev in c.get("evidence", [])[:3]:
            f = ev["file"]
            file_scores[f] += top_scores[cid]
            label = f"{c['kind']} {c['name']}" + (f" (line {ev['line']})" if ev.get("line") else "")
            if label not in file_reasons[f]:
                file_reasons[f].append(label)
            if ev.get("line"):
                file_lines[f].append(ev["line"])
    for f, rec in manifest.get("files", {}).items():
        path_tokens = set(tokenize(f.rsplit(".", 1)[0]))
        sym_tokens = set(tokenize(" ".join(rec.get("symbols", []))))
        fs = _score_fields({"name": path_tokens, "keywords": sym_tokens}, terms)
        if fs.score < 1.0:
            continue
        coverage = len(fs.matched) / max(1, len(originals))
        file_scores[f] += fs.score * (0.5 + coverage) * 0.8
        hits = sorted(t for t in fs.matched)
        syms = [sym for sym in rec.get("symbols", []) if set(tokenize(sym)) & set(terms)][:3]
        why = (f"path matches {', '.join(hits)}" if hits else "path/symbols match related terms") + (
            f"; defines {', '.join(syms)}" if syms else "")
        file_reasons[f].append(why)
    sources_out = []
    for f, sc in sorted(file_scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]:
        sources_out.append({"file": f, "why": "; ".join(file_reasons[f][:3]), "lines": list(dict.fromkeys(file_lines[f]))[:6],
                            "score": round(sc, 2)})
    source_files = {s["file"] for s in sources_out}

    # ---- dependencies (module neighbours of the relevant modules)
    modules = manifest.get("modules", {})
    rel_modules: List[str] = []
    for cid in top:
        c = comps[cid]
        mid = cid if c["kind"] == "module" else c.get("group")
        if mid in modules and mid not in rel_modules:
            rel_modules.append(mid)
    for s in sources_out:
        mid = manifest["files"].get(s["file"], {}).get("module")
        if mid in modules and mid not in rel_modules:
            rel_modules.append(mid)
    deps_out = []
    seen_dep: Set[str] = set(rel_modules[:1])
    for mid in rel_modules[:3]:
        m = modules[mid]
        for dep in m["depends_on"]:
            if dep not in seen_dep:
                seen_dep.add(dep)
                deps_out.append({"module": names.get(dep, dep), "direction": "used by topic",
                                 "why": f"{names.get(mid, mid)} imports it"})
        for dep in m["dependents"]:
            if dep not in seen_dep:
                seen_dep.add(dep)
                deps_out.append({"module": names.get(dep, dep), "direction": "depends on topic",
                                 "why": f"imports {names.get(mid, mid)} (changes may affect it)"})
    deps_out = deps_out[:6]

    # ---- decisions
    decisions_out = []
    for cid in top:
        if comps[cid]["kind"] == "decision":
            decisions_out.append({"file": comps[cid]["files"][0] if comps[cid]["files"] else "", "title": comps[cid]["name"]})
    lead = set(top[:6])
    for r in manifest["relations"]:
        if r["kind"] == "concerns" and r["target"] in lead:
            c = comps.get(r["source"])
            if c and not any(d["title"] == c["name"] for d in decisions_out):
                decisions_out.append({"file": c["files"][0] if c["files"] else "", "title": c["name"]})
    decisions_out = decisions_out[:3]

    # ---- key facts (relations among top components)
    facts_out = []
    fact_keys: Set[Tuple[str, str, str]] = set()
    focus = set(top[:8])
    for r in sorted(manifest["relations"], key=lambda r: -(top_scores.get(r["source"], 0) + top_scores.get(r["target"], 0))):
        if r["kind"] in ("imports", "stored_in", "exposes", "concerns", "tests", "executes"):
            continue
        if r["source"] not in focus and r["target"] not in focus:
            continue
        key = (r["source"], r["target"], r["kind"])
        if key in fact_keys:
            continue
        fact_keys.add(key)
        ev = r["evidence"][0] if r.get("evidence") else None
        facts_out.append({
            "fact": f"{names.get(r['source'], r['source'])} {r['kind'].replace('_', ' ')} {names.get(r['target'], r['target'])}"
                    + (f" ({r['label']})" if r.get("label") and r["label"] not in r["kind"] else ""),
            "evidence": (f"{ev['file']}:{ev['line']}" if ev and ev.get("line") else (ev["file"] if ev else None)),
            "verification": r["verification"],
        })
        if len(facts_out) >= 10:
            break

    # ---- unknowns, freshness
    cats = {comps[c]["kind"] for c in top[:6]}
    unknowns_out = [u for u in manifest.get("unknowns", [])
                    if any(t in tokenize(u["category"] + " " + u["reason"]) for t in originals)
                    or (u["category"] == "database" and "model" in cats)][:3]
    stale = []
    for f in sorted(source_files):
        rec = manifest["files"].get(f)
        if rec is None:
            continue
        current = _file_sha(root / f)
        if current != rec.get("sha256"):
            stale.append(f + (" (deleted)" if current is None else " (modified since analysis)"))
    components_out = [{"id": cid, "name": names[cid], "kind": comps[cid]["kind"],
                       "verification": comps[cid]["verification"], "score": round(top_scores[cid], 2)}
                      for cid in top[:limit]]

    pkg = ContextPackage(
        topic=topic,
        level=level,
        project={k: manifest["project"].get(k) for k in ("name", "git_revision", "analyzed_at")},
        fresh=not stale,
        stale_files=stale,
        diagrams=diagrams_out,
        sources=sources_out,
        dependencies=deps_out,
        decisions=decisions_out,
        facts=facts_out,
        unknowns=unknowns_out,
        components=components_out,
    )
    base = mermaid_dir(root)
    if level == 1:
        index_path = base / "index.md"
        pkg.index = index_path.read_text(encoding="utf-8") if index_path.exists() else None
    if level >= 2:
        for d in diagrams_out[:3]:  # first relevant diagram that fits comfortably in the budget
            path = base / d["path"]
            if path.exists():
                text = path.read_text(encoding="utf-8")
                if len(text) < budget * 0.4:
                    pkg.diagram_source = {"path": d["path"], "mermaid": text}
                    break
    if level == 3:
        pkg.excerpts = _excerpts(root, sources_out, budget)
    pkg.text, pkg.truncated = _render_text(pkg, budget)
    return pkg


def _excerpts(root: Path, sources: List[Dict[str, Any]], budget: int) -> List[Dict[str, Any]]:
    out = []
    used = 0
    for s in sources[:5]:
        path = root / s["file"]
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        anchors = s["lines"][:2] or [1]
        for anchor in anchors:
            start = max(1, anchor - 3)
            end = min(len(lines), anchor + 14)
            snippet = "\n".join(f"{i:>4} | {lines[i - 1]}" for i in range(start, end + 1))
            if used + len(snippet) > budget * 0.5:
                return out
            used += len(snippet)
            out.append({"file": s["file"], "start": start, "end": end, "code": snippet})
    return out


def _render_text(pkg: ContextPackage, budget: int) -> Tuple[str, bool]:
    p = pkg.project
    fresh = "fresh" if pkg.fresh else "STALE"
    head = [f'Architecture context for "{pkg.topic}" (level {pkg.level}; {p.get("name")} @ '
            f'{(p.get("git_revision") or "no-git")[:10]}, analyzed {p.get("analyzed_at")}; {fresh})', ""]
    sections: List[List[str]] = []
    if pkg.level == 1 and pkg.index:
        sections.append(["Architecture index (.mermaid/index.md):", pkg.index.strip(), ""])
        if pkg.components:
            sections.append(["Best matches: " + ", ".join(f"{c['name']} ({c['kind']})" for c in pkg.components[:5]),
                             "Run with --level 2 for diagrams, files and dependencies.", ""])
        return _fit(head, sections, budget)
    if not pkg.components:
        sections.append([f'No architecture components match "{pkg.topic}".',
                         "Try a module, model, route or task name, or read .mermaid/index.md (--level 1).", ""])
        return _fit(head, sections, budget)
    if pkg.stale_files:
        sections.append(["WARNING: documentation may be stale for: " + ", ".join(pkg.stale_files[:5]),
                         "Run `mermaid-py update` or verify against the source before relying on it.", ""])
    if pkg.diagrams:
        sections.append(["Relevant architecture:"] + [
            f"- .mermaid/{d['path']}: {d['why']} [{d['verified']} verified / {d['inferred']} inferred]"
            for d in pkg.diagrams] + [""])
    if pkg.sources:
        sections.append(["Relevant source:"] + [
            f"- {s['file']}" + (f":{s['lines'][0]}" if s["lines"] else "") + f": {s['why']}" for s in pkg.sources] + [""])
    if pkg.dependencies:
        sections.append(["Related dependencies:"] + [
            f"- {d['module']}: {d['why']}" for d in pkg.dependencies] + [""])
    if pkg.facts:
        sections.append(["Key facts:"] + [
            f"- {f['fact']}" + (f" ({f['evidence']})" if f.get("evidence") else "") + f" [{f['verification']}]"
            for f in pkg.facts] + [""])
    if pkg.decisions:
        sections.append(["Decisions:"] + [f"- {d['file']}: {d['title']}" for d in pkg.decisions] + [""])
    if pkg.unknowns:
        sections.append(["Known gaps:"] + [f"- {u['category']}: {u['reason']}" for u in pkg.unknowns] + [""])
    if pkg.diagram_source:
        sections.append([f"Diagram {pkg.diagram_source['path']}:", "```mermaid",
                         pkg.diagram_source["mermaid"].strip(), "```", ""])
    if pkg.excerpts:
        block = ["Source excerpts:"]
        for e in pkg.excerpts:
            block += [f"{e['file']} (lines {e['start']}-{e['end']}):", "```", e["code"], "```"]
        sections.append(block + [""])
    nxt = "Next: open the first source file above"
    nxt += "; add --level 3 for code excerpts." if pkg.level < 3 else "."
    sections.append([nxt])
    return _fit(head, sections, budget)


def _fit(head: List[str], sections: List[List[str]], budget: int) -> Tuple[str, bool]:
    out = list(head)
    truncated = False
    for sec in sections:
        candidate = "\n".join(out + sec)
        if len(candidate) > budget:
            truncated = True
            remaining = budget - len("\n".join(out)) - 80
            if remaining > 200:
                text = "\n".join(sec)[:remaining].rsplit("\n", 1)[0]
                out.append(text)
            out.append(f"… (truncated to {budget} characters; raise --max-chars for more)")
            break
        out += sec
    return "\n".join(out).rstrip() + "\n", truncated
