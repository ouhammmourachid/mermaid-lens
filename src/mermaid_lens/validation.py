"""Offline structural validation of Mermaid diagrams.

mermaid-py has no validator, and the reference parser is JavaScript. This
module performs fast, dependency-free structural checks for the diagram types
the generator emits (flowchart, erDiagram, sequenceDiagram) and basic checks
for all others. ``strict`` validation additionally parses each diagram with a
real Mermaid renderer (``mermaid_lens.rendering``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

KNOWN_TYPES = {
    "flowchart", "graph", "erDiagram", "sequenceDiagram", "classDiagram", "stateDiagram", "stateDiagram-v2",
    "pie", "journey", "gantt", "mindmap", "requirementDiagram", "gitGraph", "timeline", "quadrantChart",
    "sankey-beta", "xychart-beta", "block-beta", "architecture-beta", "packet-beta", "kanban",
    "C4Context", "C4Container", "C4Component", "C4Dynamic", "C4Deployment",
}
DIRECTIONS = {"TB", "TD", "BT", "RL", "LR"}
FLOW_RESERVED = {"end", "graph", "subgraph"}

NODE_OPEN = r"(\(\(\(|\[\[|\[\(|\(\(|\(\[|\[/|\[\\|\{\{|\[|\(|\{|>)"
NODE_RE = re.compile(r"^([A-Za-z0-9_][\w\-]*)\s*" + NODE_OPEN)
LINK_RE = re.compile(r"\s*(<?(?:-{2,}|-\.+-|={2,}|~{3,})(?:>|o|x)?|<?-\.+->?)(\|[^|]*\|)?\s*")
ID_RE = re.compile(r"^[A-Za-z0-9_][\w\-]*$")
ER_REL_RE = re.compile(
    r"^([A-Za-z_][\w\-]*)\s*(\|o|\|\||\}o|\}\||o\||o\{)(--|\.\.)(o\||\|\||o\{|\|\{|\}o|\}\|)\s*([A-Za-z_][\w\-]*)\s*:\s*(\"[^\"]*\"|[\w\-]+)\s*$"
)
ER_ATTR_RE = re.compile(r"^[A-Za-z_][\w\-\[\]()]*\s+[A-Za-z_*][\w\-]*(\s+(PK|FK|UK)(\s*,\s*(PK|FK|UK))*)?(\s+\"[^\"]*\")?$")
ER_ENTITY_RE = re.compile(r"^([A-Za-z_][\w\-]*)\s*(\[\"?[^\]]*\"?\])?\s*\{\s*$")
SEQ_ARROW = r"(-->>|->>|-->|->|--x|-x|--\)|-\)|<<->>|<<-->>)"
SEQ_MSG_RE = re.compile(r"^([^\s:>+\-][^:>]*?)\s*" + SEQ_ARROW + r"\s*[+\-]?([^:]+?)\s*:\s*(.*)$")
SEQ_PART_RE = re.compile(r"^(participant|actor)\s+([^\s]+)(\s+as\s+.+)?$")
SEQ_NOTE_RE = re.compile(r"^[Nn]ote\s+(left of|right of|over)\s+([^:]+):\s*.*$")
SEQ_BLOCKS = {"loop", "alt", "opt", "par", "critical", "break", "rect", "box"}


@dataclass
class Issue:
    level: str  # "error" | "warning"
    line: Optional[int]
    message: str

    def __str__(self) -> str:
        where = f"line {self.line}: " if self.line else ""
        return f"{self.level.upper()} {where}{self.message}"

    def to_dict(self) -> Dict[str, object]:
        return {"level": self.level, "line": self.line, "message": self.message}


def _strip_quoted(text: str) -> str:
    return re.sub(r'"[^"]*"', '""', text)


def _balanced(text: str) -> bool:
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: List[str] = []
    for ch in _strip_quoted(text):
        if ch in "([{":
            stack.append(ch)
        elif ch in pairs:
            if not stack or stack.pop() != pairs[ch]:
                return False
    return not stack


def _body(script: str) -> Tuple[List[Tuple[int, str]], List[Issue]]:
    """Strip front matter, directives and comments. Returns numbered lines + issues."""
    issues: List[Issue] = []
    lines = script.splitlines()
    start = 0
    if lines and lines[0].strip() == "---":
        try:
            end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        except StopIteration:
            return [], [Issue("error", 1, "front matter opened with '---' but never closed")]
        try:
            import yaml

            meta = yaml.safe_load("\n".join(lines[1:end]))
            if meta is not None and not isinstance(meta, dict):
                issues.append(Issue("error", 2, "front matter must be a YAML mapping"))
        except Exception as exc:  # noqa: BLE001
            issues.append(Issue("error", 2, f"front matter is not valid YAML: {exc.__class__.__name__}"))
        start = end + 1
    out: List[Tuple[int, str]] = []
    in_directive = False
    for i in range(start, len(lines)):
        raw = lines[i]
        s = raw.strip()
        if in_directive:
            if s.endswith("}%%"):
                in_directive = False
            continue
        if s.startswith("%%{"):
            in_directive = not s.endswith("}%%")
            continue
        if not s or s.startswith("%%"):
            continue
        out.append((i + 1, s))
    if in_directive:
        issues.append(Issue("error", None, "unterminated %%{ ... }%% directive"))
    return out, issues


def detect_type(script: str) -> Optional[str]:
    body, _ = _body(script)
    if not body:
        return None
    return body[0][1].split()[0]


def validate_script(script: str, max_nodes: int = 80) -> List[Issue]:
    body, issues = _body(script)
    if not body:
        issues.append(Issue("error", None, "diagram is empty"))
        return issues
    first_line, header = body[0]
    dtype = header.split()[0]
    if dtype not in KNOWN_TYPES:
        issues.append(Issue("error", first_line, f"unknown diagram type {dtype!r}"))
        return issues
    rest = body[1:]
    if not rest:
        issues.append(Issue("error", first_line, "diagram has a header but no content"))
        return issues
    if dtype in ("flowchart", "graph"):
        issues += _flowchart(header, rest, max_nodes)
    elif dtype == "erDiagram":
        issues += _er(rest)
    elif dtype == "sequenceDiagram":
        issues += _sequence(rest)
    else:
        for ln, s in rest:
            if not _balanced(s):
                issues.append(Issue("error", ln, "unbalanced brackets"))
        issues.append(Issue("warning", first_line, f"only basic checks are implemented for {dtype}"))
    return issues


def _flowchart(header: str, rest: List[Tuple[int, str]], max_nodes: int) -> List[Issue]:
    issues: List[Issue] = []
    parts = header.split()
    if len(parts) > 1 and parts[1] not in DIRECTIONS:
        issues.append(Issue("error", None, f"invalid flowchart direction {parts[1]!r}"))
    stack: List[int] = []
    defined: Dict[str, str] = {}
    referenced: List[Tuple[int, str]] = []
    class_defs = set()
    class_uses: List[Tuple[int, str]] = []
    subgraph_ids = set()
    for ln, s in rest:
        if s.count('"') % 2:
            issues.append(Issue("error", ln, "unbalanced double quotes"))
            continue
        if s.startswith("subgraph"):
            stack.append(ln)
            m = re.match(r'^subgraph\s+([A-Za-z0-9_][\w\-]*)\s*(\[\s*"[^"]*"\s*\]|\["?[^\]]*"?\])?\s*$', s)
            if m:
                subgraph_ids.add(m.group(1))
                if m.group(1).lower() in FLOW_RESERVED:
                    issues.append(Issue("error", ln, f"reserved word {m.group(1)!r} used as subgraph id"))
            elif not re.match(r'^subgraph\s+"[^"]*"\s*$', s):
                issues.append(Issue("error", ln, "malformed subgraph declaration"))
            continue
        if s == "end":
            if not stack:
                issues.append(Issue("error", ln, "'end' without matching 'subgraph'"))
            else:
                stack.pop()
            continue
        if s.startswith("direction "):
            if s.split()[1] not in DIRECTIONS:
                issues.append(Issue("error", ln, f"invalid direction {s.split()[1]!r}"))
            continue
        if s.startswith("classDef "):
            class_defs.add(s.split()[1])
            continue
        if s.startswith(("style ", "linkStyle ", "click ", "class ")):
            continue
        m = re.match(r"^([A-Za-z0-9_][\w\-]*):::([\w\-]+)$", s)
        if m:
            class_uses.append((ln, m.group(2)))
            referenced.append((ln, m.group(1)))
            continue
        if not _balanced(s):
            issues.append(Issue("error", ln, "unbalanced brackets in node or link"))
            continue
        pieces = LINK_RE.split(s)
        # LINK_RE.split yields [node, op, label, node, op, label, node...]
        nodes = pieces[0::3]
        if len(pieces) > 1 and any(not n.strip() for n in nodes):
            issues.append(Issue("error", ln, "link is missing a source or target node"))
            continue
        for chunk in nodes:
            chunk = chunk.strip()
            for part in [p.strip() for p in re.split(r"\s+&\s+", chunk)]:
                if not part:
                    continue
                node = NODE_RE.match(part)
                if node:
                    nid = node.group(1)
                    label = part[len(nid):].strip()
                    if nid.lower() in FLOW_RESERVED:
                        issues.append(Issue("error", ln, f"reserved word {nid!r} used as node id"))
                    if nid in defined and defined[nid] != label:
                        issues.append(Issue("warning", ln, f"node {nid!r} defined twice with different labels"))
                    defined.setdefault(nid, label)
                    if ":::" in label:
                        class_uses.append((ln, label.rsplit(":::", 1)[1]))
                elif ID_RE.match(part.split(":::")[0]):
                    referenced.append((ln, part.split(":::")[0]))
                    if part.split(":::")[0].lower() in FLOW_RESERVED:
                        issues.append(Issue("error", ln, f"reserved word {part!r} used as node id"))
                else:
                    issues.append(Issue("error", ln, f"cannot parse statement {part[:60]!r}"))
    for ln in stack:
        issues.append(Issue("error", ln, "'subgraph' is never closed with 'end'"))
    for ln, nid in referenced:
        if nid not in defined and nid not in subgraph_ids:
            issues.append(Issue("warning", ln, f"node {nid!r} is used but never declared with a label"))
    for ln, cls in class_uses:
        if cls not in class_defs:
            issues.append(Issue("warning", ln, f"class {cls!r} is used but not defined"))
    if len(defined) > max_nodes:
        issues.append(Issue("warning", None, f"{len(defined)} nodes; consider splitting (limit {max_nodes})"))
    return issues


def _er(rest: List[Tuple[int, str]]) -> List[Issue]:
    issues: List[Issue] = []
    entity: Optional[str] = None
    entities = set()
    for ln, s in rest:
        if entity is not None:
            if s == "}":
                entity = None
            elif not ER_ATTR_RE.match(s):
                issues.append(Issue("error", ln, f"invalid attribute in entity: {s[:60]!r}"))
            continue
        m = ER_ENTITY_RE.match(s)
        if m:
            entity = m.group(1)
            entities.add(entity)
            continue
        if s.endswith("{}") and ER_ENTITY_RE.match(s[:-1]):
            entities.add(s.split("{")[0].strip())
            continue
        if ER_REL_RE.match(s):
            continue
        if re.match(r"^[A-Za-z_][\w\-]*$", s):
            entities.add(s)
            continue
        issues.append(Issue("error", ln, f"cannot parse erDiagram statement {s[:60]!r}"))
    if entity is not None:
        issues.append(Issue("error", None, f"entity {entity!r} block is never closed"))
    return issues


def _sequence(rest: List[Tuple[int, str]]) -> List[Issue]:
    issues: List[Issue] = []
    stack: List[Tuple[int, str]] = []
    for ln, s in rest:
        word = s.split()[0]
        if word in SEQ_BLOCKS:
            stack.append((ln, word))
            continue
        if word == "end":
            if not stack:
                issues.append(Issue("error", ln, "'end' without an open block"))
            else:
                stack.pop()
            continue
        if word == "else":
            if not stack or stack[-1][1] not in ("alt", "critical"):
                issues.append(Issue("error", ln, "'else' outside alt/critical"))
            continue
        if word == "and":
            if not stack or stack[-1][1] != "par":
                issues.append(Issue("error", ln, "'and' outside par"))
            continue
        if word in ("activate", "deactivate", "autonumber", "title", "destroy", "create", "links", "link"):
            continue
        if SEQ_PART_RE.match(s) or SEQ_NOTE_RE.match(s):
            continue
        m = SEQ_MSG_RE.match(s)
        if m:
            if ";" in m.group(4) or "#" in m.group(4):
                issues.append(Issue("warning", ln, "message text contains ';' or '#', which Mermaid may misparse"))
            continue
        issues.append(Issue("error", ln, f"cannot parse sequenceDiagram statement {s[:60]!r}"))
    for ln, word in stack:
        issues.append(Issue("error", ln, f"'{word}' block is never closed with 'end'"))
    return issues


def errors(issues: List[Issue]) -> List[Issue]:
    return [i for i in issues if i.level == "error"]


def validate_file(path: Path) -> List[Issue]:
    return validate_script(path.read_text(encoding="utf-8"))


def validate_directory(mermaid_dir: Path) -> Dict[str, List[Issue]]:
    results: Dict[str, List[Issue]] = {}
    for path in sorted(mermaid_dir.rglob("*.mmd")):
        rel = path.relative_to(mermaid_dir).as_posix()
        if rel.startswith("rendered/"):
            continue
        results[rel] = validate_file(path)
    return results
