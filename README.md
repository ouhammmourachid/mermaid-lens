# Mermaid-Py Architecture Intelligence (`mermaid-lens`)

Persistent, evidence-backed architecture documentation and context retrieval for AI coding agents, built on
[mermaid-py](https://github.com/ouhammmourachid/mermaid-py).

`mermaid-lens` analyses a software project **deterministically** (Python AST, JS/TS import analysis,
framework-specific extractors, configuration parsing), writes a `.mermaid/` directory of Mermaid diagrams
backed by a machine-readable manifest, and answers *"what do I need to read to work on X?"* without loading
the whole codebase, or the whole `.mermaid/` directory, into an agent's context.

- **Multiple perspectives:** system context, containers, backend/frontend components, infrastructure, ERD,
  data flow, authentication, API request lifecycle, background jobs, per-domain workflows, module dependencies.
- **Traceable:** every component and relationship records source file, line and symbol, the git revision and
  timestamp of analysis, a confidence score and a verification level (VERIFIED / INFERRED / UNKNOWN).
- **Context engine:** topic-based retrieval with progressive loading (index → diagrams/files → source
  excerpts), size limits, JSON output, and an explicitly *estimated* token count. No LLM or API key needed.
- **Incremental:** git-based change detection, regeneration of affected diagrams only, drift reports,
  stale-reference cleanup.
- **Claude Code skill:** `/project-architecture init | update | explain <topic> | status`.
- **Offline by default:** analysis, validation and context retrieval never touch the network. SVG rendering
  uses local mermaid-cli; mermaid.ink (through mermaid-py) is opt-in.

> Relationship to mermaid-py: this package uses mermaid-py's public API (`FlowChart`, `Node`, `Link`, `Style`,
> `ERDiagram`, `Entity`, `SequenceDiagram`, `Graph`, `Mermaid`) and does not modify it. It adds what
> architecture docs need on top: a deterministic `FlowChart` subclass (stable class-definition order, nested
> styles), safe id/label builders, an offline Mermaid validator and pluggable rendering backends.

## Installation

```bash
# from a checkout of this repository
pip install .            # or: pipx install .   /   pip install -e ".[dev]" for development

mermaid-py --version     # console scripts: mermaid-py and mermaid-lens (identical)
```

Requirements: Python ≥ 3.9, `mermaid-py ≥ 0.9`, `PyYAML`. Optional, for local SVG rendering:
`npm i -g @mermaid-js/mermaid-cli` (`mmdc`).

## Claude Code skill installation

```bash
mermaid-py install-skill                    # global: ~/.claude/skills/project-architecture
mermaid-py install-skill --project .        # this project: ./.claude/skills/project-architecture
mermaid-py install-skill --dest DIR         # any skills directory
```

Alternatively copy `skills/project-architecture/` into a `skills` directory yourself. Then, in Claude Code:

```
/project-architecture init
/project-architecture explain payment retry
/project-architecture update
/project-architecture status
```

The skill is short. It tells Claude to retrieve context before exploring, to load diagrams progressively,
to treat INFERRED/UNKNOWN facts and stale docs with suspicion, and to update after structural changes. Details
live in `references/`, which Claude loads only when needed. Its `scripts/` call the installed engine (or a
`mermaid-py` executable on PATH, e.g. from pipx).

## Quick start

```bash
cd your-project
mermaid-py init                         # analyse + write .mermaid/ (renders SVGs if mmdc works)
mermaid-py context "payment retry"      # what to read for a task
# ... change code ...
mermaid-py status                       # is the documentation stale?
mermaid-py update                       # regenerate only what changed + drift report
```

## Example `.mermaid/` directory

Generated from the Django + PostgreSQL + Celery test fixture (`tests/fixtures/django_celery`); the full
output is committed under [`examples/django_celery/.mermaid/`](examples/django_celery/.mermaid/index.md).

```
.mermaid/
├── index.md                          LEVEL 1 index (stack, diagrams, modules, entry points, unknowns)
├── manifest.json                     components, relations, diagrams, module→file and file→diagram maps
├── config.json                       your settings (renderer, exclude globs, context budget)
├── architecture/
│   ├── system-context.mmd            users, the system, Stripe, SendGrid
│   ├── containers.mmd                web / worker / beat / db / redis (docker-compose)
│   ├── backend-components.mmd        each Django app split into API / Services / Models / Tasks roles
│   └── infrastructure.mmd            compose services, volumes, CI pipeline
├── data/
│   ├── database-erd.mmd              User, Address, Product, Order, OrderItem, Payment
│   └── data-flow.mmd
├── workflows/
│   ├── authentication.mmd            SimpleJWT token flow
│   ├── api-lifecycle.mmd             POST /api/orders/checkout/ → place_order() → enqueue charge_payment
│   ├── background-jobs.mmd           producers → Redis → Celery worker, retry policy, beat schedule
│   └── payments.mmd                  per-domain workflow
├── dependencies/
│   └── module-dependencies.mmd
├── rendered/                         SVG previews (same sub-paths)
└── reports/
    ├── generation-report.md          extractors, evidence, skipped diagrams and why, unknowns
    └── architecture-drift.md
```

