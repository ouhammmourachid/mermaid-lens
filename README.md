# mermaid-lens

**Design-first architecture for AI coding agents**, built on
[mermaid-py](https://github.com/ouhammmourachid/mermaid-py).

Before building, a good developer draws a few diagrams: a C4 view of the system, the user journeys, the
business rules, the lifecycle of anything with a status, the important sequences, and the data model.
`mermaid-lens` keeps those diagrams in a `.mermaid/` folder in your repository. Its Claude Code skill
(`/mermaid-lens`) makes the agent work the same way:

- It **reads the design instead of exploring the code**, so it understands your app in one call (~2k tokens).
- It **follows your app's rules** (`rules.md`): the things you would tell a new teammate on day one.
- It **designs larger changes first**, as diagram changes you approve, with a generated test plan.
- It **keeps the design current**: diagrams are merged after each feature and flagged when code moves on.

```
your-app/
└── .mermaid/
    ├── overview.md      what the product is, who uses it, glossary, architecture in one paragraph
    ├── rules.md         invariants: R1, R2, ... (returned with every task they apply to)
    ├── c4/  journeys/  flows/  states/  sequences/  data/      small Mermaid diagrams
    └── features/        proposals, decisions, test plans
```

---

## Contents

1. [Install](#1-install)
2. [Set up a project (once)](#2-set-up-a-project-once)
3. [Daily use in Claude Code](#3-daily-use-in-claude-code)
4. [The feature workflow, step by step](#4-the-feature-workflow-step-by-step)
5. [Writing a good design](#5-writing-a-good-design)
6. [Viewing and sharing the design](#6-viewing-and-sharing-the-design)
7. [Using the CLI without an agent](#7-using-the-cli-without-an-agent)
8. [Configuration](#8-configuration)
9. [Measuring the effect (benchmark)](#9-measuring-the-effect-benchmark)
10. [Troubleshooting](#10-troubleshooting)
11. [Reference](#11-reference)

---

## 1. Install

```bash
git clone <this repository> && cd mermaid-lens
pip install .                       # or: pipx install .
mermaid-py --version                # mermaid-lens 0.3.0
```

(Not on PyPI yet. Once it is published, `pip install mermaid-lens` will do the same.)

Requirements: Python ≥ 3.9. Dependencies (`mermaid-py`, `PyYAML`) are installed automatically.

Then install the Claude Code skill, for all your projects or for one:

```bash
mermaid-py install-skill                          # -> ~/.claude/skills/mermaid-lens
mermaid-py install-skill --project /path/to/app   # -> /path/to/app/.claude/skills/mermaid-lens
```

Optional extras:

| Tool | What it adds |
|---|---|
| graphify (`graphify-out/` in your repo) | The agent finds code faster; `context` includes graphify results automatically. |
| `npm i -g @mermaid-js/mermaid-cli` | `mermaid-py render` writes SVG files locally, and `validate --strict` checks diagrams with the real Mermaid parser. |

> The CLI is installed under two names, `mermaid-py` and `mermaid-lens`. They are identical.

---

## 2. Set up a project (once)

Open Claude Code in your project and run:

```
/mermaid-lens init
```

What happens:

1. **Scaffold and draft from code.** `mermaid-py init` creates `.mermaid/` and generates **draft diagrams**
   from what it can read reliably:
   - the **data model** (ERD) from Django, SQLAlchemy or Prisma models;
   - **state machines** from status enums (Python `Enum`/`TextChoices`, Prisma `enum`, TypeScript unions);
   - **C4 containers and context** from `docker-compose.yml` and your dependency files (Stripe, PostHog,
     OpenAI… become external systems).
2. **The agent reviews the drafts** and adds what code cannot say: the state transitions and who triggers
   them, meaningful relation names, real container labels.
3. **The agent writes the rest:** `overview.md` (with a glossary), 3-8 rules in `rules.md`, the key user
   journeys, the business-rule flowcharts and the cross-system sequences.
4. **It checks everything** (`validate`, `status`) and tells you what it drew and what it is unsure about.

Then:

```bash
mermaid-py install-hooks     # recommended: see below
mermaid-py view              # open .mermaid/rendered/view.html to look at the result
git add .mermaid .claude && git commit -m "Add design (.mermaid)"
```

**Review two files yourself:** `.mermaid/rules.md` and the glossary in `.mermaid/overview.md`. They have
the most influence on how the agent behaves, and you know your app's invariants better than any tool.

### The hooks (recommended)

`mermaid-py install-hooks` adds two hooks to `.claude/settings.json` (existing settings are kept; running it
twice is harmless):

- **Session start:** a short design primer (purpose, architecture, rules, list of diagrams, about 500
  tokens) is added to every new session, so the agent starts oriented without spending a turn on it.
- **After each edit:** when the agent edits a file that a diagram or rule describes, it gets one line like
  *"src/lib/shipping.ts is described by flows/checkout-validation.mmd. Rules: R1 …"*. This happens once per
  file per session, so it stays cheap.

Use `--local` to write `.claude/settings.local.json` instead (not committed).

---

## 3. Daily use in Claude Code

| You type | What the agent does |
|---|---|
| `/mermaid-lens explain checkout` | Answers from the design (`mermaid-py context "checkout"`), opens code only for details. |
| `/mermaid-lens feature add express shipping` | Sizes the change, then follows the small or large path below. |
| `/mermaid-lens sync` | After code changed outside the workflow: finds stale diagrams and updates them. |
| `/mermaid-lens status` | Shows design health: invalid, stale or draft diagrams, open features. |

You don't always need the slash command. With the skill installed (and the hooks), asking normally
("how does approval work?", "add a spending warning") is enough: the agent uses the design on its own.

### Small change or large change?

The agent decides this first, because it decides how much ceremony is worth it.

- **Small:** stays inside one component. No new container, data field, state or external system.
  *Example: rename a label, fix a validation message, adjust a query.*
  The agent gets the context, implements, and if a diagram showed the old behaviour it edits the diagram and
  runs `mermaid-py refresh <diagram>`. No proposal, no approval stop.
- **Large:** anything else. *Example: a new fee, a new status, a new integration, a change across the web app
  and the backend.* The agent designs it first and **stops for your approval** (next section).

---

## 4. The feature workflow, step by step

For a large change, the agent works through five steps. You only take part in step 3.

**1. Start.** One command creates the proposal and loads the context:

```bash
mermaid-py feature start "Express shipping"
```

It creates `.mermaid/features/express-shipping/` with `design.md` and copies of the diagrams the feature
affects (chosen automatically, or with `--from flows/checkout-validation.mmd`). It also prints the context:
the rules that apply, the relevant diagrams, past decisions on the topic and where the code is.

**2. Propose.** The agent edits the copied diagrams to show the new behaviour and fills `design.md`: goal,
proposed design, **Decisions** (what was chosen, why, what was rejected), impact, implementation plan.

**3. Review, then you approve.** The agent runs:

```bash
mermaid-py feature review express-shipping
```

and shows you the result:

```
REVIEW flows/checkout-validation.mmd: decision "Express chosen?" has 1 branch(es); show the "no"/error path too
=== flows/checkout-validation.mmd
-  price --> total[Display total = subtotal + shipping]
+  price --> express{Express chosen?}
+  express -->|yes| fee[Add express fee]
...
# Test plan: Express shipping
- [ ] when "Express chosen?" is yes → Add express fee
- [ ] transition Confirmed → Express on "express selected"
- [ ] R1: Order totals are computed server-side in the order hooks
```

Read the diff the way you would read a design document. **Nothing is coded until you say yes.** If you want
changes, say so; the agent revises the proposal and reviews again.

**4. Implement.** The agent finds the code (code anchors, graphify, then search), implements, and writes the
tests from the test plan.

**5. Finish.** One command validates, records your approval, saves the test plan, merges the design and
updates the index:

```bash
mermaid-py feature finish express-shipping --approved
```

Optionally, a pull-request description in design terms (goal, decisions, before/after diagrams, test plan):

```bash
mermaid-py feature pr express-shipping --out pr.md
```

GitHub renders the ` ```mermaid ` blocks, so reviewers see the design change, not only the code diff.

The feature folder stays in `.mermaid/features/` as a record. The next time someone works on shipping, its
**Decisions** come back in the context, so settled questions are not argued again.

---

## 5. Writing a good design

The agent writes most of it, but these are the parts worth your attention.

### Rules (`.mermaid/rules.md`)

The invariants of your app. Short, checkable, 3-8 of them:

```markdown
## R1: Order totals are computed server-side in the order hooks
- tags: order, total, price, fee, checkout
- code: pb_hooks/orders.pb.js:createFull
- why: the client total is display-only, so a tampered request cannot change what the shopper pays
- scope: global
```

- `tags`: words that make the rule match a task.
- `code`: where it is enforced (`path` or `path:symbol`).
- `scope: global`: returned for every task, not just matching ones.

Diagrams point at rules with `%% @rules: R1, R3`. The agent must respect every rule returned for its task,
in the design, the code and the tests, and must ask you before breaking one.

### Glossary (in `overview.md`)

```markdown
## Key concepts (glossary)
- **COD** (aka: cash on delivery, cash, payment): the default payment method.
- **Order** (aka: purchase, checkout, commande): a placed purchase; see `states/order.mmd`.
```

The `aka:` aliases are how `context` connects the words in a request ("cash", "commande") to the right
diagrams. Add the words your users, your team and your code actually use, in every language you work in.
`mermaid-py glossary` lists terms that appear in the design but are missing from the glossary
(`--write` appends them to `.mermaid/glossary.md` for you to fill in).

### Diagram metadata

Every diagram starts with metadata in Mermaid comments (any renderer ignores them):

```
---
title: Order lifecycle
---
%% @type: state
%% @summary: Order statuses, the events that move an order and who triggers them
%% @tags: order, status, cancel, delivery, cod
%% @code: src/lib/customer-orders.ts:setStatus, src/app/(main)/account/orders
%% @rules: R3
%% @updated: 2026-12-01
stateDiagram-v2
  [*] --> Pending: shopper places order
  Pending --> Confirmed: operator confirms by phone
  ...
```

- `@summary` and `@tags` drive search, so be specific.
- `@code` lists the files (or `file:function`) the diagram describes. It powers "where is the code",
  `impact` and stale detection.
- `@draft` marks a generated diagram nobody has reviewed yet. `mermaid-py refresh <path>` removes it.

### Quality bar

One concern per diagram, at most ~25 nodes, real names from your domain. Decisions show their "no" path,
every state has a way out, and cross-system sequences show what happens on failure. `mermaid-py validate`
checks syntax and adds **REVIEW** notes for these questions; fix them or leave them on purpose.

### Diagram types

| `mermaid-py new <type>` | Mermaid | Default path | Draw it for |
|---|---|---|---|
| `c4-context` | `C4Context` | `c4/context.mmd` | the system, its users and external systems (always) |
| `c4-container` | `C4Container` | `c4/containers.mmd` | apps, APIs, databases, queues and how they talk (always) |
| `c4-component` | `C4Component` | `c4/components-<name>.mmd` | the parts inside one container |
| `deployment` | `C4Deployment` | `deployment/deployment.mmd` | where things run, when hosting matters |
| `user-journey` | `journey` | `journeys/<name>.mmd` | each key user goal, with friction scores 1-5 |
| `flowchart` | `flowchart` | `flows/<name>.mmd` | business rules, validation, pricing, permissions |
| `state` | `stateDiagram-v2` | `states/<name>.mmd` | every entity with a status field |
| `sequence` | `sequenceDiagram` | `sequences/<name>.mmd` | scenarios that cross systems (auth, payment, webhooks) |
| `erd` | `erDiagram` | `data/erd.mmd` | the persistent data model |
| `class` | `classDiagram` | `data/domain-model.mmd` | domain objects with behaviour |

### A complete example

[`examples/acme-shop/.mermaid/`](examples/acme-shop/.mermaid/index.md) is the reference design of a fictional
mobile-first store: 9 diagrams, 3 rules, a glossary with aliases, and a feature proposal with decisions.

| C4 containers | Checkout journey |
|---|---|
| ![containers](examples/acme-shop/.mermaid/rendered/c4/containers.svg) | ![journey](examples/acme-shop/.mermaid/rendered/journeys/checkout.svg) |

| Order lifecycle | Place-order sequence |
|---|---|
| ![order](examples/acme-shop/.mermaid/rendered/states/order.svg) | ![sequence](examples/acme-shop/.mermaid/rendered/sequences/place-order.svg) |

Try it:

```bash
cd examples/acme-shop
mermaid-py context "add a cash on delivery fee"
mermaid-py feature review cod-fee
mermaid-py view
```

---

## 6. Viewing and sharing the design

| Command | Result |
|---|---|
| `mermaid-py view` | `.mermaid/rendered/view.html`: one page with the overview, rules, every diagram rendered, and the features. Diagrams stay in the page; nothing is uploaded. |
| `mermaid-py view --mermaid-js path/to/mermaid.min.js` | The same, fully offline (the library is embedded). Without it, the page loads only the Mermaid library from a CDN. `node_modules/mermaid` is used automatically if present. |
| `mermaid-py feature pr <slug>` | A pull-request description with before/after diagrams. |
| `mermaid-py render` | SVG files in `.mermaid/rendered/` (needs mermaid-cli). |
| GitHub / GitLab | Both render ` ```mermaid ` blocks, so PR descriptions and markdown docs show the diagrams. |

`render --renderer ink` uses the public mermaid.ink service and **uploads diagram text**. It is never used
unless you ask for it.

---

## 7. Using the CLI without an agent

Everything the agent does is a plain command, so you can use the design yourself or in CI.

**Understand**

```bash
mermaid-py context "refund an order"           # rules, diagrams, decisions, code anchors for a topic
mermaid-py context "refund" --level 1          # overview + index only
mermaid-py context "refund" --level 3          # every relevant diagram in full
mermaid-py impact src/lib/shipping.ts          # which diagrams, rules and open features describe this file
mermaid-py impact createFull                   # ... or this function
mermaid-py impact --changed                    # ... or everything changed in your working tree
```

**Maintain**

```bash
mermaid-py status                              # health: invalid, stale, drafts, missing metadata, features
mermaid-py validate                            # syntax + REVIEW notes (add --strict for the real parser)
mermaid-py new sequence refund --summary "..." --tags "refund, payment" --code "src/refunds.py:refund"
mermaid-py refresh sequences/refund.mmd        # after editing a diagram by hand
mermaid-py draft --dry-run                     # what would be generated from the code now
mermaid-py index                               # rebuild index.md and manifest.json
```

**In CI** (fail the build when the design is broken or out of date):

```bash
mermaid-py validate && mermaid-py status --check
```

---

## 8. Configuration

`.mermaid/config.json`:

| Key | Default | Meaning |
|---|---|---|
| `system_name` | folder name | Name used in titles and the primer. |
| `context_max_chars` | `8000` | Size budget of `context` output (about 2k tokens). |
| `context_graphify` | `true` | Include `graphify query` results in `context` when `graphify-out/` exists. |
| `check_code_refs` | `true` | Flag diagrams as STALE when their `@code` files change. |
| `renderer` | `"auto"` | `render` backend: `auto` (local mermaid-cli only), `mmdc`, `ink`, `none`. |

---

## 9. Measuring the effect (benchmark)

Does the skill pay off on **your** codebase? `bench/run.py` runs the same tasks with and without the skill
in headless Claude Code sessions, on copies of your repository (the original is never touched), and reports
the median cost, tokens, turns and duration, plus whether your tests passed.

```bash
cp bench/tasks.example.yaml my-tasks.yaml        # write 3-6 tasks for your app: questions, small, feature
python bench/run.py --repo ~/code/myapp --tasks my-tasks.yaml --runs 3 --dry-run   # plan only, free
python bench/run.py --repo ~/code/myapp --tasks my-tasks.yaml --runs 3
python bench/run.py --report bench/results/<timestamp>                              # print a report again
```

The repository must already have a `.mermaid/` design (the one-time `init` is not part of the comparison).
**This costs real money:** a feature task is roughly $3-4 per run. Use at least 3 runs, because a single
run varies by about ±10%.

---

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| `mermaid-py: command not found` in Claude Code | Install it into the environment on Claude Code's `PATH`. The skill can also fall back to `python3 scripts/mermaid_py.py` inside the skill folder. |
| `context` returns the wrong diagrams | Add `aka:` aliases to the glossary and sharper `@tags`/`@summary`; run `mermaid-py glossary`. |
| A diagram is marked STALE | Its `@code` files changed. Check whether the behaviour changed, update the diagram, `mermaid-py refresh <path>`. Use `/mermaid-lens sync` for many. |
| Drafts look noisy | They are starting points. Delete what does not matter, or `mermaid-py init --no-draft`. `draft` never overwrites a diagram without `@draft`. |
| `validate` shows REVIEW notes | They are design questions, not errors. Fix them or leave them on purpose; `--review-strict` makes them fail. |
| `render` says no renderer | Install mermaid-cli, or use `mermaid-py view` (browser rendering, no install). |
| Hooks do nothing | Restart Claude Code after `install-hooks`; check `.claude/settings.json`; `mermaid-py prime` should print the primer. |

---

## 11. Reference

### All commands

| Command | Purpose |
|---|---|
| `init [path] [--name NAME] [--no-draft]` | Create `.mermaid/` (overview and rules templates, config, index) and draft diagrams from code. Never overwrites. |
| `draft [path] [--force] [--dry-run]` | (Re)generate drafts: ERD, states, C4. `--force` replaces only unreviewed drafts. |
| `context "topic" [path] [--level 1/2/3] [--no-graphify] [--no-overview] [--json] [--tokens]` | Everything relevant to a task, within a size budget. |
| `feature start "<name>" [--from DIAGRAM...] [--no-context]` | Create a proposal and print the context. |
| `feature review <slug>` | TODOs, invalid diagrams, REVIEW notes, diff, test plan. |
| `feature finish <slug> --approved` | Validate, approve, write `tests.md`, merge, re-index. |
| `feature tests <slug>` / `feature pr <slug> [--out FILE]` | Test plan / pull-request description. |
| `feature new\|diff\|approve\|reject\|merge <slug>`, `feature list` | The individual steps. |
| `impact <file\|file:symbol\|symbol>... [--changed] [--json]` | Code → design. `--hook` is the PostToolUse mode. |
| `refresh [diagram...]` | Stamp `@updated`, clear `@draft`, validate, index (default: diagrams changed in git). |
| `status [path] [--check] [--brief] [--json]` | Design health. |
| `validate [path] [--strict] [--no-review] [--review-strict] [--json]` | Syntax and design review. |
| `glossary [path] [--write]` | Terms missing from the glossary. |
| `new <type> [name] [--summary --tags --code --title --path] [--feature SLUG]` | Create a diagram from a template. |
| `types` | The diagram catalog. |
| `index [path]` | Rebuild `index.md` and `manifest.json`. |
| `view [path] [--out FILE] [--mermaid-js FILE]` | One HTML page with the whole design. |
| `render [path] [--renderer auto\|mmdc\|ink\|none] [--only DIAGRAM]` | SVG previews. |
| `prime [--max-chars N]` | The session primer (used by the hook). |
| `install-hooks [--project PATH] [--local]` | Install the SessionStart and PostToolUse hooks. |
| `install-skill [--project PATH \| --dest DIR] [--force]` | Install the Claude Code skill. |

### `.mermaid/` layout

```
.mermaid/
├── overview.md            purpose, actors, glossary (aka: aliases), architecture, key flows, constraints, code map
├── rules.md               invariants R1, R2, ...
├── glossary.md            optional extra glossary
├── index.md               generated: every diagram with its summary
├── manifest.json          generated: machine-readable index
├── config.json            settings (section 8)
├── c4/                    context.mmd, containers.mmd, components-<container>.mmd
├── journeys/  flows/  states/  sequences/  data/  deployment/
├── features/<slug>/       design.md, proposed diagrams, tests.md, _before/ (pre-merge snapshot)
├── rendered/              SVGs and view.html
└── notes/                 yours; never touched
```

### Python API

```python
from mermaid_lens import get_context, impact, project_status, start_feature, finish_feature

pkg = get_context("cash on delivery fee", "path/to/app")
print(pkg.text, pkg.rules, pkg.token_estimate)
print(impact("path/to/app", ["src/lib/shipping.ts"])[0].to_dict())
```

Also exported: `scan`, `write_index`, `new_feature`, `merge_feature`, `check_design`, `feature_test_plan`,
`write_drafts`, `validate_script`, `TYPES`.

### Development

```bash
pip install -e ".[dev]"
pytest                                            # offline suite
MERMAID_LENS_NETWORK_TESTS=1 pytest -m network    # also parse templates with real Mermaid (uses mermaid.ink)
```

The earlier code-analysis engine (v0.1) is kept at the git tag `analyzer-v0.1`.

### Limitations

- The tools check syntax, metadata and design heuristics, not whether a diagram is **true**. Review proposals
  before approving them.
- Drafts read code structure only (models, enums, compose, dependency files). Transitions, relation meaning
  and business rules still come from the agent and you; unusual model patterns may be missed.
- Search is keyword-based (titles, tags, summaries, labels, glossary aliases). Good tags and aliases matter.
- STALE is a signal that files changed, not proof that the design is wrong.
- Mermaid still labels its C4 syntax experimental; C4 layouts are automatic.
