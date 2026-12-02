"""Catalog of design diagram types: purpose, location in ``.mermaid/`` and starter templates.

These are the diagrams a developer draws *before* building: C4 views for structure, user journeys and
flowcharts for behaviour, state machines for lifecycles, sequences for interactions, ERD / class
diagrams for data. Templates are valid Mermaid and carry the metadata header the index understands.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

META_KEYS = ("type", "summary", "tags", "code", "rules", "updated", "status", "draft")


@dataclass(frozen=True)
class DiagramType:
    key: str
    name: str
    header: str  # first Mermaid keyword
    folder: str
    default_file: Optional[str]  # fixed file name for singleton views (e.g. c4/context.mmd)
    purpose: str
    when: str
    bootstrap: bool  # part of the recommended initial design set
    body: str  # template body (after metadata), may use {system}


TYPES: List[DiagramType] = [
    DiagramType(
        "c4-context", "C4 system context", "C4Context", "c4", "context.mmd",
        "The system as one box: who uses it and which external systems it depends on.",
        "Always. The first diagram anyone should read.", True,
        """C4Context
  Person(user, "User", "Who uses the system and why")
  System(system, "{system}", "What the system does in one line")
  System_Ext(external, "External system", "A third-party service the system depends on")
  Rel(user, system, "Uses", "HTTPS")
  Rel(system, external, "Sends data to", "HTTPS/JSON")
""",
    ),
    DiagramType(
        "c4-container", "C4 containers", "C4Container", "c4", "containers.mmd",
        "Deployable/runnable units (apps, APIs, databases, queues, workers) and how they talk.",
        "Always. Defines the boundaries every feature must respect.", True,
        """C4Container
  Person(user, "User")
  System_Boundary(system, "{system}") {
    Container(web, "Web app", "Framework", "User interface")
    Container(api, "API", "Framework", "Business logic")
    ContainerDb(db, "Database", "Engine", "What is stored")
  }
  System_Ext(external, "External system", "Third-party service")
  Rel(user, web, "Uses", "HTTPS")
  Rel(web, api, "Calls", "JSON/HTTPS")
  Rel(api, db, "Reads/writes")
  Rel(api, external, "Calls", "HTTPS")
""",
    ),
    DiagramType(
        "c4-component", "C4 components", "C4Component", "c4", None,
        "The main components inside ONE container (modules, services, contexts) and their dependencies.",
        "For each container that has non-trivial internal structure.", True,
        """C4Component
  Container_Boundary(container, "Container name") {
    Component(ui, "UI layer", "Pages / views", "What the user sees")
    Component(state, "State", "Stores / contexts", "Client or domain state")
    Component(services, "Services", "Modules", "Business rules and API access")
  }
  System_Ext(backend, "Backend", "Where data lives")
  Rel(ui, state, "Reads/updates")
  Rel(state, services, "Calls")
  Rel(services, backend, "Requests", "HTTPS")
""",
    ),
    DiagramType(
        "deployment", "Deployment", "C4Deployment", "deployment", "deployment.mmd",
        "Where each container runs (hosting, regions, managed services).",
        "When hosting matters for a change (new service, queue, cron, region).", False,
        """C4Deployment
  Deployment_Node(hosting, "Hosting provider", "e.g. Vercel / AWS / VPS") {
    Container(web, "Web app", "Framework")
  }
  Deployment_Node(data, "Managed data service", "e.g. PostgreSQL / PocketBase") {
    ContainerDb(db, "Database", "Engine")
  }
  Rel(web, db, "Reads/writes", "HTTPS")
""",
    ),
    DiagramType(
        "user-journey", "User journey", "journey", "journeys", None,
        "What a user tries to achieve, step by step, with satisfaction scores (1-5) to show friction.",
        "For each key user goal (onboarding, purchase, support...).", True,
        """journey
  section Discover
    Arrive on the site: 3: User
    Find what they need: 4: User
  section Act
    Complete the main action: 3: User, System
  section Follow up
    Get confirmation: 5: User
""",
    ),
    DiagramType(
        "flowchart", "Flowchart", "flowchart", "flows", None,
        "Business process or decision logic (rules, validation, branching, error paths).",
        "For processes with decisions: checkout rules, pricing, permissions, imports.", True,
        """flowchart TD
  start([Start]) --> input[/Input/]
  input --> check{Valid?}
  check -->|yes| process[Process]
  check -->|no| error[Show error]
  error --> input
  process --> done([Done])
""",
    ),
    DiagramType(
        "state", "State machine", "stateDiagram-v2", "states", None,
        "Lifecycle of an entity: its states, the events that move it, who/what triggers them.",
        "For every entity with a status field (order, payment, subscription, ticket...).", True,
        """stateDiagram-v2
  [*] --> Draft
  Draft --> Active: activate
  Active --> Suspended: suspend
  Suspended --> Active: resume
  Active --> Closed: close
  Closed --> [*]
""",
    ),
    DiagramType(
        "sequence", "Sequence", "sequenceDiagram", "sequences", None,
        "Interactions between actors and containers/components over time for one scenario.",
        "For key scenarios that cross boundaries (auth, payment, sync, notifications).", True,
        """sequenceDiagram
  actor U as User
  participant W as Web app
  participant A as API
  participant D as Database
  U->>W: Performs action
  W->>A: Request
  A->>D: Query
  D-->>A: Rows
  A-->>W: Response
  W-->>U: Shows result
