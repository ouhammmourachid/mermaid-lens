"""Workflow perspective: authentication, API request lifecycle, background jobs, per-domain flows.

Sequence steps backed by a verified relation are solid arrows; steps implied by
framework/library semantics are dotted and suffixed "(inferred)".
"""

from __future__ import annotations

import posixpath
from typing import List, Optional

from ..model import ArchitectureModel, Component, Kind, Relation, Verification, slugify
from . import Outcome, Skipped, Tracker, generator
from .builder import FlowBuilder, SeqBuilder
from .common import MAX_EDGES, MAX_NODES, add_comp, add_rel, routes_by_module, truncation_notes

SEQ = "sequenceDiagram"
V, I = Verification.VERIFIED, Verification.INFERRED
AUTH_PRIORITY = ["jwt", "oauth2-bearer", "bearer", "oauth-session", "token", "session", "api-key", "basic"]
RESERVED_WORKFLOWS = {"authentication", "api-lifecycle", "background-jobs"}


def _rel(model: ArchitectureModel, src: str, dst: str, kind: Optional[str] = None) -> Optional[Relation]:
    for r in model.outgoing(src, kind):
        if r.target == dst:
            return r
    return None


# --------------------------------------------------------------------------- authentication
@generator("authentication")
def authentication(model: ArchitectureModel) -> List[Outcome]:
    path = "workflows/authentication.mmd"
    auths = model.of_kind(Kind.AUTH)
    if not auths:
        return [Skipped(path, "workflows", "No authentication mechanism was detected in source or configuration")]
    auths.sort(key=lambda a: AUTH_PRIORITY.index(a.attrs.get("mechanism")) if a.attrs.get("mechanism") in AUTH_PRIORITY else 99)
    primary = auths[0]
    t = Tracker(model)
    t.comp(primary)
    s = SeqBuilder(f"Authentication - {primary.name}")
    mech = primary.attrs.get("mechanism")
    endpoints = [model.get(r.target) for r in model.outgoing(primary.id, "endpoint")]
    endpoints = [e for e in endpoints if e is not None]
    for e in endpoints:
        t.comp(e)
    users = [model.get(r.target) for r in model.outgoing(primary.id, "authenticates")]
    user = next((u for u in users if u is not None), None)
    db = next(iter(model.of_kind(Kind.DATABASE)), None)
    s.participant("client", "Browser" if mech == "oauth-session" else "Client")

    if mech in ("jwt", "oauth2-bearer", "bearer", "token"):
        s.participant("api", next((a.name for a in model.of_kind(Kind.APP) if a.layer != "frontend"), "API"))
        token_ep = next((e for e in endpoints if "refresh" not in e.name.lower()), None)
        token_path = (token_ep.attrs.get("path") if token_ep else None) or primary.attrs.get("token_url") or "token endpoint"
        s.add(s.msg("client", "api", f"POST {token_path} with credentials", V if token_ep else I))
        if user is not None or db is not None:
            s.participant("db", f"{db.name if db else 'Database'}")
            who = user.name if user else "user"
            s.add(s.msg("api", "db", f"load {who} and verify password", V if user else I))
            if user:
                t.comp(user)
        token_kind = "JWT access + refresh tokens" if mech == "jwt" else (
            "JWT access token" if primary.attrs.get("token_format") == "JWT" else "access token")
        s.add(s.msg("api", "client", token_kind, I, reply=True))
        protected = [r for r in model.of_kind(Kind.ROUTE) if r.attrs.get("auth_required")]
        example = protected[0].name if protected else "protected endpoint"
        for r in protected[:1]:
            t.comp(r)
        s.add(s.msg("client", "api", f"{example} with Authorization Bearer", V if protected or mech == "jwt" else I))
        validator = primary.attrs.get("framework", "")
        deps = [d for r in protected[:1] for d in r.attrs.get("dependencies", [])]
        s.add(s.msg("api", "api", f"validate token ({deps[0] if deps else primary.name})", V))
        refresh = next((e for e in endpoints if "refresh" in e.name.lower()), None)
        if refresh is not None:
            s.opt("access token expired", [s.msg("client", "api", f"POST {refresh.attrs.get('path')} with refresh token", V)])
        if validator:
            s.note("api", f"configured via {validator}")
    elif mech == "oauth-session":
        mw = next(iter(model.of_kind(Kind.MIDDLEWARE)), None)
        s.participant("app", next((a.name for a in model.of_kind(Kind.APP)), "Web app"))
        if mw is not None and mw.attrs.get("auth"):
            t.comp(mw)
            s.participant("mw", "Middleware")
            matchers = ", ".join(mw.attrs.get("matchers", [])) or "matched routes"
            s.add(s.msg("client", "mw", f"request {matchers}", V))
            s.add(s.msg("mw", "client", "redirect to sign-in if no session", I, reply=True))
        handler = primary.attrs.get("handler") or "/api/auth/[...nextauth]"
        s.add(s.msg("client", "app", f"GET {handler}/signin", V if primary.attrs.get("handler") else I))
        providers = [model.get(r.target) for r in model.outgoing(primary.id, "delegates_to")]
        for p in [p for p in providers if p is not None][:2]:
            t.comp(p)
            s.participant(p.id, p.name)
            s.add(s.msg("app", p.id, "OAuth authorization request", V))
            s.add(s.msg(p.id, "app", "callback with authorization code", I, reply=True))
        if "credentials" in primary.attrs.get("providers", []):
            s.note("app", "Credentials provider also configured")
        if primary.attrs.get("adapter") and db is not None:
            s.participant("db", db.name)
            s.add(s.msg("app", "db", f"persist user/session ({primary.attrs['adapter']})", V))
        s.add(s.msg("app", "client", "session cookie", I, reply=True))
    else:  # session / basic / api-key
        s.participant("app", next((a.name for a in model.of_kind(Kind.APP)), "Web app"))
        mws = next((a.attrs.get("middleware") for a in model.of_kind(Kind.APP) if a.attrs.get("middleware")), [])
        login = next((r for r in model.of_kind(Kind.ROUTE) if r.attrs.get("auth_endpoint")), None)
        if login is not None:
            t.comp(login)
            s.add(s.msg("client", "app", f"POST {login.attrs.get('path')} credentials", V))
        else:
            s.add(s.msg("client", "app", "submit credentials (login view not found in project routes)", I))
        if db is not None:
            s.participant("db", db.name)
            s.add(s.msg("app", "db", f"verify {user.name if user else 'user'} credentials", I))
        s.add(s.msg("app", "client", "session cookie", I, reply=True))
        if mws:
            s.add(s.msg("client", "app", "subsequent request with cookie", I))
            s.add(s.msg("app", "app", "AuthenticationMiddleware sets request.user" if any(
                "Authentication" in m for m in mws) else "middleware chain", V if mws else I))
    others = [a.name for a in auths[1:]]
    if others:
        s.note("client", "Also configured - " + ", ".join(others))
    for a in auths:
        t.comp(a)
    notes = ["Dotted arrows / (inferred) = behaviour implied by the framework or library, not visible in project code"]
    return [t.result(path, "Authentication workflow", "workflows", SEQ,
                     f"How clients authenticate ({primary.name}); built from detected auth configuration and endpoints.",
                     s.build().script, notes)]


