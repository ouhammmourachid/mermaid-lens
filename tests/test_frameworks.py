"""Framework extractors: Django, Celery, FastAPI, SQLAlchemy, Next.js, Prisma, Express, BullMQ, Docker, AWS, CI."""

from __future__ import annotations

from pathlib import Path

from mermaid_lens.analyzer import analyze_project
from mermaid_lens.model import Kind, Verification

from .conftest import rel

# --------------------------------------------------------------------------- Django + Celery


def test_django_models_and_relationships(analyzed):
    m = analyzed("django_celery").model
    names = {c.id for c in m.of_kind(Kind.MODEL)}
    assert names == {"model:accounts.User", "model:accounts.Address", "model:orders.Product", "model:orders.Order",
                     "model:orders.OrderItem", "model:payments.Payment"}
    assert "model:orders.TimeStampedModel" not in names  # abstract
    product_fields = {f["name"] for f in m.get("model:orders.Product").attrs["fields"]}
    assert {"created_at", "updated_at", "sku", "id"} <= product_fields  # inherited from abstract base
    # settings.AUTH_USER_MODEL -> accounts.User
    fk = rel(m, "foreign_key", "model:orders.Order", "model:accounts.User")
    assert fk and fk.label == "customer" and fk.verification == Verification.VERIFIED
    assert rel(m, "foreign_key", "model:orders.Order", "model:accounts.Address")  # "accounts.Address" string ref
    o2o = rel(m, "one_to_one", "model:payments.Payment", "model:orders.Order")
    assert o2o and o2o.attrs["cardinality"] == "one-to-one"
    assert rel(m, "stored_in", "model:orders.Order", "db:postgresql")


def test_django_routes(analyzed):
    m = analyzed("django_celery").model
    routes = {c.attrs["path"]: c for c in m.of_kind(Kind.ROUTE)}
    assert routes["/api/orders/checkout/"].attrs["methods"] == ["POST"]
    assert routes["/api/accounts/me/"].attrs["methods"] == ["GET", "PATCH"]
    assert routes["/api/orders/orders/"].attrs["viewset"] is True
    assert routes["/api/payments/webhooks/stripe/"].attrs["methods"] == ["POST"]
    assert routes["/api/auth/token/"].attrs["methods"] == ["POST"]
    ev = routes["/api/orders/checkout/"].evidence[0]
    assert ev.file == "apps/orders/urls.py" and ev.line == 10


def test_django_settings_database_auth(analyzed):
    m = analyzed("django_celery").model
    db = m.get("db:postgresql")
    assert db.verification == Verification.VERIFIED and db.evidence[0].file == "config/settings.py"
    assert m.get("auth:jwt") and m.get("auth:django-session")
    assert rel(m, "endpoint", "auth:jwt", "route:django:/api/auth/token/")
    assert rel(m, "authenticates", "auth:jwt", "model:accounts.User")
    app = m.get("app:django")
    assert "AuthenticationMiddleware" in app.attrs["middleware"]


def test_celery_tasks_retries_producers_beat(analyzed):
    m = analyzed("django_celery").model
    charge = m.get("task:apps.payments.tasks.charge_payment")
    assert charge.attrs["retries"] is True
    assert charge.attrs["options"]["max_retries"] == 5 and charge.attrs["options"]["retry_backoff"] is True
    assert {"retry", "payment"} <= set(charge.keywords)
    assert rel(m, "enqueues", "task:apps.payments.tasks.retry_failed_payments", "task:apps.payments.tasks.charge_payment")
    assert rel(m, "enqueues", "mod:py:apps/payments", "task:apps.payments.tasks.charge_payment")
    assert rel(m, "schedules", "scheduler:celery-beat", "task:apps.payments.tasks.retry_failed_payments")
    assert rel(m, "calls", "task:apps.payments.tasks.charge_payment", "ext:stripe")
    queue = m.get("queue:redis")
    assert queue.attrs["technology"] == "Redis"
    assert rel(m, "consumes", "worker:celery", "queue:redis")
    assert rel(m, "runs", "container:worker", "worker:celery")
    assert rel(m, "runs", "container:beat", "scheduler:celery-beat")


def test_route_call_chain_is_traced_not_guessed(analyzed):
    m = analyzed("django_celery").model
    checkout = "route:django:/api/orders/checkout/"
    enq = rel(m, "enqueues", checkout, "task:apps.payments.tasks.charge_payment")
    assert enq and enq.verification == Verification.VERIFIED
    assert enq.evidence[0].file == "apps/payments/services.py"  # via place_order -> start_payment
    webhook = "route:django:/api/payments/webhooks/stripe/"
    assert rel(m, "calls", webhook, "ext:stripe")
    # the webhook view never enqueues the charge task, even though its module does
    assert not rel(m, "enqueues", webhook, "task:apps.payments.tasks.charge_payment")


