"""Docker: Dockerfiles, docker-compose services, dependencies, env links, nginx proxy_pass."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from ..knowledge import image_kind
from ..model import ArchitectureModel, Component, Evidence, Kind, Layer, Relation, Verification, slugify
from ..scanner import ScanContext, line_of
from .base import Extractor, register

COMPOSE_PATTERNS = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
                    "docker-compose.*.yml", "docker-compose.*.yaml")
DOCKERFILE_PATTERNS = ("Dockerfile", "Dockerfile.*", "*.Dockerfile", "*.dockerfile")
PROXY_PASS_RE = re.compile(r"proxy_pass\s+https?://([\w.-]+)(?::(\d+))?")
KIND_LAYER = {"database": (Kind.DATABASE, Layer.DATA), "cache": (Kind.CACHE, Layer.DATA),
              "queue": (Kind.QUEUE, Layer.DATA), "infra": (Kind.INFRA, Layer.INFRA)}


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        return [str(k) for k in value]
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return [str(value)]


def _env_items(value: Any) -> List[Tuple[str, str]]:
    if isinstance(value, dict):
        return [(str(k), "" if v is None else str(v)) for k, v in value.items()]
    out = []
    for item in _as_list(value):
        k, _, v = item.partition("=")
        out.append((k, v))
    return out


def _command(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(str(v) for v in value)
    return str(value or "")


@register
class DockerExtractor(Extractor):
    name = "docker"
    priority = 60
    description = "Dockerfiles, docker-compose services, dependencies and proxies"

    def applies(self, ctx: ScanContext, model: ArchitectureModel) -> bool:
        return bool(ctx.glob(*COMPOSE_PATTERNS) or ctx.glob(*DOCKERFILE_PATTERNS))

    def extract(self, ctx: ScanContext, model: ArchitectureModel) -> None:
        dockerfiles = {}
        for rel in ctx.glob(*DOCKERFILE_PATTERNS):
            info = self._dockerfile(ctx, rel)
            dockerfiles[rel] = info
            model.add_technology("Docker", "infra", [Evidence(rel, info.get("from_line"), "FROM", info.get("base"))])
        ctx.facts["dockerfiles"] = dockerfiles
        services: Dict[str, Component] = {}
        for rel in ctx.glob(*COMPOSE_PATTERNS):
            data = ctx.yaml(rel)
            if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
                model.add_unknown("infrastructure", f"{rel} could not be parsed as a compose file")
                continue
            model.add_technology("Docker Compose", "infra", [Evidence(rel)])
            text = ctx.read(rel) or ""
            base_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""
            for name, svc in data["services"].items():
                if not isinstance(svc, dict):
                    continue
                services[name] = self._service(ctx, model, rel, text, base_dir, str(name), svc, dockerfiles)
            for name, svc in data["services"].items():
                if isinstance(svc, dict):
                    self._links(model, rel, text, str(name), svc, services)
        if not services and dockerfiles:
            for rel, info in dockerfiles.items():
                ctx_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""
                comp = model.add_component(
                    Component(
                        id=f"container:{slugify(ctx_dir or ctx.root.name)}",
                        name=f"{ctx_dir or ctx.root.name} image",
                        kind=Kind.CONTAINER,
                        layer=Layer.INFRA,
                        evidence=[Evidence(rel, info.get("from_line"), "FROM", info.get("base"))],
                        attrs={"dockerfile": rel, "base_image": info.get("base"), "ports": info.get("expose", []),
                               "command": info.get("cmd"), "build_context": ctx_dir},
                        keywords=["docker", "container", "image", "deploy"],
                    )
                )
                self._link_apps(model, comp, ctx_dir, info.get("cmd") or "")
        self._nginx(ctx, model, services)

    # ------------------------------------------------------------------
    def _dockerfile(self, ctx: ScanContext, rel: str) -> Dict[str, Any]:
        text = ctx.read(rel) or ""
        info: Dict[str, Any] = {"expose": []}
        for i, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            upper = line.upper()
            if upper.startswith("FROM "):
                parts = line.split()
                info["base"] = parts[1] if len(parts) > 1 else None
                info["from_line"] = i
            elif upper.startswith("EXPOSE "):
                info["expose"] += line.split()[1:]
            elif upper.startswith(("CMD ", "ENTRYPOINT ")):
                body = line.split(None, 1)[1] if " " in line else ""
                if body.startswith("["):
                    body = " ".join(re.findall(r"\"([^\"]*)\"", body))
                info["cmd"] = body
                info["cmd_line"] = i
        return info

    def _service(self, ctx: ScanContext, model: ArchitectureModel, rel: str, text: str, base_dir: str, name: str,
                 svc: Dict[str, Any], dockerfiles: Dict[str, Dict[str, Any]]) -> Component:
        line = line_of(text, f"\n  {name}:") or line_of(text, f"{name}:")
        if line and text.startswith(f"  {name}:"):
            line = 1
        elif line and f"\n  {name}:" in text:
            line += 1
        image = svc.get("image")
        build = svc.get("build")
        build_ctx = None
        dockerfile = None
        if isinstance(build, str):
            build_ctx = build
        elif isinstance(build, dict):
            build_ctx = str(build.get("context", "."))
            dockerfile = build.get("dockerfile")
        if build_ctx is not None:
            build_ctx = re.sub(r"^\./?", "", build_ctx).rstrip("/")
            build_ctx = f"{base_dir}/{build_ctx}".strip("/") if base_dir else build_ctx
            df_rel = f"{build_ctx}/{dockerfile or 'Dockerfile'}".lstrip("/") if build_ctx else (dockerfile or "Dockerfile")
            dockerfile = df_rel if df_rel in dockerfiles else dockerfile
        command = _command(svc.get("command") or svc.get("entrypoint"))
        if not command and dockerfile in dockerfiles:
            command = dockerfiles[dockerfile].get("cmd") or ""
        role = "app"
        kind_info = image_kind(str(image)) if image else None
        if kind_info:
            role = kind_info[0]
        if re.search(r"\bcelery\b.*\bworker\b", command):
            role = "worker"
        elif re.search(r"\bcelery\b.*\bbeat\b", command):
            role = "scheduler"
        elif re.search(r"\b(worker|consumer)\b", command + " " + name) and role == "app":
            role = "worker"
        ports = _as_list(svc.get("ports"))
        comp = model.add_component(
            Component(
                id=f"container:{slugify(name)}",
                name=name,
                kind=Kind.CONTAINER,
                layer=Layer.INFRA,
                evidence=[Evidence(rel, line, name, f"compose service ({image or 'build: ' + str(build_ctx)})")],
                attrs={"image": image, "build_context": build_ctx, "dockerfile": dockerfile, "ports": ports,
                       "command": command[:200] if command else None, "role": role,
                       "depends_on": _as_list(svc.get("depends_on")),
                       "env_keys": [k for k, _ in _env_items(svc.get("environment"))],
                       "volumes": [v.split(":")[0] for v in _as_list(svc.get("volumes"))][:8],
                       "compose_file": rel},
                keywords=[name, role, "container", "service", "docker"] + ([str(image).split(":")[0]] if image else []),
            )
        )
        if kind_info:
            kind, tech = kind_info
            model.add_technology(tech, kind if kind != "infra" else "infra", [Evidence(rel, line, name, f"image {image}")])
            if kind in ("database", "cache", "queue"):
                ckind, layer = KIND_LAYER[kind]
                existing = [c for c in model.components.values() if c.kind == ckind and c.name.startswith(tech)]
                brokers = [q for q in model.of_kind(Kind.QUEUE) if q.attrs.get("technology") == tech]
                if kind == "cache" and brokers and not existing:
                    existing = brokers  # e.g. Redis used only as the Celery broker
                target = existing[0] if existing else model.add_component(
                    Component(id=f"{'db' if kind == 'database' else kind}:{slugify(tech)}", name=tech, kind=ckind,
                              layer=layer, evidence=[Evidence(rel, line, name, f"image {image}")],
                              keywords=[tech.lower(), kind])
                )
                target.add_evidence(Evidence(rel, line, name, f"image {image}"))
                model.add_relation(Relation(comp.id, target.id, "provides", tech, Verification.VERIFIED,
                                            evidence=[Evidence(rel, line, name, f"image {image}")]))
                # Redis serving as Celery broker *and* cache
                if tech == "Redis":
                    for q in model.of_kind(Kind.QUEUE):
                        if q.attrs.get("technology") == "Redis" and q.id != target.id:  # pragma: no branch
                            model.add_relation(Relation(comp.id, q.id, "provides", "broker", Verification.INFERRED,
                                                        evidence=[Evidence(rel, line, name, f"image {image}")]))
        self._link_apps(model, comp, build_ctx, command)
        return comp

    def _link_apps(self, model: ArchitectureModel, comp: Component, build_ctx: Optional[str], command: str) -> None:
        ev = comp.evidence[:1]
        role = comp.attrs.get("role")
        if role == "worker" and "celery" in command and "worker:celery" in model.components:
            model.add_relation(Relation(comp.id, "worker:celery", "runs", "celery worker", Verification.VERIFIED, evidence=ev))
            model.components["worker:celery"].verification = Verification.VERIFIED
            return
        if role == "scheduler" and "celery" in command:
            sched = model.get("scheduler:celery-beat") or model.add_component(
                Component(id="scheduler:celery-beat", name="Celery beat scheduler", kind=Kind.SCHEDULER,
                          evidence=ev, keywords=["beat", "scheduler", "celery", "periodic"])
            )
            model.add_relation(Relation(comp.id, sched.id, "runs", "celery beat", Verification.VERIFIED, evidence=ev))
            return
        if build_ctx is None:
            return
        apps = [a for a in model.of_kind(Kind.APP)
                if (a.attrs.get("root_dir") or "") == build_ctx
                or (build_ctx == "" )
                or (a.attrs.get("root_dir") or "").startswith(build_ctx + "/")
                or (build_ctx.startswith((a.attrs.get("root_dir") or "\0") + "/"))]
        by_command = [a for a in apps if self._command_matches(a, command)]
        chosen = by_command or apps
        verification = Verification.VERIFIED if (by_command or len(apps) == 1) else Verification.INFERRED
        for app in chosen:
            model.add_relation(Relation(comp.id, app.id, "runs", (command or "build")[:60], verification, evidence=ev))
            app.attrs.setdefault("containers", [])
            if comp.name not in app.attrs["containers"]:
                app.attrs["containers"].append(comp.name)
        workers = [w for w in model.of_kind(Kind.WORKER) if w.group and role == "worker"]
        for w in workers:
            files = (model.get(w.group).attrs.get("files", []) if model.get(w.group) else [])
            if any(f.startswith(build_ctx + "/") for f in files):
                model.add_relation(Relation(comp.id, w.id, "runs", (command or "build")[:60], Verification.VERIFIED,
                                            evidence=ev))

    def _command_matches(self, app: Component, command: str) -> bool:
        if not command:
            return False
        fw = app.attrs.get("framework")
        if fw == "Django":
            return bool(re.search(r"manage\.py|gunicorn|uvicorn|daphne|wsgi|asgi", command)) and "celery" not in command
        if fw == "FastAPI":
            entry = app.id.split(":", 2)[-1]
            return entry in command or "uvicorn" in command
        if fw == "Express":
            return "node" in command or "npm" in command
        if fw == "Next.js":
            return "next" in command or "npm" in command
        return False

    def _links(self, model: ArchitectureModel, rel: str, text: str, name: str, svc: Dict[str, Any],
               services: Dict[str, Component]) -> None:
        src = services.get(name)
        if src is None:
            return
        for dep in _as_list(svc.get("depends_on")):
            if dep in services:
                model.add_relation(Relation(src.id, services[dep].id, "depends_on", "depends_on", Verification.VERIFIED,
                                            evidence=[Evidence(rel, line_of(text, f"- {dep}") or src.evidence[0].line,
                                                               name, f"depends_on {dep}")]))
        for key, value in _env_items(svc.get("environment")):
            if "://" not in value:
                hosts = [h for h in services if value.split(":")[0] == h]
            else:
                try:
                    host = urlparse(value).hostname
                except ValueError:
                    host = None
                hosts = [host] if host in services else []
            for host in hosts:
                if host == name:
                    continue
                # Only the variable name and host are recorded -- never the value (may contain credentials).
                model.add_relation(Relation(src.id, services[host].id, "connects_to", key, Verification.VERIFIED,
                                            evidence=[Evidence(rel, line_of(text, key), name, f"env {key} -> {host}")]))

    def _nginx(self, ctx: ScanContext, model: ArchitectureModel, services: Dict[str, Component]) -> None:
        for rel in ctx.glob("*.conf", "nginx*.conf", "*/nginx/*", "Caddyfile"):
            text = ctx.read(rel) or ""
            for m in PROXY_PASS_RE.finditer(text):
                host = m.group(1)
                target = services.get(host)
                if target is None:
                    continue
                proxies = [s for s in services.values() if (s.attrs.get("image") or "").startswith(("nginx", "caddy", "traefik"))
                           or s.name in ("nginx", "proxy", "gateway")]
                for proxy in proxies:
                    model.add_relation(Relation(proxy.id, target.id, "proxies", f"proxy_pass :{m.group(2) or 80}",
                                                Verification.VERIFIED,
                                                evidence=[Evidence(rel, text.count("\n", 0, m.start()) + 1, "proxy_pass", host)]))
