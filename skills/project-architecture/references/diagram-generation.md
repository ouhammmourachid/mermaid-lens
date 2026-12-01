# Diagram generation, validation, rendering and updates

## Layout

```
.mermaid/
├── index.md                  LEVEL 1 summary (small; safe to read)
├── manifest.json             full index (components, relations, diagrams, modules, files): query, don't read whole
├── config.json               user settings (renderer, exclude globs, context_max_chars); never overwritten
├── architecture/ data/ workflows/ dependencies/   *.mmd diagrams
├── rendered/                 SVG previews (same sub-paths)
├── reports/generation-report.md   extractors, evidence, skipped diagrams, unknowns
├── reports/architecture-drift.md  what changed in the last update
└── notes/                    yours; never touched by the tool
```

## Construction & validation

Diagrams are built with mermaid-py (`FlowChart`, `ERDiagram`, `SequenceDiagram`) through builders that
guarantee unique, syntax-safe ids, escaped labels, subgraphs, deterministic output and node/edge budgets
(40 nodes / 80 edges; larger views are split by module or domain, never silently truncated).

`mermaid-py validate` runs offline structural checks (front matter, diagram type, balanced
subgraph/block `end`s, node ids, reserved words, quotes/brackets, ER attributes & cardinalities, sequence
messages). `--strict` additionally parses every diagram with a real Mermaid renderer. A generated diagram that
fails validation is not written; it is listed in the generation report.

## Rendering backends (`--renderer`)

| Backend | Where | Notes |
|---|---|---|
| `auto` (default) | local `mmdc` if it runs, else skip | never uploads anything |
| `mmdc` | local mermaid-cli (`npm i -g @mermaid-js/mermaid-cli`) | override with `MERMAID_LENS_MMDC` |
| `ink` | mermaid-py `Mermaid` → mermaid.ink, or self-hosted via `MERMAID_INK_SERVER` | **sends diagram text to that server**; ask the user first |
| `none` | no SVGs | |

SVG is the only rendered format. Unchanged diagrams are not re-rendered.

## Updates and drift

`mermaid-py update`:
1. detects changed files since the recorded git revision (committed, staged, unstaged, untracked; renames);
   falls back to content hashes outside git;
2. maps them to affected modules/diagrams via `manifest.json → files[*].module / diagrams`;
3. re-analyses (fast, local) and regenerates diagrams in memory;
4. writes only diagrams whose content changed (others stay byte-identical), removes obsolete ones,
   drops references to deleted/renamed files;
5. writes `reports/architecture-drift.md` (changed files, affected modules, predicted vs. actual diagram
   changes, components and relationships added/removed).

`mermaid-py status [--check] [--brief]` reports staleness without writing. `--check` exits 1 when stale (CI).

## File safety

Only files recorded in `manifest.json → generated_files` are ever overwritten or deleted, and only while
their content still matches the recorded hash. Hand-edited generated files and files the tool did not create
are kept (reported) unless `--force` is given. `notes/` and `config.json` are never written after creation.

## Optional hooks (disabled by default)

`templates/hooks.example.json` contains a SessionStart hook (one-line freshness notice) and a PostToolUse hook
on Write/Edit (cheap hash check, prints only when stale). Both run `mermaid-py status --brief
--quiet-if-fresh`, which never regenerates. Merge them into `.claude/settings.json` only if the user asks.
Do not add hooks that run `update` after every tool call.
