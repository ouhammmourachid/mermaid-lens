# Generation report: django_celery

- Analyzed at: 2026-12-01T13:14:27+00:00
- Git revision: 6b58dc16cbfb2055e017e1af67abe424969a6c94
- Generator: mermaid-lens 0.1.0, mermaid-py 0.9.0
- Rendering: mermaid-py -> https://mermaid.ink (diagram text is sent to this server)

Verification: **VERIFIED** = read directly from code/config · **INFERRED** = derived from relationships (dashed nodes / dotted arrows in diagrams) · **UNKNOWN** = could not be determined (listed below).

## Extractors

| Extractor | Status |
|---|---|
| aws | not-applicable |
| celery | ok |
| ci | ok |
| decisions | ok |
| django | ok |
| docker | ok |
| fastapi | not-applicable |
| javascript | not-applicable |
| manifests | ok |
| nextjs | not-applicable |
| prisma | not-applicable |
| python | ok |
| sqlalchemy | not-applicable |

## Diagrams

| Diagram | Kind | Verified | Inferred | Sources | Valid | Rendered |
|---|---|---|---|---|---|---|
| architecture/system-context.mmd | flowchart | 8 | 0 | 7 | yes | rendered/architecture/system-context.svg |
| architecture/containers.mmd | flowchart | 20 | 0 | 6 | yes | rendered/architecture/containers.svg |
| architecture/backend-components.mmd | flowchart | 13 | 0 | 27 | yes | rendered/architecture/backend-components.svg |
| architecture/infrastructure.mmd | flowchart | 15 | 0 | 2 | yes | rendered/architecture/infrastructure.svg |
| data/database-erd.mmd | erDiagram | 12 | 0 | 3 | yes | rendered/data/database-erd.svg |
| data/data-flow.mmd | flowchart | 58 | 0 | 26 | yes | rendered/data/data-flow.svg |
| dependencies/module-dependencies.mmd | flowchart | 10 | 0 | 25 | yes | rendered/dependencies/module-dependencies.svg |
| workflows/authentication.mmd | sequenceDiagram | 5 | 0 | 3 | yes | rendered/workflows/authentication.svg |
| workflows/api-lifecycle.mmd | sequenceDiagram | 11 | 0 | 11 | yes | rendered/workflows/api-lifecycle.svg |
| workflows/background-jobs.mmd | sequenceDiagram | 18 | 0 | 11 | yes | rendered/workflows/background-jobs.svg |
| workflows/payments.mmd | flowchart | 30 | 0 | 13 | yes | rendered/workflows/payments.svg |

**workflows/authentication.mmd**
- note: Dotted arrows / (inferred) = behaviour implied by the framework or library, not visible in project code

**workflows/api-lifecycle.mmd**
- note: Example route chosen automatically because it touches the most components

**workflows/background-jobs.mmd**
- note: Up to 4 tasks are shown, prioritised by producers/schedules and retry policy

## Not generated

- `architecture/frontend-components.mmd`: No frontend application (pages, UI components) was detected

## Unknowns and gaps

- (none)

## Technologies and evidence

- JWT (auth, VERIFIED): `config/settings.py:43`
- Simple JWT (auth, VERIFIED): `requirements.txt:3`
- GitHub Actions (ci, VERIFIED): `.github/workflows/ci.yml`
- PostgreSQL (database, VERIFIED): `requirements.txt:5`, `config/settings.py:32`, `docker-compose.yml:27`
- Django (framework, VERIFIED): `requirements.txt:1`, `config/settings.py`
- Django REST Framework (framework, VERIFIED): `requirements.txt:2`
- Docker (infra, VERIFIED): `Dockerfile:1`
- Docker Compose (infra, VERIFIED): `docker-compose.yml`
- Python (language, VERIFIED): `apps/__init__.py`
- Celery (queue, VERIFIED): `requirements.txt:4`
- Redis (queue, VERIFIED): `config/settings.py:50`, `docker-compose.yml:35`
- Gunicorn (server, VERIFIED): `requirements.txt:8`
- pytest (testing, VERIFIED): `requirements.txt:9`

## Component counts

- app: 1
- auth: 2
- ci: 1
- container: 5
- database: 1
- decision: 1
- entrypoint: 2
- external: 2
- model: 6
- module: 6
- queue: 1
- route: 7
- scheduler: 1
- task: 3
- tests: 1
- worker: 1

## Files

- written: `workflows/api-lifecycle.mmd`, `rendered/workflows/api-lifecycle.svg`, `index.md`
- unchanged: 10 file(s)
