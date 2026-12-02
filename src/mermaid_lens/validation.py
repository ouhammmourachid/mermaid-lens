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
    elif dtype == "journey":
        issues += _journey(rest)
    elif dtype in ("stateDiagram", "stateDiagram-v2"):
        issues += _state(rest)
    elif dtype == "classDiagram":
        issues += _class(rest)
    elif dtype.startswith("C4"):
        issues += _c4(rest)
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


JOURNEY_TASK_RE = re.compile(r"^([^:]+):\s*(\d+)\s*(?::\s*(.+))?$")


def _journey(rest: List[Tuple[int, str]]) -> List[Issue]:
    issues: List[Issue] = []
    tasks = 0
    for ln, s in rest:
        if s.startswith(("title ", "section ", "accTitle", "accDescr")):
            continue
        m = JOURNEY_TASK_RE.match(s)
        if not m:
            issues.append(Issue("error", ln, f"journey line must be 'Task: score: Actor, ...' (got {s[:60]!r})"))
            continue
        tasks += 1
        if not 1 <= int(m.group(2)) <= 5:
            issues.append(Issue("error", ln, f"journey score must be 1-5 (got {m.group(2)})"))
        if not m.group(3):
            issues.append(Issue("warning", ln, "journey task has no actor"))
    if not tasks:
        issues.append(Issue("error", None, "journey has no tasks"))
    return issues


STATE_TRANSITION_RE = re.compile(r"^(\[\*\]|[\w.]+)\s*-->\s*(\[\*\]|[\w.]+)\s*(?::\s*.*)?$")


def _state(rest: List[Tuple[int, str]]) -> List[Issue]:
    issues: List[Issue] = []
    depth = 0
    in_note = False
    transitions = 0
    for ln, s in rest:
        if in_note:
            if s == "end note":
                in_note = False
            continue
        if s.startswith("note ") and ":" not in s:
            in_note = True
            continue
        if s.startswith("note "):
            continue
        if s.startswith("state ") and s.endswith("{"):
            depth += 1
            continue
        if s == "}":
            depth -= 1
            if depth < 0:
                issues.append(Issue("error", ln, "'}' without an open composite state"))
                depth = 0
            continue
        if s.startswith(("state ", "direction ", "classDef ", "class ", "accTitle", "accDescr")) or s in ("--",):
            continue
        if STATE_TRANSITION_RE.match(s):
            transitions += 1
            continue
        if re.match(r"^[\w.]+\s*:\s*.+$", s) or re.match(r"^[\w.]+$", s) or re.match(r"^[\w.]+:::[\w-]+$", s):
            continue
        issues.append(Issue("error", ln, f"cannot parse stateDiagram statement {s[:60]!r}"))
    if depth > 0:
        issues.append(Issue("error", None, "composite state block is never closed with '}'"))
    if in_note:
        issues.append(Issue("error", None, "note block is never closed with 'end note'"))
    if not transitions:
        issues.append(Issue("warning", None, "state diagram has no transitions"))
    return issues


CLASS_REL_RE = re.compile(r"^[\w~<>,]+\s*(\"[^\"]*\"\s*)?(<\|--|--\|>|\*--|--\*|o--|--o|-->|<--|--|\.\.>|<\.\.|\.\.\|>|<\|\.\.|\.\.)"
                          r"\s*(\"[^\"]*\"\s*)?[\w~<>,]+\s*(:.*)?$")


def _class(rest: List[Tuple[int, str]]) -> List[Issue]:
    issues: List[Issue] = []
    depth = 0
    for ln, s in rest:
        if depth:
            if s == "}":
                depth -= 1
            continue
        if re.match(r"^class\s+[\w~<>,]+(\[\"[^\"]*\"\])?\s*\{$", s):
            depth += 1
            continue
        if re.match(r"^class\s+[\w~<>,]+", s) or s.startswith(("<<", "note", "direction ", "classDef ", "style ",
                                                                   "click ", "link ", "callback ", "namespace ")):
            continue
        if s == "}":
            continue  # namespace close
        if CLASS_REL_RE.match(s) or re.match(r"^[\w~]+\s*:\s*.+$", s):
            continue
        issues.append(Issue("error", ln, f"cannot parse classDiagram statement {s[:60]!r}"))
    if depth:
        issues.append(Issue("error", None, "class body is never closed with '}'"))
    return issues