Frontend components were **not** generated for this project, and the reason is recorded instead of an empty
diagram: "No frontend application (pages, UI components) was detected".

**API request lifecycle:** every step is backed by an AST call chain (view → service → `.delay()`):

![API lifecycle](examples/django_celery/.mermaid/rendered/workflows/api-lifecycle.svg)

**Background jobs:** producers, broker, worker, side effects, retry policy and the beat schedule:

![Background jobs](examples/django_celery/.mermaid/rendered/workflows/background-jobs.svg)

**Backend components and ERD:**

![Backend components](examples/django_celery/.mermaid/rendered/architecture/backend-components.svg)

![ERD](examples/django_celery/.mermaid/rendered/data/database-erd.svg)

## Context retrieval

```
$ mermaid-py context "payment retry"
Architecture context for "payment retry" (level 2; django_celery @ 6b58dc16cb, analyzed 2026-12-01T13:14:27+00:00; fresh)

Relevant architecture:
- .mermaid/workflows/payments.mmd: shows charge_payment, retry_failed_payments, Payment, apps/payments/ [30 verified / 0 inferred]
- .mermaid/workflows/background-jobs.mmd: shows charge_payment, retry_failed_payments, apps/payments/, Stripe [18 verified / 0 inferred]
- .mermaid/data/data-flow.mmd: shows charge_payment, retry_failed_payments, Payment, apps/payments/ [58 verified / 0 inferred]
- .mermaid/workflows/api-lifecycle.mmd: shows charge_payment, Redis (Celery broker), POST /api/orders/checkout/, Django backend (config) [11 verified / 0 inferred]

Relevant source:
- apps/payments/tasks.py:11: task charge_payment (line 11); task retry_failed_payments (line 25); module apps/payments/
- apps/payments/models.py:6: model Payment (line 6); module apps/payments/
- docs/adr/0001-celery-for-payment-retries.md:1: decision 1. Use Celery for payment retries (line 1)
- apps/payments/services.py:1: module apps/payments/; external Stripe (line 1)
- config/settings.py:50: queue Redis (Celery broker) (line 50); scheduler Celery beat scheduler (line 51); app Django backend (config)
- …

Related dependencies:
- apps/notifications/: apps/payments/ imports it
- apps/orders/: apps/payments/ imports it

Key facts:
- retry_failed_payments enqueues charge_payment (delay) (apps/payments/tasks.py:27) [VERIFIED]
- charge_payment uses Payment (reads/writes) (apps/payments/tasks.py:12) [VERIFIED]
- charge_payment calls Stripe (SDK) (apps/payments/tasks.py:16) [VERIFIED]
- POST /api/orders/checkout/ enqueues charge_payment (apps/payments/services.py:11) [VERIFIED]
- …

Decisions:
- docs/adr/0001-celery-for-payment-retries.md: 1. Use Celery for payment retries

Diagram workflows/background-jobs.mmd:   (the most relevant diagram that fits the budget, inlined)
…
```

| Level | Flag | Loads |
|---|---|---|
| 1 | `--level 1` | `.mermaid/index.md` + best matches |
| 2 | default | diagrams, files (with lines), dependencies, key facts, decisions, gaps, one small diagram inline |
| 3 | `--level 3` | level 2 + source excerpts around the evidence lines |

