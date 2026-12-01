"""Built-in extractors. Importing this package registers them all.

Supported (with tests): Python, Django (+DRF), Celery, FastAPI, SQLAlchemy/SQLModel,
JavaScript/TypeScript, Next.js (+NextAuth), Express, BullMQ, Prisma, Docker/Compose,
nginx proxy_pass, AWS (Terraform, Serverless, CloudFormation/SAM, CDK, boto3), GitHub Actions,
GitLab CI and ADRs.
"""

from . import (  # noqa: F401  (import for registration side effects)
    aws,
    celery,
    ci,
    django,
    docker,
    fastapi,
    javascript,
    manifests,
    nextjs,
    prisma,
    python,
    sqlalchemy,
)
from .base import REGISTRY, Extractor, register, run_extractors

__all__ = ["Extractor", "register", "run_extractors", "REGISTRY"]
