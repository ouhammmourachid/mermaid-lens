# Context retrieval

`mermaid-py context "<topic>" [project_path]` answers "what should I read before working on <topic>?" using
only `.mermaid/manifest.json`. It never re-analyses the project and never calls an LLM or the network.

## Levels (progressive loading)

| Level | Flag | Contains | Typical size |
|---|---|---|---|
| 1 | `--level 1` | `.mermaid/index.md` (stack, diagram list, modules, entry points, unknowns) + best matches | ~1-2k tokens |
| 2 | default | relevant diagrams, source files (with lines), related module dependencies, key facts, decision records, known gaps, and the most relevant small diagram inline | ~0.5-1.5k tokens |
| 3 | `--level 3` | level 2 + source excerpts around the evidence lines | up to `--max-chars` |

Start at level 2. Use level 1 for orientation in a new repository. Use level 3 only when you are about to edit
the listed code and want to skip opening files one by one.

## Reading the output

```
Relevant architecture:      diagrams under .mermaid/ that contain the matching components
Relevant source:            file[:line]: why it matters (component kind + name)
Related dependencies:       modules that import / are imported by the relevant modules (blast radius)
Key facts:                  relationships with evidence (file:line) and VERIFIED / INFERRED
Decisions:                  ADRs that mention the matching components
Known gaps:                 UNKNOWN items relevant to the topic
WARNING: ... stale          files changed since analysis; verify in source or run `mermaid-py update`
```

## Options

- `--json`: machine-readable package (`diagrams`, `sources`, `dependencies`, `facts`, `decisions`, `unknowns`,
  `components`, `stale_files`, `estimated_tokens`, `text`).
- `--max-chars N`: hard output budget (default 6000, or `context_max_chars` in `.mermaid/config.json`).
- `--limit N`: items per section (default 8).
- `--tokens`: append an **estimated** token count (characters / 4). It is not actual Claude token usage.

## Matching

Topics are tokenised (camelCase/snake_case split, light stemming) and expanded with a small synonym table
(e.g. payment → charge/checkout/stripe, auth → login/token/jwt/session, job → task/worker/celery). Components
are scored on name, id, keywords, module, files and attributes (fields, task options such as `max_retries`),
weighted by how many query words they cover, then relevance spreads one hop along verified relations.

Good topics name a feature, model, route, task or module: `"payment retry"`, `"Order model"`,
`"checkout endpoint"`, `"email notifications"`, `"deploy pipeline"`.

If nothing matches, the output says so. Fall back to `--level 1`, then targeted Grep.