Options: `--json`, `--max-chars N` (default 6000), `--limit N`, `--tokens` (≈ characters ÷ 4, clearly
labelled as an estimate, not Claude's tokenizer). Only `manifest.json` is read; the project is not re-analysed.

## CLI reference

| Command | Purpose |
|---|---|
| `mermaid-py init [project_path]` | analyse and create `.mermaid/` (`--renderer auto\|mmdc\|ink\|none`, `--no-render`, `--force`, `--dry-run`, `--exclude GLOB`, `--json`) |
| `mermaid-py update [project_path]` | git-aware incremental update + drift report (`--full` to regenerate without changes) |
| `mermaid-py context "topic" [project_path]` | context package (`--level 1/2/3`, `--json`, `--max-chars`, `--limit`, `--tokens`) |
| `mermaid-py status [project_path]` | freshness report (`--check` exits 1 when stale, `--brief`, `--quiet-if-fresh`, `--json`) |
| `mermaid-py validate [project_path]` | structural validation of every diagram (`--strict` also parses with a real Mermaid renderer) |
| `mermaid-py render [project_path]` | (re-)render SVGs (`--renderer`, `--only DIAGRAM`) |
| `mermaid-py analyze [project_path]` | print detected stack/components without writing (`--json`) |
| `mermaid-py install-skill` | install the Claude Code skill (`--project PATH`, `--dest DIR`, `--force`) |

Exit codes: `0` success, `1` validation failure / stale with `--check`, `2` usage error (missing path,
not initialised).

## Supported frameworks

Every entry below is covered by fixture-based tests (`tests/fixtures/`):

| Area | What is extracted |
|---|---|
| **Python** | modules & import graph (AST), entry points, console scripts, tests, SDK integrations, `boto3.client()`, literal HTTP URLs |
| **Django + DRF** | settings (incl. split settings), installed apps, middleware, DATABASES/CACHES, models with abstract inheritance and FK/O2O/M2M (incl. `settings.AUTH_USER_MODEL`), URLconf tree + `include()`, DRF routers, view HTTP methods, SimpleJWT/token/session auth |
| **Celery** | broker, tasks + retry options, `.delay()`/`.apply_async()`/`send_task` call sites, beat schedule, worker/beat containers |
| **FastAPI** | apps, nested `APIRouter` prefixes, routes, `Depends` chains, OAuth2/bearer/API-key schemes, JWT, `BackgroundTasks` |
| **SQLAlchemy / SQLModel** | 2.0 `Mapped` and legacy `Column` models, foreign keys, relationships, database URL |
| **JavaScript / TypeScript, Node.js** | import graph (tsconfig paths, index files, workspaces), Express routers + mounts, JWT middleware, BullMQ |
| **Next.js** | App/Pages Router pages, route handlers & methods, route groups, middleware matchers, NextAuth providers/adapter, `fetch('/api/…')` links |
| **Prisma** | datasource, models, `@relation` foreign keys, client usage |
| **PostgreSQL** (and MySQL/SQLite/Mongo/Redis) | from ORM config, driver dependencies, connection URLs, Prisma provider, compose images |
| **Docker** | Dockerfiles, compose services/roles, `depends_on`, env URL links (host only, never values), volumes, ports, nginx `proxy_pass` |
| **AWS** | Terraform resources + references, Serverless, CloudFormation/SAM, CDK constructs, boto3 / `@aws-sdk` clients |
| **CI/CD** | GitHub Actions, GitLab CI (test/lint/build/publish/deploy/migrate stages). Jenkins, CircleCI, Azure and Bitbucket are detected only |
| **ADRs** | `docs/adr`, `docs/decisions`, `adr/` … linked to the components they mention |

Other languages (Go, Rust, Java, Ruby, PHP, C#) are counted and reported as UNKNOWN, never guessed at.
New technologies plug in by subclassing `mermaid_lens.extractors.base.Extractor`.

## Diagrams supported

| Diagram | Mermaid type | Generated when |
|---|---|---|
| `architecture/system-context.mmd` | flowchart | external systems detected |
| `architecture/containers.mmd` | flowchart | compose services or ≥2 deployable units |
| `architecture/backend-components.mmd` (+ `architecture/backend/<module>.mmd` when large) | flowchart | backend modules |
| `architecture/frontend-components.mmd` | flowchart | frontend pages/modules |
| `architecture/infrastructure.mmd` | flowchart | Docker / cloud / CI config |
| `data/database-erd.mmd` (+ `data/erd/<domain>.mmd` when >25 entities) | erDiagram | ORM models |
| `data/data-flow.mmd` | flowchart | models or queues with routes/tasks |
| `workflows/authentication.mmd` | sequenceDiagram | auth mechanism |
| `workflows/api-lifecycle.mmd` | sequenceDiagram | HTTP routes |
| `workflows/background-jobs.mmd` | sequenceDiagram | tasks or queues |
| `workflows/<domain>.mmd` | flowchart | a domain with routes plus ≥2 of models/tasks/integrations/enqueues |
| `dependencies/module-dependencies.mmd` (+ per top-level dir when large) | flowchart | ≥2 modules with imports |

Diagrams are capped at 40 nodes / 80 edges. Large views are **split** by module or domain. If anything
still has to be dropped, a note says so.

## Evidence and verification

- **VERIFIED**: read directly from source or configuration (an import, a `ForeignKey`, a compose
  `depends_on`, a call chain visible in the AST). Solid lines.
- **INFERRED**: derived from relationships or conventions (a `fetch('/api/x')` string matched to a route, an
  ADR mentioning a module, framework behaviour such as "returns a JWT"). Dashed nodes, dotted arrows,
  "(inferred)" in sequence diagrams.
- **UNKNOWN**: the analysis could not tell (unparsable file, dynamic configuration, unsupported language).
  Listed in `index.md` and the generation report.

Route handlers are traced through their AST call chain (depth 2). "POST /checkout enqueues charge_payment"
is therefore only VERIFIED when the call path actually exists. A function merely *passed* to
`background_tasks.add_task` is not counted as called during the request.

## Incremental updates and drift

`mermaid-py update`:

1. detects changed files since the recorded git revision: committed, staged, unstaged, untracked, renames
   and deletions. Outside git it compares recorded content hashes;
2. maps them to affected modules and diagrams through the manifest's file/module/diagram index;
3. re-analyses (fast and local) and regenerates diagrams in memory;
4. writes **only diagrams whose content changed**. Others stay byte-identical, unchanged SVGs are not
   re-rendered, obsolete diagrams are removed, and references to deleted or renamed files are dropped;
5. writes `reports/architecture-drift.md`: changed files, affected modules, predicted vs. actual changed
   diagrams, and components/relationships added or removed.

`mermaid-py status --check` is suitable for CI.

## Rendering backends and privacy

| Backend | Behaviour |
|---|---|
| `auto` (default) | local `mmdc` if it actually runs; otherwise rendering is skipped with a hint |
| `mmdc` | local mermaid-cli. `MERMAID_LENS_MMDC` overrides the command; `MERMAID_LENS_PUPPETEER_CONFIG` passes `-p` |
| `ink` | mermaid-py's `Mermaid` class → mermaid.ink, or a self-hosted instance via `MERMAID_INK_SERVER`. **Uploads diagram text**, so it is never chosen automatically |
| `none` | no rendering |

## File safety

The tool only overwrites or deletes files it generated (recorded with their hash in
`manifest.json → generated_files`) and only while they are unmodified. Hand-edited diagrams and files it did
not create are kept and reported unless you pass `--force`. `.mermaid/notes/` and `.mermaid/config.json` are
never written after creation. Environment variable *values* (which can contain credentials) are never
recorded; only variable names and target hosts are.

## Optional Claude Code hooks (off by default)

`skills/project-architecture/templates/hooks.example.json` adds a SessionStart and a PostToolUse (Write/Edit)
hook. Both run `mermaid-py status --brief --quiet-if-fresh`, a cheap hash check that prints one line only when
docs are stale and never regenerates anything. Merge it into `.claude/settings.json` if you want it.

## Python API

```python
from mermaid_lens import analyze_project, init_docs, update_docs, get_context, project_status

result = analyze_project("path/to/project")           # ArchitectureModel + evidence, no writes
report = init_docs("path/to/project", renderer="none")
pkg = get_context("payment retry", "path/to/project", level=2)
print(pkg.text, pkg.token_estimate)
```

## Development

```bash
pip install -e ".[dev]"
pytest                                        # 110 tests, offline
MERMAID_LENS_NETWORK_TESTS=1 pytest -k real_mermaid   # also parse every fixture diagram with real Mermaid (mermaid.ink)
```

Fixtures: `tests/fixtures/django_celery` (Django + PostgreSQL + Celery), `nextjs_ts` (Next.js + TypeScript +
Prisma + NextAuth), `fastapi_pg` (FastAPI + SQLAlchemy + PostgreSQL), `docker_multiservice` (nginx + Express +
BullMQ + Python worker + Postgres + Redis + Terraform + GitLab CI).

## Limitations

- Static analysis only: dynamic imports, DI containers, reflection, string-built URLs, plugin registries and
  monkey-patching are invisible. They are reported as gaps, not guessed.
- JS/TS is analysed with a comment/string-aware lexer and regexes rather than a full parser (tree-sitter is
  not required). Unusual syntax can be missed.
- Call-chain tracing is Python-only and limited to depth 2. JS/TS route-level relations come from module
  imports and Prisma usage.
- Only ORM models appear in ERDs; raw SQL schemas and migrations are not modelled.
- Re-analysis on `update` is full (it is fast and deterministic). Writing, validation by renderer and
  rendering are incremental.
- Context retrieval is lexical with a small synonym table, not semantic search. Name the feature, model,
  route or task you care about.
- `mermaid-py` is also the name of the library's distribution. This package installs a `mermaid-py`
  *command* (plus the `mermaid-lens` alias), and the library itself ships no CLI, so there is no clash today.
