# Authoring guide: draw like a senior developer

The diagrams replace reading the code for *understanding*. They must be small, precise and true.

## Levels of abstraction (do not mix them)
1. **Context**: system + people + external systems. No technology inside the system.
2. **Containers**: runnable/deployable units and data stores, with technology and protocols.
3. **Components**: inside one container: the 4-10 parts a developer would name (contexts, services,
   route groups), not every file.
4. **Behaviour**: journeys (user view), flowcharts (rules), states (lifecycles), sequences (interactions).
5. **Data**: ERD of persisted entities with only the fields that matter for behaviour (ids, FKs, status,
   money, dates); not every column.

## Choosing what to draw
- A user goal with several screens → **user journey** (score friction honestly: 1 = painful, 5 = delightful).
- Branching rules, validation, pricing, permissions → **flowchart**.
- Anything with a `status` field → **state machine** (include who/what triggers each transition).
- Anything crossing containers or third parties (auth, payment, webhooks, sync, emails) → **sequence**.
- Do not draw trivial CRUD screens or one-function utilities.

## Naming
- Use the domain's words (Order, Collection, COD, Courier), the same words as `overview.md`'s glossary.
- File names are kebab-case nouns: `journeys/checkout.mmd`, `states/order.mmd`, `sequences/place-order.mmd`.
- Titles say what the diagram is: "Checkout journey", "Order lifecycle".

## Metadata (required: it powers retrieval and staleness checks)
```
%% @type: state                       # catalog type
%% @summary: Order statuses, the events that move an order and who triggers them
%% @tags: order, status, cancel, delivery, cod      # words someone would search for
%% @code: src/lib/customer-orders.ts:setStatus, src/app/(main)/account/orders   # path or path:symbol
%% @rules: R3                          # ids from rules.md this diagram must respect
%% @updated: 2026-12-01
```
`@code` must list real paths (verify with graphify or Glob); add `:symbol` for the function/class that
implements the behaviour, so the agent can jump straight to it (`graphify explain <symbol>`) and
`mermaid-py impact <file|symbol>` can map code back to the design. `mermaid-py status` marks a diagram STALE
when those paths change after the diagram, or disappear. `%% @draft:` marks a generated, unreviewed diagram;
`mermaid-py refresh <path>` clears it once you have reviewed it.

## rules.md and the glossary
- Rules: `## R<n>: <one checkable sentence>` then `- tags:`, `- code:` (path[:symbol]), `- why:`,
  `- scope: global` for rules that apply to every change. 3-8 rules beat 30: only real invariants.
- Glossary (overview.md "Key concepts" or `glossary.md`): `- **Term** (aka: synonyms, abbreviations, words
  users say): definition`. Aliases are what makes `mermaid-py context` find the right diagrams for a task
  phrased in different words, in any domain.
- Review notes from `mermaid-py validate` (dead-end states, single-branch decisions, sequences without a
  failure path, participants missing from C4, entities missing from the glossary) are the questions a senior
  reviewer would ask: fix them or consciously leave them.

## Size and readability
- ≤ ~25 nodes / steps / participants. Split by sub-flow or by container instead of growing a diagram.
- Label every edge that is not obvious; prefer verbs ("places order", "charges card").
- Sequences: one scenario, happy path plus the one or two alternatives that matter (`alt`).

## overview.md
≤ ~80 lines: purpose, actors, glossary, architecture paragraph, key flows (each linking its diagram),
constraints/decisions, code map, open questions. It is read before every change: keep it dense.

## Truthfulness
- Describe the app as it is. Planned behaviour goes in `features/<slug>/` until merged.
- If you cannot verify something (e.g. backend hooks not in the repo), say so in the diagram's summary or
  in overview "Open questions"; do not invent internals.