# --------------------------------------------------------------------------- api lifecycle
def _route_score(model: ArchitectureModel, route: Component) -> int:
    handler = next((r.target for r in model.outgoing(route.id, "handled_by")), None)
    if handler is None:
        return -1
    src = route.id if route.attrs.get("traced") else handler
    score = 1 + (2 if route.attrs.get("traced") else 0)
    score += 2 * len([r for r in model.outgoing(src, "uses")])
    score += 3 * len([r for r in model.outgoing(src) if r.kind in ("enqueues", "publishes")])
    score += 3 * len([r for r in model.outgoing(src, "calls")])
    score += 1 if route.attrs.get("auth_required") else 0
    score += 1 if "POST" in route.attrs.get("methods", []) else 0
    return score


@generator("api-lifecycle")
def api_lifecycle(model: ArchitectureModel) -> List[Outcome]:
    path = "workflows/api-lifecycle.mmd"
    routes = model.of_kind(Kind.ROUTE)
    if not routes:
        return [Skipped(path, "workflows", "No HTTP routes were extracted")]
    route = max(routes, key=lambda r: (_route_score(model, r), r.id))
    t = Tracker(model)
    t.comp(route)
    app = next((model.get(r.source) for r in model.incoming(route.id, "exposes")), None)
    handler_mod = next((model.get(r.target) for r in model.outgoing(route.id, "handled_by")), None)
    s = SeqBuilder(f"API request lifecycle - {route.name}")
    s.participant("client", "Client")
    proxies = [r for r in model.relations.values() if r.kind == "proxies"]
    if proxies:
        proxy = model.get(proxies[0].source)
        if proxy is not None:
            t.comp(proxy)
            t.rel(proxies[0])
            s.participant("proxy", f"{proxy.name} (reverse proxy)")
    fw = route.attrs.get("framework", "HTTP")
    router_label = {"Django": "Django URL router", "FastAPI": "FastAPI router", "Express": "Express router",
                    "Next.js": "Next.js route handler"}.get(fw, "Router")
    if app is not None:
        t.comp(app)
        if app.attrs.get("root_urlconf"):
            router_label += f" ({app.attrs['root_urlconf']})"
    s.participant("router", router_label)
    mws = (app.attrs.get("middleware") if app else None) or []
    if mws:
        s.participant("mw", f"Middleware ({len(mws)})")
    auth_rel = next(iter(model.outgoing(route.id, "requires_auth")), None)
    if auth_rel is not None:
        s.participant("auth", model.components[auth_rel.target].name)
    s.participant("handler", f"{route.attrs.get('handler') or 'handler'} ({handler_mod.name if handler_mod else '?'})")
    if proxies:
        s.add(s.msg("client", "proxy", route.name, V))
        s.add(s.msg("proxy", "router", "proxy_pass", V))
    else:
        s.add(s.msg("client", "router", route.name, V))
    first = "router"
    if mws:
        s.add(s.msg("router", "mw", ", ".join(mws[:3]) + (" …" if len(mws) > 3 else ""), V))
        first = "mw"
    if auth_rel is not None:
        t.rel(auth_rel)
        s.add(s.msg(first, "auth", f"dependency {auth_rel.label}", V))
        s.add(s.msg("auth", first, "current user", I, reply=True))
    s.add(s.msg(first, "handler", f"dispatch to {route.attrs.get('handler') or 'handler'}", V))
    # What the handler touches: route-level facts (AST call chain) are verified; module-level facts are
    # only *inferred* to belong to this particular request.
    traced = bool(route.attrs.get("traced"))
    source_id = route.id if traced else (handler_mod.id if handler_mod is not None else None)
    if handler_mod is not None:
        t.comp(handler_mod)
    actor = "handler"
    chain = route.attrs.get("call_chain", [])
    services = [c for c in chain[1:] if "service" in c.split(":")[0]]
    if services:
        s.participant("service", f"{services[0].split(':')[1]}() ({posixpath.basename(services[0].split(':')[0])})")
        s.add(s.msg("handler", "service", f"call {services[0].split(':')[1]}()", V))
        actor = "service"

    def facts(kinds):
        if source_id is None:
            return []
        return [(r, r.verification if traced else I) for r in model.outgoing(source_id) if r.kind in kinds]

    used = [(r, v) for r, v in facts(("uses",)) if r.target.startswith("model:")]
    db = next(iter(model.of_kind(Kind.DATABASE)), None)
    if used:
        s.participant("orm", "ORM models")
        names = ", ".join(sorted({model.components[r.target].name for r, _ in used})[:4])
        for r, _ in used:
            t.rel(r)
        s.add(s.msg(actor, "orm", f"query/save {names}", V if traced else I))
        if db is not None:
            t.comp(db)
            s.participant("db", db.name)
            s.add(s.msg("orm", "db", "SQL", V if db.verification == V else I))
    for rel, ver in [(r, v) for r, v in facts(("enqueues",))][:2]:
        tgt = model.get(rel.target)
        if tgt is None:
            continue
        t.rel(rel)
        t.comp(tgt)
        worker = next((model.get(r.source) for r in model.incoming(tgt.id, "executes")), None)
        queue = next((model.get(r.target) for r in model.outgoing(worker.id, "consumes")), None) if worker else None
        dest = queue or tgt
        t.comp(dest)
        s.participant(dest.id, dest.name)
        s.add(s.msg(actor, dest.id, f"enqueue {tgt.name}", ver))
    for rel, ver in facts(("calls",))[:2]:
        tgt = model.get(rel.target)
        if tgt is None or tgt.kind != Kind.EXTERNAL:
            continue
        t.rel(rel)
        t.comp(tgt)
        s.participant(tgt.id, tgt.name)
        s.add(s.msg(actor, tgt.id, f"{rel.label or 'call'} request", ver))
    if not traced and handler_mod is not None:
        s.note("handler", "handler not traced - downstream steps are module-level facts (inferred)")
    s.add(s.msg("handler", "client", "HTTP response", I, reply=True))
    score_note = "Example route chosen automatically because it touches the most components"
    return [t.result(path, "API request lifecycle", "workflows", SEQ,
                     f"Path of an HTTP request through the stack, using {route.name} as the example.",
                     s.build().script, [score_note])]


