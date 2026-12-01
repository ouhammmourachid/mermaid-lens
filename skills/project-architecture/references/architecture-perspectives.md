# Architecture perspectives

Every diagram is generated only when the analysed code supports it. When a perspective has no evidence, the
reason is listed under "Not generated" in `.mermaid/index.md` and `reports/generation-report.md`.

| File | Perspective | Generated when | Built from |
|---|---|---|---|
| `architecture/system-context.mmd` | System as a black box, users, external systems | at least one external system (SDK import, HTTP URL, OAuth provider) | integration imports, boto3 clients, NextAuth providers |
| `architecture/containers.mmd` | Deployable units and how they talk | docker-compose services, or ≥2 apps/workers/data stores | compose `depends_on`, env URLs (host only), nginx `proxy_pass`, ORM/broker config |
| `architecture/backend-components.mmd` | Backend modules split by role (API, Services, Models, Tasks, Schemas…) | backend source modules exist | file-level imports, routes, ORM, queues, integrations. Large projects: overview + `architecture/backend/<module>.mmd` |
| `architecture/frontend-components.mmd` | Pages, UI modules, API route handlers | frontend pages or modules exist | Next.js app/pages routers, imports, `fetch('/api/…')` (inferred) |
| `architecture/infrastructure.mmd` | Containers, cloud resources, CI/CD | Docker, compose, Terraform/Serverless/CloudFormation/CDK or CI config | Dockerfiles, compose, `*.tf`, CI workflow steps |
| `data/database-erd.mmd` | Entities and relationships | ORM models found | Django models, SQLAlchemy/SQLModel, Prisma schema. >25 entities: split into `data/erd/<domain>.mmd` |
| `data/data-flow.mmd` | Entry points → modules → persistence/queues/externals | models or queues plus routes or tasks | handled_by, uses, enqueues/publishes, consumes, calls |
| `workflows/authentication.mmd` | Login / token / session sequence | an auth mechanism is detected | DRF/SimpleJWT settings, FastAPI security schemes, NextAuth, JWT middleware |
| `workflows/api-lifecycle.mmd` | One request through proxy, router, middleware, auth, handler, ORM, queue | HTTP routes exist | the route touching the most components (AST call chain, depth 2) |
| `workflows/background-jobs.mmd` | Producers → broker → worker → task → side effects, retries, schedules | tasks or queues exist | Celery decorators/options/`.delay()`, beat schedule, BullMQ, FastAPI BackgroundTasks |
| `workflows/<domain>.mmd` | End-to-end flow of one domain | a module with routes and ≥2 of: models, tasks, integrations, enqueues | route call chains + module relations |
| `dependencies/module-dependencies.mmd` | Internal import graph | ≥2 modules with imports between them | Python AST / JS-TS imports. Large: split per top-level directory |

## Reading conventions

- Solid arrow / solid border = VERIFIED. Dotted arrow / dashed border = INFERRED. Sequence messages ending
  in "(inferred)" are behaviour implied by a framework or library (e.g. "returns JWT").
- Cylinders = databases/caches, `[[ ]]` = queues/workers, stadium = routes, parallelogram = tasks,
  rounded = external systems, hexagon = auth mechanisms.
- Labels never contain secrets: env vars are recorded by name and target host only.
- `manifest.json → diagrams[].sources` lists every file a diagram was derived from;
  `files[path].diagrams` gives the reverse mapping (which diagrams a file affects).
