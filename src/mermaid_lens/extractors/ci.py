"""CI/CD pipelines (GitHub Actions, GitLab CI; others detected) and architecture decision records."""

from __future__ import annotations

import re
from typing import Any, Dict, List

from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification, slugify
from ..scanner import ScanContext
from .base import Extractor, register

STEP_PATTERNS = [
    ("test", re.compile(r"\b(pytest|python -m pytest|manage\.py test|npm (run )?test|yarn test|pnpm test|jest|vitest|go test|tox)\b")),
    ("lint", re.compile(r"\b(ruff|flake8|eslint|mypy|black --check|npm run lint|pylint|tsc --noEmit)\b")),
    ("build", re.compile(r"\b(npm run build|next build|docker build|docker compose build|python -m build|poetry build)\b")),
    ("docker-publish", re.compile(r"\b(docker push|docker/build-push-action)\b")),
    ("deploy", re.compile(r"\b(terraform apply|aws ecs|aws deploy|serverless deploy|sls deploy|kubectl apply|helm upgrade|vercel deploy|cdk deploy|amazon-ecs-deploy)")),
    ("migrate", re.compile(r"\b(manage\.py migrate|alembic upgrade|prisma migrate)\b")),
]
OTHER_CI = {"Jenkinsfile": "Jenkins", ".circleci/config.yml": "CircleCI", "azure-pipelines.yml": "Azure Pipelines",
            "bitbucket-pipelines.yml": "Bitbucket Pipelines", ".travis.yml": "Travis CI"}
ADR_PATTERNS = ("docs/adr/*.md", "docs/adrs/*.md", "docs/decisions/*.md", "adr/*.md", "adrs/*.md",
                "doc/adr/*.md", "docs/architecture/decisions/*.md", "architecture/decisions/*.md")