# --------------------------------------------------------------------------- background jobs
@generator("background-jobs")
def background_jobs(model: ArchitectureModel) -> List[Outcome]:
    path = "workflows/background-jobs.mmd"
    tasks = model.of_kind(Kind.TASK)
    queues = model.of_kind(Kind.QUEUE)
    if not tasks and not queues:
        return [Skipped(path, "workflows", "No background tasks, workers or queues were detected")]
    t = Tracker(model)
    s = SeqBuilder(f"{model.name} - background jobs")
    def score(task: Component) -> tuple:
        return (-len(model.incoming(task.id, "enqueues")) - len(model.incoming(task.id, "schedules")),
                -int(bool(task.attrs.get("retries"))), task.id)
    selected = sorted(tasks, key=score)[:4]
    workers = model.of_kind(Kind.WORKER)
    for task in selected:
        t.comp(task)
        producers = model.incoming(task.id, "enqueues")
        worker = next((model.get(r.source) for r in model.incoming(task.id, "executes")), None)
        queue = None
        if worker is not None:
            queue = next((model.get(r.target) for r in model.outgoing(worker.id, "consumes")), None)
        for rel in producers[:2]:
            src = model.get(rel.source)
            if src is None:
                continue
            t.comp(src)
            t.rel(rel)
            s.participant(src.id, src.name if src.kind != Kind.TASK else f"{src.name} task")
            if queue is not None:
                t.comp(queue)
                s.participant(queue.id, queue.name)
                s.add(s.msg(src.id, queue.id, f"{task.name}.{rel.label or 'enqueue'}()", rel.verification))
            elif worker is not None:
                s.participant(worker.id, worker.name)
                s.add(s.msg(src.id, worker.id, f"{rel.label or 'enqueue'} {task.name}", rel.verification))
        for rel in model.incoming(task.id, "schedules")[:1]:
            sched = model.get(rel.source)
            if sched is None:
                continue
            t.comp(sched)
            t.rel(rel)
            s.participant(sched.id, sched.name)
            target = queue.id if queue is not None else (worker.id if worker is not None else None)
            if target:
                if queue is not None:
                    s.participant(queue.id, queue.name)
                s.add(s.msg(sched.id, target, f"periodic {task.name} ({rel.label})", rel.verification))
        if worker is None:
            continue
        t.comp(worker)
        s.participant(worker.id, worker.name)
        consume = _rel(model, worker.id, queue.id, "consumes") if queue is not None else None
        if queue is not None:
            s.add(s.msg(queue.id, worker.id, f"deliver {task.name}", consume.verification if consume else I))
        execute = [s.msg(worker.id, worker.id, f"run {task.name}()", V)]
        for rel in model.outgoing(task.id, "uses")[:2]:
            m = model.get(rel.target)
            if m is not None:
                t.rel(rel)
                db = next(iter(model.of_kind(Kind.DATABASE)), None)
                s.participant("db", db.name if db else "Database")
                execute.append(s.msg(worker.id, "db", f"read/write {m.name}", rel.verification))
        for rel in model.outgoing(task.id, "calls")[:1]:
            ext = model.get(rel.target)
            if ext is not None:
                t.comp(ext)
                t.rel(rel)
                s.participant(ext.id, ext.name)
                execute.append(s.msg(worker.id, ext.id, f"{ext.name} API call", rel.verification))
        for rel in model.outgoing(task.id, "enqueues")[:1]:
            nxt = model.get(rel.target)
            if nxt is not None and queue is not None:
                t.rel(rel)
                execute.append(s.msg(worker.id, queue.id, f"chain {nxt.name}", rel.verification))
        opts = task.attrs.get("options", {})
        if task.attrs.get("retries"):
            policy = ", ".join(f"{k}={v}" for k, v in sorted(opts.items())
                               if k in ("max_retries", "retry_backoff", "default_retry_delay", "autoretry_for"))[:70]
            s.add(*execute[:1])
            s.loop(f"retry on failure ({policy or 'self.retry'})", execute[1:] or [execute[0]])
        else:
            s.add(*execute)
    # queues without task definitions (e.g. BullMQ, raw brokers): producers -> queue -> consumers
    shown_queues = {p for p in s.participants}
    for q in queues:
        if q.id in shown_queues:
            continue
        producers = [r for r in model.incoming(q.id) if r.kind in ("publishes", "enqueues")]
        consumers = [r for r in model.incoming(q.id, "consumes")]
        if not producers and not consumers:
            continue
        t.comp(q)
        for rel in producers[:3]:
            src = model.get(rel.source)
            if src is None:
                continue
            t.comp(src)
            t.rel(rel)
            s.participant(src.id, src.name)
            s.participant(q.id, q.name)
            s.add(s.msg(src.id, q.id, f"add job ({rel.label or 'enqueue'})", rel.verification))
        for rel in consumers[:2]:
            w = model.get(rel.source)
            if w is None:
                continue
            t.comp(w)
            t.rel(rel)
            s.participant(w.id, w.name)
            s.add(s.msg(q.id, w.id, "deliver job", rel.verification))
        if not consumers:
            s.participant(q.id, q.name)
            s.note(q.id, "no consumer found in analysed code (UNKNOWN) - check other services")
    for w in workers:
        if w.attrs.get("in_process"):
            t.comp(w)
            s.participant(w.id, w.name)
            s.note(w.id, "runs in the web process after the response is sent - no broker, no retries")
    if not s.elements or all(type(e).__name__ == "Participant" for e in s.elements):
        return [Skipped(path, "workflows", "Tasks or queues were found but no producer, worker or schedule could be "
                                           "connected to them")]
    return [t.result(path, "Background jobs", "workflows", SEQ,
                     "Who enqueues each background task, how it reaches a worker, what it touches and how it retries.",
                     s.build().script, ["Up to 4 tasks are shown, prioritised by producers/schedules and retry policy"])]


