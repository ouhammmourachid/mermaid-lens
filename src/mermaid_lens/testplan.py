"""Test plan from a design change: every new or removed behaviour in a proposal becomes a test to write.

Facts are extracted per diagram type (state transitions, flowchart branches, sequence messages and branches,
ERD entities/fields/relations, journey steps, C4 relations); the plan is ``new - old`` (tests to add) plus
``old - new`` (behaviour that must now be rejected or removed). Deterministic, no LLM.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from .validation import detect_type

Facts = Dict[str, str]  # stable key -> human test hint

STATE_RE = re.compile(r"^\s*(\[\*\]|[\w.]+)\s*-->\s*(\[\*\]|[\w.]+)\s*(?::\s*(.*))?$")
NODE_DEF_RE = re.compile(r"([A-Za-z0-9_][\w-]*)\s*(\(\[|\[\[|\[\(|\(\(|\[/|\[\\|\{\{|\[|\(|\{|>)\s*\"?([^\]\)\}\"]*)\"?")
EDGE_RE = re.compile(r"([A-Za-z0-9_][\w-]*)(?:\s*(?:\(\[|\[\[|\[\(|\(\(|\[/|\[\\|\{\{|\[|\(|\{|>)[^\]\)\}]*[\]\)\}/\\]+)?"
                     r"\s*(?:-{2,}>|-\.+->|={2,}>|-{2,}|-\.+-)\s*(?:\|([^|]*)\|)?\s*"
                     r"([A-Za-z0-9_][\w-]*)")
SEQ_PART_RE = re.compile(r"^\s*(?:participant|actor)\s+(\S+)(?:\s+as\s+(.+))?$")
SEQ_MSG_RE = re.compile(r"^\s*([^\s:>+\-][^:>]*?)\s*(?:-->>|->>|-->|->|--x|-x|--\)|-\))\s*[+\-]?([^:]+?)\s*:\s*(.*)$")
SEQ_BRANCH_RE = re.compile(r"^\s*(alt|else|opt|break|critical|option)\b\s*(.*)$")
ER_ENTITY_RE = re.compile(r"^\s*([A-Za-z_][\w-]*)\s*(?:\[[^\]]*\])?\s*\{\s*$")
ER_ATTR_RE = re.compile(r"^\s*([A-Za-z_][\w\-\[\]()]*)\s+([A-Za-z_*][\w-]*)")
ER_REL_RE = re.compile(r"^\s*([A-Za-z_][\w-]*)\s*([|}o][|o{]?(?:--|\.\.)[|o{}]+)\s*([A-Za-z_][\w-]*)\s*:\s*\"?([^\"]*)\"?")
C4_ELEM_RE = re.compile(r"^\s*(Person|System|Container|Component)(?:Db|Queue)?(?:_Ext)?\(\s*(\w+)\s*,\s*\"([^\"]*)\"")
C4_REL_RE = re.compile(r"^\s*(?:Bi)?Rel(?:_\w+)?\(\s*(\w+)\s*,\s*(\w+)\s*,\s*\"([^\"]*)\"")
JOURNEY_SECTION_RE = re.compile(r"^\s*section\s+(.+)$")
JOURNEY_TASK_RE = re.compile(r"^\s*([^:]+):\s*(\d)\s*(?::\s*(.*))?$")


def _lines(text: str) -> List[str]:
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), 0)
        lines = lines[end + 1:]
    return [l for l in lines if l.strip() and not l.strip().startswith("%%")]


def _state(text: str) -> Facts:
    out: Facts = {}
    for line in _lines(text)[1:]:
        m = STATE_RE.match(line)
        if not m:
            continue
        a, b, ev = m.group(1), m.group(2), (m.group(3) or "").strip()
        if a == "[*]":
            out[f"init:{b}"] = f'a new record starts in state {b}' + (f' ("{ev}")' if ev else "")
        elif b == "[*]":
            out[f"final:{a}"] = f"{a} is a final state: no further transitions are accepted"
        else:
            out[f"t:{a}>{b}"] = f"transition {a} → {b}" + (f' on "{ev}"' if ev else "") + \
                                " (allowed, side effects happen, and it is rejected from other states)"
    return out


def _flow(text: str) -> Facts:
    body = _lines(text)[1:]
    labels: Dict[str, str] = {}
    decisions = set()
    for line in body:
        for m in NODE_DEF_RE.finditer(line):
            nid, shape, label = m.group(1), m.group(2), m.group(3).strip()
            if label and nid not in labels:
                labels[nid] = label
            if shape in ("{", "{{"):
                decisions.add(nid)
    out: Facts = {}
    for line in body:
        if line.strip().startswith(("subgraph", "end", "click", "classDef", "class ", "style")):
            continue
        pos = 0
        while True:
            m = EDGE_RE.search(line, pos)
            if not m:
                break
            a, label, b = m.group(1), (m.group(2) or "").strip(), m.group(3)
            la, lb = labels.get(a, a), labels.get(b, b)
            if a in decisions:
                out[f"b:{a}>{b}:{label}"] = f'when "{la}" is {label or "taken"} → {lb}'
            else:
                out[f"e:{a}>{b}"] = f"after {la} → {lb}"
            pos = m.start(3)
    for nid, label in labels.items():
        if nid in decisions:
            out[f"d:{nid}"] = f'decision "{label}": cover every branch'
    return out


def _sequence(text: str) -> Facts:
    names: Dict[str, str] = {}
    out: Facts = {}
    for line in _lines(text)[1:]:
        p = SEQ_PART_RE.match(line)
        if p:
            names[p.group(1)] = (p.group(2) or p.group(1)).strip()
            continue
        b = SEQ_BRANCH_RE.match(line)
        if b:
            cond = b.group(2).strip() or b.group(1)
            out[f"br:{b.group(1)}:{cond}"] = f'scenario branch "{cond}" (including its failure/edge path)'
            continue
        m = SEQ_MSG_RE.match(line)
        if m:
            a, c, msg = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
            if a == c:
                out[f"self:{a}:{msg}"] = f"{names.get(a, a)} does: {msg}"
            else:
                out[f"m:{a}>{c}:{msg}"] = f'{names.get(a, a)} → {names.get(c, c)}: "{msg}"'
    return out


def _erd(text: str) -> Facts:
    out: Facts = {}
    entity: Optional[str] = None
    for line in _lines(text)[1:]:
        s = line.strip()
        if entity:
            if s == "}":
                entity = None
                continue
            m = ER_ATTR_RE.match(s)
            if m:
                out[f"f:{entity}.{m.group(2)}"] = f"{entity}.{m.group(2)} ({m.group(1)}) is stored, migrated and " \
                                                  "validated"
            continue
        m = ER_ENTITY_RE.match(s)
        if m:
            entity = m.group(1)
            out.setdefault(f"ent:{entity}", f"entity {entity} exists (model + migration)")
            continue
        r = ER_REL_RE.match(s)
        if r:
            a, card, b, label = r.groups()
            out[f"r:{a}>{b}"] = f"{a} {card} {b} ({label}): cardinality and delete behaviour"
            out.setdefault(f"ent:{a}", f"entity {a} exists (model + migration)")
            out.setdefault(f"ent:{b}", f"entity {b} exists (model + migration)")
    return out


def _journey(text: str) -> Facts:
    out: Facts = {}
    section = ""
    for line in _lines(text)[1:]:
        s = JOURNEY_SECTION_RE.match(line)
        if s:
            section = s.group(1).strip()
            continue
        m = JOURNEY_TASK_RE.match(line)
        if m:
            task = m.group(1).strip()
            out[f"step:{section}:{task}"] = f'user can "{task}"' + (f" ({section})" if section else "") + \
                                            (" [friction: score ≤ 2, add a UX check]" if int(m.group(2)) <= 2 else "")
    return out


def _c4(text: str) -> Facts:
    names: Dict[str, str] = {}
    out: Facts = {}
    for line in _lines(text)[1:]:
        e = C4_ELEM_RE.match(line)
        if e:
            names[e.group(2)] = e.group(3)
            out[f"el:{e.group(2)}"] = f"{e.group(1).lower()} {e.group(3)} is wired up (smoke test)"
            continue
        r = C4_REL_RE.match(line)
        if r:
            a, b, label = r.groups()
            out[f"rel:{a}>{b}"] = f'{names.get(a, a)} → {names.get(b, b)}: "{label}" (contract/integration test)'
    return out


EXTRACTORS = {
    "stateDiagram-v2": _state, "stateDiagram": _state, "flowchart": _flow, "graph": _flow,
    "sequenceDiagram": _sequence, "erDiagram": _erd, "journey": _journey,
}


def facts(text: str) -> Facts:
    header = detect_type(text) or ""
    if header.startswith("C4"):
        return _c4(text)
    fn = EXTRACTORS.get(header)
    return fn(text) if fn else {}


def change_items(old: Optional[str], new: Optional[str]) -> Tuple[List[str], List[str]]:
    """(tests to add, behaviour removed) between two versions of one diagram."""
    before = facts(old) if old else {}
    after = facts(new) if new else {}
    added = [after[k] for k in after if k not in before]
    removed = [before[k] for k in before if k not in after and not k.startswith(("ent:", "el:", "d:"))]
    return added, removed


def feature_test_plan(root: Union[str, Path], slug: str) -> str:
    from .design import design_dir, scan
    from .feature import before_text, feature_dir, get_feature

    root = Path(root).resolve()
    feature = get_feature(root, slug)
    base, fdir = design_dir(root), feature_dir(root, slug)
    design = scan(root)
    sections: List[str] = []
    rule_ids: List[str] = []
    for rel in feature.proposals:
        new = (fdir / rel).read_text(encoding="utf-8")
        old = before_text(root, slug, rel)
        rule_ids += re.findall(r"R[\w-]+", (re.search(r"^%%\s*@rules\s*:(.*)$", new, re.M) or [None, ""])[1])
        added, removed = change_items(old, new)
        if not added and not removed:
            continue
        sections.append(f"## {rel}{' (new)' if old is None else ''}")
        sections += [f"- [ ] {a}" for a in added]
        sections += [f"- [ ] removed: {r}; assert it no longer happens" for r in removed]
        sections.append("")
    for rel in feature.meta.get("deleted") or []:
        if (base / str(rel)).exists():
            sections += [f"## {rel} (deleted)", "- [ ] remove or update the tests covering this diagram", ""]
    rules = [design.rule(r) for r in dict.fromkeys(rule_ids)]
    rules = [r for r in rules if r] + [r for r in design.rules if r.is_global and r.id not in rule_ids]
    if rules:
        sections += ["## Rules that must still hold"] + [f"- [ ] {r.id}: {r.text}" for r in rules] + [""]
    if not sections:
        return ""
    head = [f"# Test plan: {feature.name}", "",
            "> Generated by `mermaid-py feature tests` from the design change. Each unchecked item is a test to",
            "> write or update (unit, integration or e2e as fits). Delete items that are not testable.", ""]
    return "\n".join(head + sections)