def test_decision_records(analyzed):
    m = analyzed("django_celery").model
    adr = m.get("decision:docs-adr-0001-celery-for-payment-retries-md")
    assert adr and adr.attrs["status"] == "Accepted"
    concerns = {r.target for r in m.outgoing(adr.id, "concerns")}
    assert "task:apps.payments.tasks.charge_payment" in concerns
    assert all(r.verification == Verification.INFERRED for r in m.outgoing(adr.id, "concerns"))


# --------------------------------------------------------------------------- FastAPI + SQLAlchemy


def test_fastapi_routes_and_prefixes(analyzed):
    m = analyzed("fastapi_pg").model
    paths = {c.name for c in m.of_kind(Kind.ROUTE)}
    assert paths == {"POST /api/auth/token", "GET /api/users/me", "GET /api/items/", "POST /api/items/",
                     "DELETE /api/items/{item_id}", "GET /health"}
    route = m.get("route:fastapi:POST /api/items/")
    assert route.attrs["auth_required"] is True
    assert m.get("route:fastapi:GET /api/items/").attrs["auth_required"] is False
    assert rel(m, "requires_auth", "route:fastapi:GET /api/users/me", "auth:oauth2-bearer")
    auth = m.get("auth:oauth2-bearer")
    assert auth.attrs["token_url"] == "/api/auth/token" and auth.attrs["token_format"] == "JWT"
    assert rel(m, "endpoint", "auth:oauth2-bearer", "route:fastapi:POST /api/auth/token")
    assert "CORSMiddleware" in m.get("app:fastapi:app.main").attrs["middleware"]


def test_fastapi_background_tasks_and_tracing(analyzed):
    m = analyzed("fastapi_pg").model
    post = "route:fastapi:POST /api/items/"
    assert rel(m, "enqueues", post, "task:app.services.items.notify_low_stock")
    assert m.get("worker:fastapi-background").attrs["in_process"] is True
    assert rel(m, "calls", post, "ext:aws-s3")  # create_item -> boto3.client("s3")
    # notify_low_stock is only *passed* to add_task, so its HTTP call is not part of the request
    assert not rel(m, "calls", post, "ext:hooks-example-com")
    assert rel(m, "uses", post, "model:stock_movements")


def test_sqlalchemy_models(analyzed):
    m = analyzed("fastapi_pg").model
    assert {c.name for c in m.of_kind(Kind.MODEL)} == {"User", "Item", "StockMovement"}
    fk = rel(m, "foreign_key", "model:items", "model:users")
    assert fk and fk.label == "owner_id"
    assert rel(m, "foreign_key", "model:stock_movements", "model:items")
    users = m.get("model:users")
    fields = {f["name"]: f for f in users.attrs["fields"]}
    assert fields["id"].get("pk") and fields["email"].get("unique") and "hashed_password" in fields
    db = m.get("db:postgresql")
    assert db.verification == Verification.VERIFIED


# --------------------------------------------------------------------------- Next.js + Prisma


def test_nextjs_pages_and_routes(analyzed):
    m = analyzed("nextjs_ts").model
    assert {c.name for c in m.of_kind(Kind.PAGE)} == {"/", "/about", "/dashboard", "/products/[id]"}
    routes = {c.attrs["path"]: c.attrs["methods"] for c in m.of_kind(Kind.ROUTE)}
    assert routes == {"/api/products": ["GET", "POST"], "/api/products/[id]": ["DELETE"],
                      "/api/auth/[...nextauth]": ["GET", "POST"]}
    calls = {(r.source, r.target) for r in m.relations.values() if r.kind == "calls" and r.source.startswith("page")}
    assert calls == {("page:/dashboard", "route:nextjs:/api/products"),
                     ("page:/dashboard", "route:nextjs:/api/products/[id]")}
    assert all(r.verification == Verification.INFERRED for r in m.relations.values()
               if r.kind == "calls" and r.source.startswith("page"))


def test_nextjs_auth_middleware_imports(analyzed):
    m = analyzed("nextjs_ts").model
    auth = m.get("auth:nextauth")
    assert auth.attrs["providers"] == ["credentials", "github"]
    assert rel(m, "delegates_to", "auth:nextauth", "ext:github-oauth")
    assert rel(m, "persists_sessions", "auth:nextauth", "db:postgresql")
    mw = m.get("middleware:nextjs:storefront-web")
    assert mw.attrs["matchers"] == ["/dashboard/:path*"] and mw.attrs["auth"] is True
    # tsconfig "@/*" alias resolution
    assert rel(m, "imports", "mod:js:app/products/[id]", "mod:js:lib")
    assert "app/page.tsx" in m.file_imports and "lib/products.ts" in m.file_imports["app/page.tsx"]
    assert m.get("mod:js:components").layer == "frontend"
    assert m.get("mod:js:app/api/products").layer == "backend"


