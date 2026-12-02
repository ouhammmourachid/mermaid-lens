"""Runtime structure: docker-compose services, dependency manifests (frameworks, drivers, SDKs of externals)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List

from . import Box, Findings, read

COMPOSE_NAMES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
DB_IMAGES = {"postgres": "PostgreSQL", "postgis": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB",
             "mongo": "MongoDB", "clickhouse": "ClickHouse", "elasticsearch": "Elasticsearch",
             "opensearch": "OpenSearch", "pocketbase": "PocketBase", "supabase": "Supabase"}
QUEUE_IMAGES = {"redis": "Redis", "valkey": "Valkey", "rabbitmq": "RabbitMQ", "kafka": "Kafka", "nats": "NATS",
                "memcached": "Memcached"}
PROXY_IMAGES = {"nginx": "nginx", "traefik": "Traefik", "caddy": "Caddy", "haproxy": "HAProxy"}
WORKER_WORDS = re.compile(r"\b(celery|worker|rq|dramatiq|sidekiq|bull|beat|scheduler|cron)\b", re.I)

# dependency -> (external system name, what it is used for)
EXTERNALS: Dict[str, tuple] = {
    "stripe": ("Stripe", "Payments"), "@stripe/stripe-js": ("Stripe", "Payments"), "paypal": ("PayPal", "Payments"),
    "posthog": ("PostHog", "Product analytics"), "posthog-js": ("PostHog", "Product analytics"),
    "posthog-node": ("PostHog", "Product analytics"), "sentry-sdk": ("Sentry", "Error tracking"),
    "@sentry/nextjs": ("Sentry", "Error tracking"), "@sentry/node": ("Sentry", "Error tracking"),
    "@sentry/react": ("Sentry", "Error tracking"), "twilio": ("Twilio", "SMS / voice"),
    "sendgrid": ("SendGrid", "Email delivery"), "@sendgrid/mail": ("SendGrid", "Email delivery"),
    "resend": ("Resend", "Email delivery"), "postmark": ("Postmark", "Email delivery"),
    "mailgun": ("Mailgun", "Email delivery"), "anthropic": ("Anthropic API", "LLM"),
    "@anthropic-ai/sdk": ("Anthropic API", "LLM"), "openai": ("OpenAI API", "LLM"),
    "boto3": ("AWS", "Cloud services (S3, ...)"), "@aws-sdk/client-s3": ("AWS S3", "File storage"),
    "google-ads": ("Google Ads API", "Ads management"), "facebook-business": ("Meta Marketing API", "Ads management"),
    "firebase-admin": ("Firebase", "Auth / messaging"), "firebase": ("Firebase", "Auth / data"),
    "@supabase/supabase-js": ("Supabase", "Backend as a service"), "supabase": ("Supabase", "Backend as a service"),
    "pocketbase": ("PocketBase", "Backend (auth, data)"), "algoliasearch": ("Algolia", "Search"),
    "cloudinary": ("Cloudinary", "Media storage"), "pusher": ("Pusher", "Realtime"), "slack-sdk": ("Slack", "Chat"),
    "@slack/web-api": ("Slack", "Chat"), "shopify-api": ("Shopify", "Commerce"), "mixpanel": ("Mixpanel", "Analytics"),
    "@vercel/analytics": ("Vercel Analytics", "Analytics"), "clerk": ("Clerk", "Authentication"),
    "@clerk/nextjs": ("Clerk", "Authentication"), "auth0": ("Auth0", "Authentication"),
}
WEB_DEPS = {"next": "Next.js", "react": "React", "vue": "Vue", "nuxt": "Nuxt", "svelte": "Svelte",
            "@sveltejs/kit": "SvelteKit", "@angular/core": "Angular", "vite": "Vite"}
API_DEPS = {"django": "Django", "djangorestframework": "Django REST framework", "fastapi": "FastAPI",
            "flask": "Flask", "express": "Express", "@nestjs/core": "NestJS", "fastify": "Fastify", "hono": "Hono"}
DB_DEPS = {"psycopg": "PostgreSQL", "psycopg2": "PostgreSQL", "psycopg2-binary": "PostgreSQL",
           "asyncpg": "PostgreSQL", "pg": "PostgreSQL", "mysqlclient": "MySQL", "pymysql": "MySQL",
           "mysql2": "MySQL", "pymongo": "MongoDB", "mongoose": "MongoDB", "@prisma/client": "Prisma DB"}
QUEUE_DEPS = {"celery": "Celery broker", "redis": "Redis", "ioredis": "Redis", "bullmq": "Redis", "rq": "Redis"}


def _deps(root: Path, files: List[str]) -> Dict[str, Dict[str, str]]:
    """manifest path -> {dependency name (lowercase): manifest path}."""
    out: Dict[str, Dict[str, str]] = {}
    for rel in files:
        name = rel.rsplit("/", 1)[-1]
        if name == "package.json":
            text = read(root, rel)
            try:
                data = json.loads(text or "{}")
            except ValueError:
                continue
            deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
            out[rel] = {d.lower(): rel for d in deps}
        elif name in ("pyproject.toml", "Pipfile") or re.fullmatch(r"requirements[\w.-]*\.txt", name):
            text = read(root, rel) or ""
            names = re.findall(r"^\s*\"?([A-Za-z0-9][A-Za-z0-9_.\-]*)(?:\[[^\]]*\])?\s*(?:[<>=!~;\"]|$)", text, re.M)
            out[rel] = {n.lower(): rel for n in names}
    return out


def _compose(root: Path, files: List[str], out: Findings) -> bool:
    rel = next((f for f in files if f.rsplit("/", 1)[-1] in COMPOSE_NAMES and f.count("/") <= 1), None)
    if not rel:
        return False
    try:
        import yaml

        data = yaml.safe_load(read(root, rel) or "") or {}
    except Exception:  # noqa: BLE001
        return False
    services = data.get("services") or {}
    if not isinstance(services, dict):
        return False
    for name, svc in services.items():
        svc = svc or {}
        image = str(svc.get("image") or "").lower()
        command = " ".join(svc.get("command")) if isinstance(svc.get("command"), list) else str(svc.get("command") or "")
        kind, tech = "service", image.split(":")[0] or "built from source"
        for key, label in DB_IMAGES.items():
            if key in image:
                kind, tech = "db", label
        for key, label in QUEUE_IMAGES.items():
            if key in image:
                kind, tech = "queue", label
        for key, label in PROXY_IMAGES.items():
            if key in image:
                kind, tech = "proxy", label
        if kind == "service":
            if WORKER_WORDS.search(command) or WORKER_WORDS.search(name):
                kind = "worker"
            elif re.search(r"web|front|ui|next|app", name, re.I):
                kind = "web"
            else:
                kind = "api"
        out.containers.append(Box(name, name.replace("_", " ").replace("-", " ").title(), tech, kind, rel))
        deps = svc.get("depends_on") or []
        for dep in (deps if isinstance(deps, list) else list(deps)):
            out.links.append((name, str(dep), "Uses"))
    out.sources.setdefault("compose", []).append(rel)
    return True


def extract(root: Path, files: List[str], out: Findings) -> None:
    manifests = _deps(root, files)
    has_compose = _compose(root, files, out)
    all_deps: Dict[str, str] = {}
    for deps in manifests.values():
        all_deps.update(deps)
    framework = next((label for d, label in {**API_DEPS, **WEB_DEPS}.items() if d in all_deps), None)
    for box in out.containers:
        if box.tech == "built from source" and framework:
            box.tech = framework if box.kind != "worker" else ("Celery" if "celery" in all_deps else framework)
    for dep, (system, why) in EXTERNALS.items():
        if dep in all_deps:
            out.externals.setdefault(system, why)
    if manifests:
        out.sources["manifests"] = sorted(manifests)
    if has_compose:
        return
    ids = set()

    def add(box: Box) -> None:
        if box.id not in ids:
            ids.add(box.id)
            out.containers.append(box)

    for rel, deps in sorted(manifests.items()):
        folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
        web = next((label for d, label in WEB_DEPS.items() if d in deps), None)
        api = next((label for d, label in API_DEPS.items() if d in deps), None)
        if web:
            add(Box(f"web_{folder}" if folder else "web", f"Web app{' (' + folder + ')' if folder else ''}", web,
                    "web", rel))
        if api:
            add(Box(f"api_{folder}" if folder else "api", f"API{' (' + folder + ')' if folder else ''}", api, "api", rel))
        if "celery" in deps or "rq" in deps or "dramatiq" in deps or "bullmq" in deps:
            add(Box("worker", "Background worker", "Celery" if "celery" in deps else "job queue", "worker", rel))
        db = next((label for d, label in DB_DEPS.items() if d in deps), None)
        if db:
            add(Box("db", "Database", db, "db", rel))
        q = next((label for d, label in QUEUE_DEPS.items() if d in deps), None)
        if q:
            add(Box("queue", "Queue / cache", q, "queue", rel))
    webs = [b for b in out.containers if b.kind == "web"]
    apis = [b for b in out.containers if b.kind == "api"]
    for w in webs:
        for a in apis[:1]:
            out.links.append((w.id, a.id, "Calls"))
    for b in apis + [c for c in out.containers if c.kind == "worker"]:
        if "db" in ids:
            out.links.append((b.id, "db", "Reads/writes"))
        if "queue" in ids:
            out.links.append((b.id, "queue", "Enqueues/consumes"))
