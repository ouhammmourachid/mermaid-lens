# Diagram catalog

`mermaid-py types` prints this list; `mermaid-py new <type> [name]` writes a valid starter at the standard
path. Every template has been checked against the real Mermaid parser.

| Type | Mermaid | Path | Draw it to show | Bootstrap |
|---|---|---|---|---|
| `c4-context` | `C4Context` | `c4/context.mmd` | the system as one box, its users and external systems | yes |
| `c4-container` | `C4Container` | `c4/containers.mmd` | apps, APIs, DBs, queues, workers and how they talk | yes |
| `c4-component` | `C4Component` | `c4/components-<container>.mmd` | inside ONE container: modules/contexts/services | yes (main container) |
| `deployment` | `C4Deployment` | `deployment/deployment.mmd` | where each container runs | when hosting matters |
| `user-journey` | `journey` | `journeys/<goal>.mmd` | a user goal step by step, satisfaction 1-5 (friction) | yes (each key goal) |
| `flowchart` | `flowchart` | `flows/<process>.mmd` | business rules / decisions / error paths | yes (rule-heavy processes) |
| `state` | `stateDiagram-v2` | `states/<entity>.mmd` | an entity's lifecycle: states, events, who triggers | yes (each status field) |
| `sequence` | `sequenceDiagram` | `sequences/<scenario>.mmd` | one scenario across containers over time | yes (key scenarios) |
| `erd` | `erDiagram` | `data/erd.mmd` | persistent entities, key fields, cardinalities | yes |
| `class` | `classDiagram` | `data/domain-model.mmd` | domain objects with behaviour / shared types | when rules live on objects |

## Syntax essentials (the subset the validator checks)

**C4**: one statement per line; elements `Person|System|System_Ext|Container|ContainerDb|Component(alias, "Label", "Tech", "Description")`,
boundaries `System_Boundary(alias, "Label") {` … `}`, relations `Rel(from, to, "label", "protocol")`.
Every alias used in `Rel` must be declared.

**journey**: `section Name`, then `Task description: <score 1-5>: Actor, Actor`. No colons inside task text.

**flowchart**: `flowchart TD|LR`; nodes `id[Text]`, `id([Start/End])`, `id{Decision?}`, `id[/Input/]`;
edges `a --> b`, `a -->|label| b`, `a -.-> b`. Ids: letters/digits/underscore, never `end`.

**stateDiagram-v2**: `[*] --> A`, `A --> B: event / who`, composite `state X {` … `}`, notes `note right of A` … `end note`.

**sequenceDiagram**: `actor U as User`, `participant A as API`, `A->>B: call`, `B-->>A: reply`,
blocks `alt` / `else` / `opt` / `loop` / `par` … `end`. Avoid `;` and `#` in messages.

**erDiagram**: `A ||--o{ B : label`; attribute blocks `A {` `type name PK|FK|UK` `}`.

**classDiagram**: `class X {` members `}`, relations `A <|-- B`, `A "1" *-- "many" B : label`.

Validate with `mermaid-py validate` (offline) or `mermaid-py validate --strict` (real Mermaid via local `mmdc`;
use `--renderer ink` only with the user's consent: it uploads the diagram text to mermaid.ink).
