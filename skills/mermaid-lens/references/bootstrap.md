# Bootstrap: build the initial design set (`/mermaid-lens init`)

Goal: someone (or an agent) who has never seen the repo understands the product, its architecture and its
rules from `overview.md` + `rules.md` + ~8-15 diagrams, in a few thousand tokens.

## 1. Scaffold and draft (one call)
`mermaid-py init --name "<Product name>"` creates folders, `config.json`, `overview.md` and `rules.md`
templates, and **drafts diagrams from the code** (`--no-draft` to skip):
- `data/erd.mmd` (or `data/erd-<app>.mmd` when large) from Django/SQLAlchemy models and Prisma schemas;
- `states/<entity>.mmd` from status enums/choices (states only: transitions are unknown);
- `c4/containers.mmd`, `c4/context.mmd` from docker-compose and dependency manifests (SDKs → externals).
Drafts carry `%% @draft:`. It never overwrites authored diagrams. Re-run later with `mermaid-py draft`.

## 2. Understand the app (cheapest sources first)
1. graphify (if `graphify-out/` exists): `GRAPH_REPORT.md`, then `graphify query "<area>" --budget 1500`.
   Never load `graph.json`.
2. README / product docs, then manifests, route/page folders and entry points.
3. Read individual source files only to confirm a transition, rule or status value you are about to draw.

## 3. Review the drafts
- ERD: drop noise entities, give relations meaningful labels, keep ≤ ~25 entities per diagram.
- States: draw the transitions (`A --> B: event (who)`) and final states; this is the valuable part.
- C4: real labels and technologies, `Rel()` for real calls, purposes for externals.
Then `mermaid-py refresh <path>` for each reviewed draft (clears `@draft`).

## 4. Write overview.md, rules.md, the glossary
- `overview.md`: every section. Glossary lines `- **Term** (aka: words, people, use): definition`; aliases
  drive retrieval, so include the words users and code use (`mermaid-py glossary` lists missing terms).
- `rules.md`: 3-8 invariants a senior developer would tell a newcomer (where totals are computed, what must
  always be logged, what must never happen without approval, i18n/permissions). Format in the file header.
  Mark the ones that apply to every change `- scope: global`. Link them from diagrams with `%% @rules: R1`.

## 5. Draw what code cannot tell
`mermaid-py new <type> [name] --summary "..." --tags "..." --code "path[:symbol]"`, then replace the body:
- one `journeys/*` per key user goal (2-4)
- one `flows/*` per rule-heavy process (pricing, validation, permissions)
- one `sequences/*` per cross-boundary scenario (auth, placing an order, payments, webhooks), with failure paths
- `c4/components-<main container>.mmd`

## 6. Check
`mermaid-py validate` (fix errors; review notes are advice), `mermaid-py index`, `mermaid-py status`.
Offer `mermaid-py install-hooks` (session primer + edit impact notes) and `mermaid-py view` (HTML page).
Tell the user what you drew, what is uncertain, and suggest committing `.mermaid/`.
