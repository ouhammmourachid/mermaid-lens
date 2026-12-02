---
name: mermaid-lens
description: Design-first architecture for the current app. Author and maintain the diagrams a senior developer draws before building (C4 context/containers/components, user journeys, flowcharts, state machines, sequences, ERD) plus the app's rules and glossary in .mermaid/, and use them, not raw code exploration, as the primary way to understand the app. Use when asked to design, plan, or add a feature, before non-trivial changes, when onboarding to a repo, or when asked to explain or diagram the architecture. Arguments - init | feature <description> | explain <topic> | sync | status.
argument-hint: "init | feature <description> | explain <topic> | sync | status"
allowed-tools: Bash(mermaid-py:*), Bash(mermaid-lens:*), Bash(python3:*), Bash(graphify:*), Read, Write, Edit, Glob, Grep
---

# mermaid-lens: design-first architecture

`.mermaid/` is the app's design: `overview.md` (with the glossary), `rules.md` (invariants), small Mermaid
diagrams with metadata, and `features/` (proposals + past decisions). **Read it instead of exploring code,
design changes in it, respect its rules, then edit code.** The `mermaid-py` CLI does the bookkeeping in as few
calls as possible. If `mermaid-py` is missing, use `python3 scripts/mermaid_py.py ...` from this skill's base
directory, or ask the user to `pip install mermaid-lens`.

Cost is driven by the number of turns: prefer the compound commands below over many small calls.

## Commands (`$ARGUMENTS`)

- **`init`**: follow `references/bootstrap.md`. `mermaid-py init --name "<Product>"` scaffolds and **drafts ERD,
  state machines and C4 views from the code**; you review the drafts (names, relation labels, state
  transitions), write `overview.md` (glossary with `aka:` aliases), 3-8 rules in `rules.md`, the journeys,
  flows and sequences, then `mermaid-py refresh` + `mermaid-py validate`. Offer `mermaid-py install-hooks`.
- **`feature <description>`**: size it first (below), then follow `references/feature-workflow.md`.
- **`explain <topic>`**: `mermaid-py context "<topic>"`; answer from it. Open code only for details it lacks.
- **`sync`**: `mermaid-py status`; for each STALE diagram check the code (`mermaid-py impact --changed`,
  graphify), fix the diagram, `mermaid-py refresh <paths>`.
- **`status`** (or no argument): `mermaid-py status`; if not initialised, offer `init`.

## Size the change (decide before anything else)

- **Small**: stays inside one component; no new container, entity/field, state/transition, or external
  system. `mermaid-py context "<task>"` -> implement -> if behaviour shown in a diagram changed, edit that
  diagram in place -> `mermaid-py refresh <diagram>`. No proposal, no approval stop.
- **Large**: anything else. Design first, approve, implement:
  1. `mermaid-py feature start "<name>"` (creates the proposal, copies impacted diagrams, prints the context).
  2. Edit the copies and `design.md` (goal, proposed design, **Decisions**, impact). New diagram:
     `mermaid-py new <type> <name> --feature <slug>`.
  3. `mermaid-py feature review <slug>`: diff, design review notes, test plan. Fix REVIEW notes that are real,
     show the user the diff + summary and **stop for approval**.
  4. Implement and write the tests from the test plan.
  5. `mermaid-py feature finish <slug> --approved` (validates, merges, writes `tests.md`, re-indexes).
  Optional: `mermaid-py feature pr <slug>` for the pull-request description.

## Rules

1. **Context in one call.** `mermaid-py context "<task>"` (level 2 default) returns rules that apply, relevant
   diagrams, past decisions, code anchors and graphify hits. Add `--no-overview` when the session primer is
   already in context. Use `--level 3` only if a needed diagram was left out. Never load `graphify-out/graph.json`.
2. **Rules are law.** Every rule returned by `context` must hold in the design, the code and the tests. If a
   task requires breaking one, say so and ask; if you discover a new invariant, add it to `rules.md`.
3. **Know what you touch.** Before editing a file that matters, `mermaid-py impact <file>` lists the diagrams,
   rules and in-progress features that describe it (the PostToolUse hook does this automatically).
4. **Locate code with anchors first:** `@code` entries (`path` or `path:symbol`), then `graphify explain
   <symbol>` / `graphify query`, then narrow Grep. Keep `@code` precise when you add code.
5. **Don't re-litigate.** Past decisions returned by `context` stand unless the user asks to revisit them.
6. **Quality bar** (`references/authoring-guide.md`): one concern per diagram, <= ~25 nodes, real domain
   names, `@summary`, `@tags`, `@code`, `@updated`; decisions with a "no" branch; lifecycles with a way out.
7. **Truthful.** Draw what the app does (or the approved feature will do). Unknowns go to "Open questions".

## References (load only when needed)

- `references/feature-workflow.md`: large-change workflow details, test plans, PR text.
- `references/bootstrap.md`: `init`, drafts, rules and glossary.
- `references/authoring-guide.md`: how to draw well, metadata, rules/glossary formats.
- `references/diagram-catalog.md`: each diagram type and its Mermaid syntax.