# --------------------------------------------------------------------------- per-domain workflows
@generator("domain-workflows")
def domain_workflows(model: ArchitectureModel) -> List[Outcome]:
    out: List[Outcome] = []
    routes = routes_by_module(model)
    for mod_id, mod_routes in sorted(routes.items()):
        mod = model.get(mod_id)
        if mod is None or mod.kind != Kind.MODULE:
            continue
        tasks = [c for c in model.of_kind(Kind.TASK) if c.group == mod_id]
        uses = [r for r in model.outgoing(mod_id, "uses") if r.target.startswith("model:")]
        calls = model.outgoing(mod_id, "calls")
        enq = [r for r in model.outgoing(mod_id) if r.kind in ("enqueues", "publishes")]
        richness = sum(bool(x) for x in (tasks, uses, calls, enq))
        if richness < 2:
            continue
        name = slugify((mod.attrs.get("path") or mod.name).rstrip("/").rsplit("/", 1)[-1])
        if name in RESERVED_WORKFLOWS or not name:
            name = f"{name}-domain"
        t = Tracker(model)
        fb = FlowBuilder(f"{mod.name} workflow", "LR", MAX_NODES, MAX_EDGES)
        fb.group("entry", "Entry points")
        for r in mod_routes:
            t.comp(r)
            add_comp(fb, r, "entry")
        t.comp(mod)
        add_comp(fb, mod)
        for r in mod_routes:
            fb.edge(r.id, mod.id, r.attrs.get("handler") or "", inferred=False)
            for rel in model.outgoing(r.id):
                if rel.kind in ("uses", "enqueues", "calls"):
                    tgt = model.get(rel.target)
                    if tgt is not None:
                        t.comp(tgt)
                        add_comp(fb, tgt)
                        t.rel(rel)
                        add_rel(fb, rel)
        for rel in uses + calls + enq:
            tgt = model.get(rel.target)
            if tgt is None:
                continue
            t.comp(tgt)
            add_comp(fb, tgt)
            t.rel(rel)
            add_rel(fb, rel)
        for task in tasks:
            t.comp(task)
            add_comp(fb, task)
            for rel in list(model.outgoing(task.id)) + model.incoming(task.id, "enqueues") + model.incoming(task.id, "schedules"):
                other = model.get(rel.target if rel.source == task.id else rel.source)
                if other is None or other.kind in (Kind.WORKER, Kind.DECISION):
                    continue
                t.comp(other)
                add_comp(fb, other)
                t.rel(rel)
                add_rel(fb, rel)
        for model_rel in uses:
            for rel in model.outgoing(model_rel.target, "stored_in"):
                db = model.get(rel.target)
                if db is not None:
                    t.comp(db)
                    add_comp(fb, db)
                    t.rel(rel)
                    add_rel(fb, rel, "")
        out.append(t.result(f"workflows/{name}.mmd", f"{mod.name} workflow", "workflows", "flowchart",
                            f"End-to-end flow of the {mod.name} domain: its HTTP entry points, the models it "
                            "persists, the jobs it enqueues and the external systems it calls.",
                            fb.build().script, truncation_notes(fb)))
    return out