def test_prisma_models(analyzed):
    m = analyzed("nextjs_ts").model
    assert {c.name for c in m.of_kind(Kind.MODEL)} == {"User", "Product", "Review"}
    assert rel(m, "foreign_key", "model:prisma.Review", "model:prisma.Product").attrs["field"] == "productId"
    assert rel(m, "uses", "mod:js:lib", "model:prisma.Product")
    assert m.get("db:postgresql").evidence[0].file == "prisma/schema.prisma"


# --------------------------------------------------------------------------- Docker, Express, AWS, CI


def test_compose_services(analyzed):
    m = analyzed("docker_multiservice").model
    roles = {c.name: c.attrs["role"] for c in m.of_kind(Kind.CONTAINER)}
    assert roles == {"gateway": "infra", "api": "app", "worker": "worker", "postgres": "database",
                     "redis": "cache", "localstack": "infra"}
    assert rel(m, "depends_on", "container:gateway", "container:api")
    assert rel(m, "proxies", "container:gateway", "container:api")
    env = rel(m, "connects_to", "container:api", "container:postgres")
    assert env and env.label == "DATABASE_URL"
    assert rel(m, "runs", "container:api", "app:express:orders-api")


def test_no_secrets_in_model(analyzed):
    import json

    for name in ("docker_multiservice", "django_celery"):
        blob = json.dumps(analyzed(name).model.to_dict())
        assert "example-only" not in blob  # POSTGRES_PASSWORD value in compose
        assert "orders:orders@" not in blob  # credentials inside DATABASE_URL


def test_express_and_bullmq(analyzed):
    m = analyzed("docker_multiservice").model
    assert {c.name for c in m.of_kind(Kind.ROUTE)} == {"GET /orders", "POST /orders/:id/export", "GET /healthz"}
    assert m.get("auth:js-jwt").attrs["middleware_file"] == "api/src/middleware/auth.js"
    assert rel(m, "publishes", "mod:js:api/src", "queue:bullmq:order-exports")
    assert rel(m, "reads_writes", "mod:py:worker", "db:postgresql")


def test_aws_terraform_and_ci(analyzed):
    m = analyzed("docker_multiservice").model
    infra = {c.id for c in m.of_kind(Kind.INFRA)}
    assert "infra:tf:aws_s3_bucket.exports" in infra and "infra:tf:aws_db_instance.orders" in infra
    assert rel(m, "references", "infra:tf:aws_ecs_service.worker", "infra:tf:aws_s3_bucket.exports")
    assert rel(m, "provisioned_as", "ext:aws-s3", "infra:tf:aws_s3_bucket.exports").verification == Verification.INFERRED
    ci = m.get("ci:gitlab-ci-yml")
    assert ci.attrs["stages"] == ["test", "deploy"]
    deploy = rel(m, "deploys", "ci:gitlab-ci-yml", "infra:tf:aws_ecs_service.api")
    assert deploy and deploy.verification == Verification.INFERRED


def test_serverless_cloudformation_cdk(tmp_path: Path):
    (tmp_path / "serverless.yml").write_text(
        "service: svc\nprovider:\n  name: aws\nfunctions:\n  hello:\n    handler: handler.hello\n"
        "    events:\n      - http:\n          path: hello\n          method: get\n      - schedule: rate(1 hour)\n")
    (tmp_path / "template.yaml").write_text(
        "AWSTemplateFormatVersion: '2010-09-09'\nTransform: AWS::Serverless-2016-10-31\nResources:\n"
        "  Queue:\n    Type: AWS::SQS::Queue\n  Fn:\n    Type: AWS::Serverless::Function\n    Properties:\n"
        "      Environment:\n        Variables:\n          QUEUE: !Ref Queue\n")
    (tmp_path / "package.json").write_text('{"name": "cdk", "dependencies": {"aws-cdk-lib": "2.0.0"}}')
    (tmp_path / "stack.ts").write_text(
        "import * as s3 from 'aws-cdk-lib/aws-s3';\nnew s3.Bucket(this, 'Uploads');\n")
    m = analyze_project(tmp_path).model
    fn = m.get("infra:sls:hello")
    assert fn.attrs["events"] == ["GET /hello", "schedule"]
    assert m.get("infra:cfn:Queue").attrs["label"] == "SQS queue"
    assert rel(m, "references", "infra:cfn:Fn", "infra:cfn:Queue")
    assert m.get("infra:cdk:Uploads").attrs["resource_type"] == "s3.Bucket"


def test_github_actions(analyzed):
    m = analyzed("django_celery").model
    ci = m.get("ci:github-workflows-ci-yml")
    assert set(ci.attrs["stages"]) == {"test", "lint"} and "test" in ci.attrs["jobs"]
    assert rel(m, "runs", ci.id, "tests:python")


def test_unparsable_python_is_reported(tmp_path: Path):
    (tmp_path / "ok.py").write_text("import json\n")
    (tmp_path / "broken.py").write_text("def x(:\n")
    m = analyze_project(tmp_path).model
    assert any("broken.py" in u.reason for u in m.unknowns)