""",
    ),
    DiagramType(
        "erd", "Entity-relationship", "erDiagram", "data", "erd.mmd",
        "Persistent data: entities, key attributes and cardinalities.",
        "Always when the app stores data.", True,
        """erDiagram
  USER ||--o{ ORDER : places
  ORDER ||--|{ ORDER_ITEM : contains
  PRODUCT ||--o{ ORDER_ITEM : "ordered as"
  USER {
    string id PK
    string email
  }
  ORDER {
    string id PK
    string user_id FK
    string status
  }
""",
    ),
    DiagramType(
        "class", "Domain model", "classDiagram", "data", "domain-model.mmd",
        "Domain concepts with behaviour and invariants (richer than an ERD), or key frontend types.",
        "When rules live on objects (pricing, permissions) or types are shared across layers.", False,
        """classDiagram
  class Order {
    +String id
    +String status
    +total() Money
  }
  class OrderItem {
    +int quantity
    +Money unitPrice
  }
  Order "1" *-- "many" OrderItem : contains
""",
    ),
]

BY_KEY: Dict[str, DiagramType] = {t.key: t for t in TYPES}
BY_HEADER: Dict[str, DiagramType] = {t.header: t for t in TYPES}
ALIASES = {"journey": "user-journey", "c4": "c4-context", "context": "c4-context", "containers": "c4-container",
           "container": "c4-container", "component": "c4-component", "components": "c4-component",
           "flow": "flowchart", "statechart": "state", "state-machine": "state", "er": "erd",
           "seq": "sequence", "domain": "class"}
HEADER_TYPES = {"graph": "flowchart", "stateDiagram": "state", "C4Dynamic": "sequence"}


def resolve(key: str) -> DiagramType:
    k = key.strip().lower()
    k = ALIASES.get(k, k)
    if k not in BY_KEY:
        raise KeyError(f"unknown diagram type {key!r}; choose one of: {', '.join(BY_KEY)}")
    return BY_KEY[k]


def type_for_header(header: str) -> Optional[DiagramType]:
    if header in BY_HEADER:
        return BY_HEADER[header]
    if header in HEADER_TYPES:
        return BY_KEY[HEADER_TYPES[header]]
    return None


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "diagram"


def default_path(dtype: DiagramType, name: Optional[str] = None) -> str:
    if dtype.default_file and not name:
        return f"{dtype.folder}/{dtype.default_file}"
    stem = slugify(name or dtype.key)
    if dtype.key == "c4-component" and not stem.startswith("components-"):
        stem = f"components-{stem}"
    return f"{dtype.folder}/{stem}.mmd"


def today() -> str:
    return _dt.date.today().isoformat()


def render_template(dtype: DiagramType, title: str, system: str = "System", summary: str = "", tags: str = "",
                    code: str = "") -> str:
    title = re.sub(r"[:#\"'{}\[\]|>]", " ", title).strip() or dtype.name
    head = [
        "---",
        f"title: {title}",
        "---",
        f"%% @type: {dtype.key}",
        f"%% @summary: {summary or 'TODO one sentence: what this diagram shows and why it matters'}",
        f"%% @tags: {tags or 'TODO comma separated keywords (features, entities, screens)'}",
        f"%% @code: {code}",
        f"%% @updated: {today()}",
    ]
    body = dtype.body.replace("{system}", system)
    if dtype.header.startswith("C4"):  # C4 diagrams ignore the front-matter title; repeat it in-diagram
        first, _, rest = body.partition("\n")
        body = f"{first}\n  title {title}\n{rest}"
    return "\n".join(head) + "\n" + body


OVERVIEW_TEMPLATE = """# {system}: design overview

> Written and maintained by the agent with the `mermaid-lens` skill. Keep it under ~80 lines:
> this is the first thing read before any change.

## Purpose
TODO: what the product does, for whom, and what success looks like (2-4 lines).

## Users and actors
- TODO: each human actor and external system, one line each.

## Key concepts (glossary)
<!-- One line per domain term. Aliases make `mermaid-py context` match the words people actually use. -->
- **TODO Term** (aka: synonym, abbreviation, the word users say): one-line definition.

## Architecture in one paragraph
TODO: containers, where data lives, main integrations. See `c4/context.mmd` and `c4/containers.mmd`.

## Key flows
- TODO: link each important journey/flow/sequence diagram with one line on when to read it.

## Constraints and decisions
- TODO: hard constraints (i18n/RTL, mobile-first, payment rules, hosting) and important decisions.
  Checkable invariants go in `rules.md` (R1, R2, ...) so they are returned with every relevant task.

## Code map (for graphify / editing)
- TODO: top-level folders and what lives there, one line each.
"""

FEATURE_TEMPLATE = """---
feature: {name}
slug: {slug}
status: proposed
created: {date}
updated: {date}
impacts: [{impacts}]
deleted: []
---

# Feature: {name}

## Problem / goal
TODO: what the user or business needs, and how we will know it works.

## Current design (what exists today)
TODO: summarise the relevant parts of the existing diagrams (cite paths).

## Proposed design
TODO: what changes, in design terms. Every changed or new diagram lives next to this file, at the same
relative path it will have in `.mermaid/` (e.g. `journeys/checkout.mmd`).

| Diagram | Change |
|---|---|
| TODO path | new / changed / deleted: what and why |

## Impact
- Containers/components touched:
- Data changes (entities, fields, migrations):
- States/transitions added:
- External systems:
- Risks and edge cases:

## Decisions
TODO: the choices made and why (one line each), plus alternatives rejected. Future tasks on the same topic
get this section back from `mermaid-py context`, so write what a teammate would need to not re-argue it.

## Implementation plan
TODO: ordered steps. Use graphify (`graphify query/path/explain`) to locate code; list files only after
locating them, never guess paths.

## Open questions
- TODO
"""
