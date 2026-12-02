"""Design review checks across diagrams (offline, deterministic), like a senior reviewer's first pass.

Per diagram: a state with no way out, an unreachable state, a decision with a single branch, a
cross-boundary sequence without any failure path, journey steps with high friction, unknown ``@rules`` ids.
Across diagrams: a sequence participant that is not a C4 element, a state machine whose entity is not in
the ERD, ERD entities missing from the glossary. Findings are warnings ("REVIEW"), never hard errors.
"""

from __future__ import annotations

import re
from typing import Dict, List, Set

from .design import Design, parse_diagram
from .testplan import (C4_ELEM_RE, EDGE_RE, ER_ENTITY_RE, ER_REL_RE, JOURNEY_TASK_RE, NODE_DEF_RE, SEQ_BRANCH_RE,
                       SEQ_MSG_RE, STATE_RE, _lines)

FAILURE_WORDS = re.compile(r"\b(error|errors|fail|fails|failed|failure|reject|rejected|timeout|retry|invalid|"
                           r"denied|unauthori[sz]ed|refus\w*|4\d\d|5\d\d|exception)\b", re.I)


def _norm_tokens(text: str) -> Set[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    out = set()
    for t in re.split(r"[^A-Za-z0-9]+", text.lower()):
        if len(t) < 2 or t in {"the", "and", "of", "app", "service", "system"}:
            continue
        out.add(t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t)
    return out


def _state_issues(text: str) -> List[str]:
    out_edges: Dict[str, int] = {}
    in_edges: Dict[str, int] = {}
    states: Set[str] = set()
    final: Set[str] = set()
    for line in _lines(text)[1:]:
        m = STATE_RE.match(line)
        if m:
            a, b = m.group(1), m.group(2)
            for s in (a, b):
                if s != "[*]":
                    states.add(s)
            if b == "[*]":
                final.add(a)
            elif a != b:
                out_edges[a] = out_edges.get(a, 0) + 1
            if a != b:
                in_edges[b] = in_edges.get(b, 0) + 1
        else:
            d = re.match(r"^\s*state\s+(?:\"[^\"]*\"\s+as\s+)?([\w.]+)", line)
            if d:
                states.add(d.group(1))
    issues = []
    for s in sorted(states):
        if s not in final and not out_edges.get(s):
            issues.append(f"state {s} has no way out (add a transition or `{s} --> [*]`)")
        if not in_edges.get(s):
            issues.append(f"state {s} is unreachable (no transition leads to it)")
    return issues


def _flow_issues(text: str) -> List[str]:
    body = _lines(text)[1:]
    decisions: Dict[str, str] = {}
    for line in body:
        for m in NODE_DEF_RE.finditer(line):
            if m.group(2) in ("{", "{{"):
                decisions.setdefault(m.group(1), m.group(3).strip() or m.group(1))
    outgoing: Dict[str, int] = {}
    for line in body:
        pos = 0
        while True:
            m = EDGE_RE.search(line, pos)
            if not m:
                break
            outgoing[m.group(1)] = outgoing.get(m.group(1), 0) + 1
            pos = m.start(3)
    return [f'decision "{label}" has {outgoing.get(nid, 0)} branch(es); show the "no"/error path too'
            for nid, label in decisions.items() if outgoing.get(nid, 0) < 2]


def _sequence_issues(text: str) -> List[str]:
    participants: Set[str] = set()
    has_branch = has_failure = False
    for line in _lines(text)[1:]:
        if re.match(r"^\s*participant\s", line):
            participants.add(line.split()[1])
        if SEQ_BRANCH_RE.match(line):
            has_branch = True
        m = SEQ_MSG_RE.match(line)
        if m and (FAILURE_WORDS.search(m.group(3)) or re.search(r"--?x|--?\)", line)):
            has_failure = True
    if len(participants) >= 3 and not (has_branch or has_failure):
        return ["crosses several participants but shows no failure path (add `alt`/`break` for errors, timeouts or "
                "rejections)"]
    return []


def _journey_issues(text: str) -> List[str]:
    out = []
    for line in _lines(text)[1:]:
        m = JOURNEY_TASK_RE.match(line)
        if m and int(m.group(2)) <= 2:
            out.append(f'journey step "{m.group(1).strip()}" scores {m.group(2)}/5: high friction, worth a design fix')
    return out


def _sequence_participants(text: str) -> Dict[str, str]:
    out = {}
    for line in _lines(text)[1:]:
        m = re.match(r"^\s*participant\s+(\S+)(?:\s+as\s+(.+))?$", line)
        if m:
            out[m.group(1)] = (m.group(2) or m.group(1)).strip()
    return out


def check_texts(texts: Dict[str, str], design: Design) -> Dict[str, List[str]]:
    """Review findings for a set of diagrams (path -> text), e.g. the main design or main + proposals."""
    diagrams = {p: parse_diagram(t, p) for p, t in texts.items()}
    pool = {d.path: d for d in design.diagrams}  # cross-references resolve against the whole design
    pool.update(diagrams)
    findings: Dict[str, List[str]] = {}

    def add(path: str, msg: str) -> None:
        findings.setdefault(path, []).append(msg)

    c4_names: List[Set[str]] = []
    erd_entities: Set[str] = set()
    for d in pool.values():
        if d.type.startswith("c4") or d.type == "deployment":
            for line in _lines(d.text):
                m = C4_ELEM_RE.match(line)
                if m:
                    c4_names.append(_norm_tokens(m.group(3)) | _norm_tokens(m.group(2)))
        if d.type == "erd":
            for line in _lines(d.text):
                m = ER_ENTITY_RE.match(line.strip())
                if m:
                    erd_entities.add(m.group(1))
                r = ER_REL_RE.match(line.strip())
                if r:
                    erd_entities.update({r.group(1), r.group(3)})
    rule_ids = {r.id.upper() for r in design.rules}
    gloss = {tok for t in design.glossary for name in [t.term, *t.aliases] for tok in _norm_tokens(name)}
    entity_tokens = {e: _norm_tokens(e.replace("_", " ")) for e in erd_entities}

    for p, d in diagrams.items():
        text = d.text
        if d.type == "state":
            for msg in _state_issues(text):
                add(p, msg)
            stem = _norm_tokens(p.rsplit("/", 1)[-1].rsplit(".", 1)[0].replace("-", " "))
            if erd_entities and stem and not any(stem & toks for toks in entity_tokens.values()):
                add(p, f"lifecycle entity {' '.join(sorted(stem))!r} is not an entity in the ERD")
        elif d.type == "flowchart":
            for msg in _flow_issues(text):
                add(p, msg)
        elif d.type == "sequence":
            for msg in _sequence_issues(text):
                add(p, msg)
            if c4_names:
                for alias, label in _sequence_participants(text).items():
                    toks = _norm_tokens(label) or _norm_tokens(alias)
                    if toks and not any(toks & names for names in c4_names):
                        add(p, f'participant "{label}" is not a person/system/container/component in the C4 '
                               "diagrams")
        elif d.type == "user-journey":
            for msg in _journey_issues(text):
                add(p, msg)
        elif d.type == "erd" and design.glossary:
            missing = sorted(e for e, toks in entity_tokens.items() if toks and not toks & gloss)
            if missing:
                add(p, "entities missing from the glossary: " + ", ".join(missing))
        for rid in d.rules:
            if rid not in rule_ids:
                add(p, f"@rules references {rid}, which is not in rules.md")
    return findings


def check_design(design: Design) -> Dict[str, List[str]]:
    return check_texts({d.path: d.text for d in design.diagrams}, design)