def _texts(node: Any) -> List[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        out = []
        for k, v in node.items():
            out.append(str(k))
            out.extend(_texts(v))
        return out
    if isinstance(node, list):
        return [t for v in node for t in _texts(v)]
    return []


def _stages(texts: List[str]) -> List[str]:
    blob = "\n".join(texts)
    return [name for name, pat in STEP_PATTERNS if pat.search(blob)]


@register
class CiExtractor(Extractor):
    name = "ci"
    priority = 70
    description = "CI/CD pipelines"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return bool(ctx.glob(".github/workflows/*.yml", ".github/workflows/*.yaml", ".gitlab-ci.yml", *OTHER_CI))

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        for rel in ctx.glob(".github/workflows/*.yml", ".github/workflows/*.yaml"):
            data = ctx.yaml(rel)
            if not isinstance(data, dict):
                model.add_unknown("ci", f"{rel} could not be parsed")
                continue
            triggers = data.get("on", data.get(True))  # PyYAML parses bare `on:` as True
            jobs = data.get("jobs") or {}
            job_names = list(jobs) if isinstance(jobs, dict) else []
            stages = _stages(_texts(jobs))
            self._pipeline(model, rel, "GitHub Actions", str(data.get("name") or rel.rsplit("/", 1)[-1]),
                           _texts(triggers)[:6] if not isinstance(triggers, str) else [triggers], job_names, stages)
        if ctx.exists(".gitlab-ci.yml"):
            data = ctx.yaml(".gitlab-ci.yml")
            if isinstance(data, dict):
                jobs = [k for k, v in data.items() if isinstance(v, dict) and ("script" in v or "stage" in v)]
                self._pipeline(model, ".gitlab-ci.yml", "GitLab CI", "GitLab pipeline",
                               _texts(data.get("workflow", {}))[:4] or ["push"], jobs,
                               _stages(_texts({k: data[k] for k in jobs})))
        for rel, name in OTHER_CI.items():
            if ctx.exists(rel):
                model.add_technology(name, "ci", [Evidence(rel)])
                model.add_component(Component(id=f"ci:{slugify(rel)}", name=name, kind=Kind.CI, layer=Layer.QUALITY,
                                              evidence=[Evidence(rel)], attrs={"system": name},
                                              keywords=["ci", "cd", "pipeline"]))
                model.add_unknown("ci", f"{name} pipeline detected ({rel}) but its steps are not analysed")

    def _pipeline(self, model: ArchitectureModel, rel: str, system: str, name: str, triggers: List[str],
                  jobs: List[str], stages: List[str]) -> None:
        model.add_technology(system, "ci", [Evidence(rel)])
        comp = model.add_component(
            Component(
                id=f"ci:{slugify(rel)}",
                name=f"{name} ({system})",
                kind=Kind.CI,
                layer=Layer.QUALITY,
                evidence=[Evidence(rel, None, name)],
                attrs={"system": system, "triggers": triggers, "jobs": jobs, "stages": stages},
                keywords=["ci", "cd", "pipeline", "github", "actions", "deploy", "build"] + stages + jobs,
            )
        )
        if "test" in stages:
            for tests in model.of_kind(Kind.TESTS):
                model.add_relation(Relation(comp.id, tests.id, "runs", "tests", Verification.VERIFIED,
                                            evidence=comp.evidence[:1]))
        if "deploy" in stages:
            targets = [c for c in model.of_kind(Kind.INFRA)
                       if re.search(r"ecs_service|lambda|eks|aws_instance|Function|ECS::Service",
                                    str(c.attrs.get("resource_type", "")))]
            for infra in targets[:6]:
                model.add_relation(Relation(comp.id, infra.id, "deploys", "deploy", Verification.INFERRED,
                                            evidence=comp.evidence[:1]))
            comp.attrs["deploy_targets_inferred"] = [t.id for t in targets[:6]]


@register
class DecisionRecordExtractor(Extractor):
    name = "decisions"
    priority = 90
    description = "Architecture decision records (ADRs) and ARCHITECTURE.md"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return bool(ctx.glob(*ADR_PATTERNS) or ctx.glob("ARCHITECTURE.md", "docs/ARCHITECTURE.md"))

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        targets: Dict[str, str] = {}
        for comp in model.components.values():
            if comp.kind in (Kind.MODULE,) and comp.attrs.get("path"):
                targets[comp.attrs["path"]] = comp.id
            elif comp.kind in (Kind.MODEL, Kind.TASK) and len(comp.name) >= 4:
                targets[comp.name] = comp.id
            elif comp.kind == Kind.EXTERNAL:
                targets[comp.name] = comp.id
        for rel in ctx.glob(*ADR_PATTERNS) + ctx.glob("ARCHITECTURE.md", "docs/ARCHITECTURE.md"):
            text = ctx.read(rel) or ""
            title_m = re.search(r"^#\s+(.+)$", text, re.M)
            title = title_m.group(1).strip() if title_m else rel.rsplit("/", 1)[-1]
            status_m = re.search(r"(?im)^\s*(?:\*\*)?status(?:\*\*)?\s*:?\s*\**\s*(\w+)", text)
            words = sorted({w for w in re.findall(r"[a-z][a-z0-9]{3,}", text.lower())})[:60]
            comp = model.add_component(
                Component(
                    id=f"decision:{slugify(rel)}",
                    name=title[:80],
                    kind=Kind.DECISION,
                    layer=Layer.DOCS,
                    evidence=[Evidence(rel, title_m and text.count("\n", 0, title_m.start()) + 1, None, "decision record")],
                    attrs={"status": status_m.group(1) if status_m else None, "file": rel},
                    keywords=["decision", "adr"] + words,
                )
            )
            for needle, target in targets.items():
                pattern = r"(?<![\w/])" + re.escape(needle) + r"(?![\w])"
                m = re.search(pattern, text)
                if m:
                    model.add_relation(Relation(comp.id, target, "concerns", "", Verification.INFERRED,
                                                evidence=[Evidence(rel, text.count("\n", 0, m.start()) + 1, needle,
                                                                   "mentioned in decision record")]))