C4_ELEMENTS = {
    "Person", "Person_Ext", "System", "System_Ext", "SystemDb", "SystemDb_Ext", "SystemQueue", "SystemQueue_Ext",
    "Container", "Container_Ext", "ContainerDb", "ContainerDb_Ext", "ContainerQueue", "ContainerQueue_Ext",
    "Component", "Component_Ext", "ComponentDb", "ComponentDb_Ext", "ComponentQueue", "ComponentQueue_Ext",
}
C4_BOUNDARIES = {"Boundary", "Enterprise_Boundary", "System_Boundary", "Container_Boundary", "Deployment_Node",
                 "Node", "Node_L", "Node_R"}
C4_RELS = {"Rel", "BiRel", "Rel_U", "Rel_Up", "Rel_D", "Rel_Down", "Rel_L", "Rel_Left", "Rel_R", "Rel_Right",
           "Rel_Back", "RelIndex"}
C4_STYLE = {"UpdateElementStyle", "UpdateRelStyle", "UpdateLayoutConfig", "UpdateBoundaryStyle", "AddElementTag",
            "AddRelTag"}
C4_CALL_RE = re.compile(r"^(\w+)\((.*)\)\s*(\{)?$")


def _c4_args(text: str) -> List[str]:
    args, cur, quoted = [], "", False
    for ch in text:
        if ch == '"':
            quoted = not quoted
        if ch == "," and not quoted:
            args.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        args.append(cur.strip())
    return args


def _c4(rest: List[Tuple[int, str]]) -> List[Issue]:
    issues: List[Issue] = []
    depth = 0
    aliases = set()
    rels: List[Tuple[int, str, str]] = []
    for ln, s in rest:
        if s.startswith("title "):
            continue
        if s == "}":
            depth -= 1
            if depth < 0:
                issues.append(Issue("error", ln, "'}' without an open boundary"))
                depth = 0
            continue
        if s.count('"') % 2:
            issues.append(Issue("error", ln, "unbalanced double quotes"))
            continue
        m = C4_CALL_RE.match(s)
        if not m:
            issues.append(Issue("error", ln, f"cannot parse C4 statement {s[:60]!r}"))
            continue
        fn, args, brace = m.group(1), _c4_args(m.group(2)), m.group(3)
        if fn in C4_BOUNDARIES:
            if not brace:
                issues.append(Issue("error", ln, f"{fn} must open a block with '{{'"))
            else:
                depth += 1
            if args:
                aliases.add(args[0])
        elif fn in C4_ELEMENTS:
            if len(args) < 2:
                issues.append(Issue("error", ln, f"{fn} needs at least (alias, label)"))
            elif args:
                aliases.add(args[0])
        elif fn in C4_RELS:
            if len(args) < 3:
                issues.append(Issue("error", ln, f"{fn} needs at least (from, to, label)"))
            else:
                rels.append((ln, args[0], args[1]))
        elif fn not in C4_STYLE:
            issues.append(Issue("error", ln, f"unknown C4 function {fn!r}"))
    if depth > 0:
        issues.append(Issue("error", None, "boundary block is never closed with '}'"))
    for ln, a, b in rels:
        for alias in (a, b):
            if alias not in aliases:
                issues.append(Issue("warning", ln, f"relationship references undefined element {alias!r}"))
    return issues


def errors(issues: List[Issue]) -> List[Issue]:
    return [i for i in issues if i.level == "error"]


def validate_file(path: Path) -> List[Issue]:
    return validate_script(path.read_text(encoding="utf-8"))


def validate_directory(mermaid_dir: Path) -> Dict[str, List[Issue]]:
    """Validate every diagram under ``.mermaid/`` (including feature proposals)."""
    results: Dict[str, List[Issue]] = {}
    for path in sorted(mermaid_dir.rglob("*.mmd")):
        rel = path.relative_to(mermaid_dir).as_posix()
        if rel.startswith("rendered/"):
            continue
        results[rel] = validate_file(path)
    return results
