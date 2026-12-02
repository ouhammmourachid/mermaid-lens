"""Project knowledge beyond the diagrams: rules (invariants), the glossary and past design decisions.

``.mermaid/rules.md``: one ``## R<n>: <rule>`` heading per invariant, then optional fields::

    ## R1: Every system action writes an audit event
    - tags: audit, activity, execute
    - code: core/audit/services.py:record_event
    - why: the Activity feed and support rely on it
    - scope: global            # returned for every task, not only matching ones

Glossary entries live in ``overview.md`` (section "Key concepts (glossary)") and/or ``.mermaid/glossary.md``::

    - **COD** (aka: cash on delivery, cash, payment): the default payment method

Terms and their aliases become per-project synonyms for ``mermaid-py context``.
Pure text parsing: no imports from the rest of the package.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

RULES = "rules.md"
GLOSSARY = "glossary.md"

RULE_HEAD_RE = re.compile(r"^##\s+(R[\w-]*)\s*[:.\-–—]\s*(.+?)\s*$")
RULE_FIELD_RE = re.compile(r"^\s*[-*]\s*(tags|code|why|scope|applies)\s*:\s*(.*)$", re.I)
GLOSS_RE = re.compile(
    r"^\s*[-*]\s*\*\*(?P<term>[^*]+?)\*\*\s*"
    r"(?:\((?:aka|also|a\.k\.a\.?|synonyms?)\s*:?\s*(?P<aka>[^)]*)\))?\s*"
    r"(?:[:—–-]\s*(?P<definition>.*))?$",
    re.I,
)

RULES_TEMPLATE = """# Rules: {system}

> Invariants every change must respect: the things a senior developer on this project would tell you
> before you touch the code. `mermaid-py context` returns the rules that apply to a task, and diagrams can
> point at them with `%% @rules: R1, R3`.
>
> Format: one `## R<n>: <rule in one sentence>` heading per rule, then optional lines
> `- tags:` (keywords), `- code:` (path or path:symbol that enforces/implements it), `- why:`,
> `- scope: global` (applies to every change). Keep each rule short and checkable.

## R1: TODO the most important invariant of this app
- tags: TODO
- code:
- why: TODO
"""


def _split(value: str) -> List[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


@dataclass
class Rule:
    id: str
    text: str
    tags: List[str] = field(default_factory=list)
    code: List[str] = field(default_factory=list)
    why: str = ""
    scope: str = "local"

    @property
    def is_global(self) -> bool:
        return self.scope.lower() in ("global", "all", "always")

    @property
    def todo(self) -> bool:
        return self.text.upper().startswith("TODO")

    def line(self) -> str:
        extra = f" (why: {self.why})" if self.why else ""
        code = f" [code: {', '.join(self.code)}]" if self.code else ""
        return f"{self.id}: {self.text}{extra}{code}"

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "text": self.text, "tags": self.tags, "code": self.code, "why": self.why,
                "scope": self.scope}


def parse_rules(text: Optional[str]) -> List[Rule]:
    rules: List[Rule] = []
    cur: Optional[Rule] = None
    for line in (text or "").splitlines():
        m = RULE_HEAD_RE.match(line)
        if m:
            cur = Rule(m.group(1), m.group(2))
            rules.append(cur)
            continue
        if line.startswith("#"):
            cur = None
            continue
        if cur is None:
            continue
        f = RULE_FIELD_RE.match(line)
        if f:
            key, value = f.group(1).lower(), f.group(2).strip()
            if key in ("tags", "applies"):
                cur.tags += [t.lower() for t in _split(value) if not t.upper().startswith("TODO")]
            elif key == "code":
                cur.code += _split(value)
            elif key == "why":
                cur.why = "" if value.upper().startswith("TODO") else value
            elif key == "scope":
                cur.scope = value or "local"
        elif line.strip() and not line.strip().startswith(">"):
            cur.why = (cur.why + " " + line.strip().lstrip("-* ")).strip()
    return [r for r in rules if not r.todo]


@dataclass
class Term:
    term: str
    aliases: List[str]
    definition: str

    def to_dict(self) -> Dict[str, Any]:
        return {"term": self.term, "aliases": self.aliases, "definition": self.definition}


def section(markdown: str, heading_word: str) -> str:
    """Body of the first ``##`` section whose heading contains ``heading_word`` (case-insensitive)."""
    out: List[str] = []
    inside = False
    for line in markdown.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = heading_word.lower() in line.lower()
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


def parse_glossary(overview: Optional[str], glossary: Optional[str]) -> List[Term]:
    terms: Dict[str, Term] = {}
    sources = [section(overview or "", "glossary") or section(overview or "", "concepts"), glossary or ""]
    for text in sources:
        for line in text.splitlines():
            m = GLOSS_RE.match(line)
            if not m:
                continue
            names = [n.strip() for n in re.split(r"\s*/\s*", m.group("term")) if n.strip()]
            if not names or names[0].upper().startswith("TODO"):
                continue
            aliases = names[1:] + _split(m.group("aka") or "")
            key = names[0].lower()
            if key in terms:
                terms[key].aliases = list(dict.fromkeys(terms[key].aliases + aliases))
            else:
                terms[key] = Term(names[0], aliases, (m.group("definition") or "").strip())
    return list(terms.values())


def glossary_names(terms: List[Term]) -> List[str]:
    return [n.lower() for t in terms for n in [t.term, *t.aliases]]


# --------------------------------------------------------------------------- decisions (feature design.md)
def decisions_excerpt(design_md: str, limit: int = 500) -> str:
    """The "Decisions" section of a feature's design.md (falls back to "Proposed design"), compacted."""
    body = re.sub(r"^---.*?\n---\n", "", design_md, flags=re.S)
    text = section(body, "decision") or section(body, "proposed design")
    lines = [l.strip() for l in text.splitlines()
             if l.strip() and not l.strip().upper().startswith(("TODO", "| TODO", "|---", "| DIAGRAM"))]
    out = " ".join(lines)
    return out if len(out) <= limit else out[: limit - 1].rsplit(" ", 1)[0] + "…"
