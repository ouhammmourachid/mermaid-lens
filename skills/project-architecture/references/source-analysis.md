# Source analysis

Analysis is deterministic: Python is parsed with the `ast` module; JavaScript/TypeScript with a
comment/string-aware lexer and import regexes (resolving relative paths, `tsconfig` `paths`/`baseUrl`, index
files and workspace packages); configuration with JSON/YAML/TOML parsers. Nothing is executed.

## Supported (each has fixture tests)

| Area | Detected |
|---|---|
| Python | modules & import graph, entry points (`manage.py`, wsgi/asgi, `__main__`, console scripts), tests, SDK integrations, `boto3.client(...)`, literal HTTP URLs |
| Django (+DRF) | settings (split settings supported), INSTALLED_APPS, MIDDLEWARE, DATABASES engine, CACHES, AUTH_USER_MODEL, models (abstract inheritance, FK/O2O/M2M incl. `settings.AUTH_USER_MODEL`), URLconf tree with `include()`, DRF routers, view methods, SimpleJWT/Token/Session auth |
| Celery | app, broker URL (settings, `Celery(broker=)`), `@shared_task`/`@app.task` with retry options, `.delay()/.apply_async()/send_task` call sites, beat schedule, worker/beat containers |
| FastAPI | apps, `APIRouter` prefixes through nested `include_router`, routes, `Depends` chains, OAuth2/HTTPBearer/API-key schemes, JWT library, `BackgroundTasks.add_task`, middleware |
| SQLAlchemy / SQLModel | declarative models (2.0 `Mapped`/`mapped_column` and legacy `Column`), `ForeignKey`, `relationship`, engine/DB URL |
| JS / TS | module graph, Express apps/routers/mounts, JWT middleware, BullMQ queues/workers, SDK integrations, tests |
| Next.js | App Router & Pages Router pages, route handlers + exported methods, route groups, middleware matchers, NextAuth providers/adapter, `fetch('/api/…')` → route links (inferred) |
| Prisma | datasource provider, models, `@relation` foreign keys, client usage (`prisma.model.op`) |
| Docker | Dockerfiles, compose services/images/roles, `depends_on`, env URL links, volumes, ports, nginx `proxy_pass` |
| AWS | Terraform `aws_*` resources and references, Serverless functions/events, CloudFormation/SAM resources, CDK constructs, boto3/`@aws-sdk` clients |
| CI/CD | GitHub Actions and GitLab CI (stages: test, lint, build, publish, deploy, migrate); Jenkins/CircleCI/Azure/Bitbucket detected only |
| Decisions | ADRs under `docs/adr`, `docs/decisions`, `adr/`…, linked to components they mention (inferred) |

## Evidence model

Each component/relation stores `evidence` (file, line, symbol, detail), a `verification` level and a
`confidence`. Route handlers are traced through their AST call chain (depth 2) so that
"POST /checkout enqueues charge_payment" is VERIFIED only when the call path is visible. Module-level facts
used in a route-level view are shown as INFERRED.

## Limitations

- No runtime information: dynamic imports, dependency injection containers, reflection, string-built URLs and
  monkey-patching are invisible. Such gaps are recorded as UNKNOWN, never guessed.
- Go, Rust, Java, Ruby, PHP, C#: file counts only (no extractor yet).
- Tree-sitter is not required. JS/TS uses a regex lexer, which can miss unusual syntax.
- Raw SQL tables are not modelled; only ORM models appear in the ERD.

## Adding an extractor

Subclass `mermaid_lens.extractors.base.Extractor`, set `name` and `priority`, implement `applies()` and
`extract(ctx, model)`, decorate with `@register`, and import the module in `extractors/__init__.py`.
Record facts with `model.add_component(...)` / `model.add_relation(...)` including `Evidence`, and add a
fixture-based test before claiming support.
