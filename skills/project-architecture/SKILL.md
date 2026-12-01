---
name: project-architecture
description: Persistent, evidence-backed architecture documentation (.mermaid/ Mermaid diagrams + manifest) and targeted context retrieval for the current codebase. Use when starting work in an unfamiliar repository, BEFORE implementing a feature or fix (to find the relevant modules, files, diagrams and dependencies without broad exploration), after structural changes (new/removed modules, models, routes, tasks, services, integrations, infrastructure), or when asked to explain or diagram the architecture. Arguments - init | update | explain <topic> | status.
argument-hint: "init | update | explain <topic> | status"
allowed-tools: Bash(mermaid-py:*), Bash(mermaid-lens:*), Bash(python3:*), Bash(python:*), Read, Glob, Grep
---

# Project architecture

Maintains `.mermaid/` (diagrams, `index.md`, `manifest.json`, reports) for the current project and answers
"what do I need to read for X?" from it. All analysis is deterministic and local: no LLM or API key needed.

## Running the tool

Use `mermaid-py <command>` when it is on PATH. Otherwise run the script with the same name from this skill's
`scripts/` directory (relative to the skill base directory), e.g. `python3 scripts/get_context.py "topic"`.
If neither works, tell the user to `pip install mermaid-lens` and stop.

## Commands (`$ARGUMENTS`)

Read the first word of `$ARGUMENTS`:

- **`init`**: `mermaid-py init` (script: `build_manifest.py`). Then read **only** `.mermaid/index.md` and report:
  detected stack, diagrams generated, categories skipped and why, unknowns. Rendering needs local `mmdc`;
  never pass `--renderer ink` without the user's consent (it uploads diagram text to mermaid.ink).
- **`update`**: `mermaid-py update` (script: `build_manifest.py`). Summarise changed modules, regenerated
  diagrams and architectural changes from `.mermaid/reports/architecture-drift.md`.
- **`explain <topic>`**: `mermaid-py context "<topic>"` (script: `get_context.py`). Answer from the context
  package. Open the listed diagrams/files only as needed; use `--level 3` for source excerpts.
- **`status`**: `mermaid-py status` (script: `check_drift.py`). Report freshness and stale diagrams.
- No argument: run `status`; if not initialised, offer `init`.

If `.mermaid/manifest.json` is missing for `explain`/`status`, offer to run `init` first.

## Working rules

1. **Context first, exploration second.** Before implementing anything non-trivial, run
   `mermaid-py context "<feature or area>"` and start from the files it lists instead of searching broadly.
2. **Progressive loading.** Level 1 = `.mermaid/index.md`; level 2 = the context package (default);
   level 3 = source excerpts. Never read all of `.mermaid/` or the whole `manifest.json` into context.
3. **Respect verification levels.** VERIFIED facts were read from code/config; INFERRED facts (dashed nodes,
   dotted arrows, "(inferred)") must be confirmed in source before you rely on them; UNKNOWN means the tool
   could not tell, so investigate rather than assume.
4. **Distrust stale docs.** If context output says STALE or `status` lists changed files, verify against the
   source or run `update` first. The code is always the source of truth.
5. **Update after structural changes.** After adding/removing modules, models, routes, tasks, integrations,
   Docker/CI/cloud config, run `mermaid-py update` and mention impacted diagrams. Skip it for edits that only
   change function bodies.
6. **Do not hand-edit generated files** (they are overwritten); put notes in `.mermaid/notes/`.

## References (load only when needed)

- `references/context-retrieval.md`: context levels, output fields, JSON, token budget.
- `references/architecture-perspectives.md`: what each diagram shows and when it is generated.
- `references/source-analysis.md`: detected technologies, evidence model, limitations.
- `references/diagram-generation.md`: validation, rendering backends, update/drift, file safety, hooks.
