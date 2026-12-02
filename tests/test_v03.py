"""0.3: rules, glossary, decisions, impact, hooks, test plans, design review, compound feature commands,
draft extraction, view, PR text and the benchmark summariser."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from mermaid_lens import feature as feat
from mermaid_lens.checks import check_design, check_texts
from mermaid_lens.cli import main
from mermaid_lens.context import compact_mermaid, get_context, query_terms
from mermaid_lens.design import scan, split_ref
from mermaid_lens.extractors import plan_drafts, write_drafts
from mermaid_lens.hooks import install_hooks, prime
from mermaid_lens.impact import hook_message, impact, ref_matches
from mermaid_lens.knowledge import decisions_excerpt, parse_glossary, parse_rules
from mermaid_lens.pr import pr_description
from mermaid_lens.testplan import change_items, feature_test_plan
from mermaid_lens.validation import errors, validate_script
from mermaid_lens.view import build

REPO = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- knowledge
def test_parse_rules_and_glossary():
    rules = parse_rules("""# Rules
> header with `## R9: not a rule`
## R1: Totals are computed server-side
- tags: order, Total
- code: hooks/orders.js:createFull
- why: never trust the client
- scope: global

## R2: TODO placeholder
- tags: TODO
""")
    assert [r.id for r in rules] == ["R1"]
    r = rules[0]
    assert r.tags == ["order", "total"] and r.code == ["hooks/orders.js:createFull"] and r.is_global
    terms = parse_glossary("## Key concepts (glossary)\n- **COD** (aka: cash on delivery, cash): pay at door\n"
                           "- **Order / Purchase**: placed basket\n- **TODO Term** (aka: x): y\n## Next\n- **No**: x\n",
                           "- **COD** (aka: payment): dup\n- **Campaign** (aka: ad set): ads\n")
    names = {t.term: t.aliases for t in terms}
    assert names["COD"] == ["cash on delivery", "cash", "payment"]
    assert names["Order"] == ["Purchase"] and "Campaign" in names and "No" not in names and len(names) == 3


def test_decisions_excerpt():
    md = "---\nstatus: implemented\n---\n# F\n## Decisions\n- Fee computed server-side.\nTODO more\n## Impact\nx\n"
    assert decisions_excerpt(md) == "- Fee computed server-side."


def test_split_ref():
    assert split_ref("core/x.py:totals_of") == ("core/x.py", "totals_of")
    assert split_ref("src/app/(main)/checkout") == ("src/app/(main)/checkout", None)
    assert split_ref("src/**/*.ts") == ("src/**/*.ts", None)


# --------------------------------------------------------------------------- context
def test_context_returns_rules_decisions_and_compact_sources(acme):
    feat.set_status(acme, "cod-fee", "implemented")
    pkg = get_context("cash on delivery fee on the order total", acme)
    ids = {r["id"] for r in pkg.rules}
    assert {"R1", "R3"} <= ids and "## Rules that apply" in pkg.text
    assert pkg.decisions and "order hook" in pkg.decisions[0]["decision"] and not pkg.truncated and "## Past decisions" in pkg.text
    assert any(p["symbol"] == "createFull" for p in pkg.code_pointers)
    assert all("%% @" not in s["mermaid"] for s in pkg.sources)
    no_ov = get_context("cash on delivery fee", acme, include_overview=False)
    assert "## Overview" not in no_ov.text and len(no_ov.text) < len(pkg.text)


def test_glossary_aliases_drive_retrieval(acme):
    design = scan(acme)
    assert "order" in query_terms("commande", design.glossary)  # alias defined only in the project glossary
    pkg = get_context("commande lifecycle", acme)
    assert pkg.diagrams and pkg.diagrams[0]["path"] == "states/order.mmd"


def test_compact_mermaid_strips_metadata_and_styling():
    text = "---\ntitle: X\n---\n%% @type: flowchart\nflowchart TD\n  a --> b\n  classDef hot fill:#f00\n  style a fill:#f00\n"
    assert compact_mermaid(text) == "flowchart TD\n  a --> b"


# --------------------------------------------------------------------------- impact + hooks
def test_ref_matches_paths_dirs_globs_symbols():
    assert ref_matches("src/lib/shipping.ts", "src/lib/shipping.ts")
    assert ref_matches("src/lib", "src/lib/shipping.ts") and not ref_matches("src/li", "src/lib/shipping.ts")
    assert ref_matches("src/**/*.ts", "src/lib/shipping.ts")
    assert ref_matches("hooks/o.js:createFull", "createFull") and ref_matches("hooks/o.js:createFull", "hooks/o.js")
    assert not ref_matches("hooks/o.js:createFull", "hooks/o.js:other")


def test_impact_and_hook(acme, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    imp = impact(acme, ["src/lib/shipping.ts", "createFull", "nothing/here.py"])
    assert "flows/checkout-validation.mmd" in {d["path"] for d in imp[0].diagrams}
    assert {"R1", "R3"} <= {r["id"] for r in imp[0].rules} and imp[0].features[0]["slug"] == "cod-fee"
    assert [r["id"] for r in imp[1].rules] == ["R1"] and imp[2].empty
    payload = {"session_id": "s1", "cwd": str(acme), "tool_input": {"file_path": str(acme / "src/lib/shipping.ts")}}
    msg = hook_message(acme, payload)
    assert msg and "flows/checkout-validation.mmd" in msg and "R1" in msg
    assert hook_message(acme, payload) is None  # once per file per session
    assert hook_message(acme, {**payload, "session_id": "s2"})
    assert hook_message(acme, {**payload, "tool_input": {"file_path": str(acme / ".mermaid/x.mmd")}}) is None


def test_prime_and_install_hooks(acme):
    text = prime(acme)
    assert "Acme Wear" in text and "R1" in text and "states/order.mmd" in text and len(text) <= 3500
    settings = acme / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"permissions": {"allow": ["Read"]}}))
    install_hooks(acme)
    install_hooks(acme)
    data = json.loads(settings.read_text())
    assert data["permissions"] == {"allow": ["Read"]}
    assert len(data["hooks"]["SessionStart"]) == 1 and len(data["hooks"]["PostToolUse"]) == 1
    assert prime(acme / "c4") == ""


# --------------------------------------------------------------------------- test plans + design review
def test_change_items_per_type():
    old = "stateDiagram-v2\n  [*] --> A\n  A --> B: go\n  B --> [*]\n"
    new = "stateDiagram-v2\n  [*] --> A\n  A --> C: express\n  C --> B: ship\n  B --> [*]\n"
    added, removed = change_items(old, new)
    assert any("A → C" in a and "express" in a for a in added) and any("A → B" in r for r in removed)
    added, _ = change_items(None, "sequenceDiagram\n  participant W as Web\n  participant H as Hooks\n"
                                  "  W->>H: create order\n  alt fails\n    H-->>W: error\n  end\n")
    assert any('Web → Hooks: "create order"' in a for a in added) and any("fails" in a for a in added)
    added, _ = change_items("erDiagram\n  ORDER {\n    string id PK\n  }\n",
                            "erDiagram\n  ORDER {\n    string id PK\n    number cod_fee\n  }\n")
    assert added == ["ORDER.cod_fee (number) is stored, migrated and validated"]
    added, _ = change_items("flowchart TD\n  a[Start] --> b[End]\n",
                            "flowchart TD\n  a[Start] --> c{Express?}\n  c -->|yes| b[End]\n  c -->|no| b\n")
    assert any('when "Express?" is no' in a for a in added)


def test_design_review_checks(acme):
    design = scan(acme)
    texts = {
        "states/thing.mmd": "%% @rules: R99\nstateDiagram-v2\n  [*] --> A\n  A --> B: go\n  C --> A\n",
        "flows/x.mmd": "flowchart TD\n  a[Start] --> d{Valid?}\n  d -->|yes| e[Done]\n",
        "sequences/s.mmd": "sequenceDiagram\n  participant W as Web app\n  participant Q as Quantum ledger\n"
                           "  participant H as Order hooks\n  W->>H: create\n  H->>Q: store\n",
    }
    found = check_texts(texts, design)
    assert any("B has no way out" in m for m in found["states/thing.mmd"])
    assert any("C is unreachable" in m for m in found["states/thing.mmd"])
    assert any("R99" in m for m in found["states/thing.mmd"])
    assert any("thing" in m and "ERD" in m for m in found["states/thing.mmd"])
    assert any("Valid?" in m and "1 branch" in m for m in found["flows/x.mmd"])
    assert any("failure path" in m for m in found["sequences/s.mmd"])
    assert any("Quantum ledger" in m for m in found["sequences/s.mmd"])
    assert not any("Web app" in m for m in found["sequences/s.mmd"])
    assert check_design(design) == {}  # the reference design passes its own review


# --------------------------------------------------------------------------- compound feature commands
def test_start_review_finish_pr_refresh(acme):
    path = feat.start(acme, "Express shipping for checkout")
    f = feat.get_feature(acme, path.name)
    assert f.proposals and "journeys/checkout.mmd" in f.proposals
    j = path / "journeys/checkout.mmd"
    j.write_text(j.read_text().replace("See shipping price: 3: Shopper, Web app",
                                       "See shipping price: 3: Shopper, Web app\n    Choose express: 2: Shopper"))
    md = path / "design.md"
    md.write_text(md.read_text().replace("## Decisions\nTODO", "## Decisions\n- Express is its own fee line.\nTODO"))
    r = feat.review(acme, f.slug)
    assert "Choose express" in r.diff["journeys/checkout.mmd"] and 'user can "Choose express"' in r.test_plan
    assert any("friction" in m for m in r.design_issues["journeys/checkout.mmd"]) and "Problem / goal" in r.todo_sections
    with pytest.raises(feat.FeatureError, match="not approved"):
        feat.finish(acme, f.slug)
    rep = feat.finish(acme, f.slug, approved=True)
    assert rep.approved_now and "journeys/checkout.mmd" in rep.merge.written
    assert (path / "tests.md").exists() and (path / "_before/journeys/checkout.mmd.before").exists()
    assert feat.get_feature(acme, f.slug).status == "implemented"
    assert "Choose express" in feature_test_plan(acme, f.slug)  # still derived after merge, from the snapshot
    pr = pr_description(acme, f.slug)
    assert "**Before**" in pr and "**After**" in pr and "Express is its own fee line" in pr and "- [ ]" in pr
    order = acme / ".mermaid/states/order.mmd"
    order.write_text(order.read_text().replace("@updated: 2026-12-01", "@updated: 2000-01-01") + "%% @draft: x\n")
    assert feat.refresh(acme, [".mermaid/states/order.mmd"]) == ["states/order.mmd"]
    text = order.read_text()
    assert "@draft" not in text and "2000-01-01" not in text


def test_merge_unchanged_proposal_is_not_rewritten(acme):
    feat.new_feature(acme, "Noop", ["states/order.mmd"])
    feat.set_status(acme, "noop", "approved")
    assert feat.merge(acme, "noop").unchanged == ["states/order.mmd"]


def test_cli_feature_and_validate(acme, capsys):
    assert main(["feature", "start", "Gift wrapping", "--project", str(acme)]) == 0
    out = capsys.readouterr().out
    assert "Started feature gift-wrapping" in out and "Design context" in out
    assert main(["feature", "review", "gift-wrapping", "--project", str(acme)]) == 0
    assert "STOP for approval" in capsys.readouterr().out
    assert main(["feature", "finish", "gift-wrapping", "--project", str(acme)]) == 2
    assert main(["feature", "finish", "gift-wrapping", "--approved", "--project", str(acme)]) == 0
    assert "merged gift-wrapping" in capsys.readouterr().out
    bad = acme / ".mermaid/states/broken.mmd"
    bad.write_text("%% @summary: x\n%% @tags: y\nstateDiagram-v2\n  [*] --> A\n  A --> B: go\n")
    assert main(["validate", str(acme)]) == 0
    assert "REVIEW state B has no way out" in capsys.readouterr().out
    assert main(["validate", str(acme), "--review-strict"]) == 1


# --------------------------------------------------------------------------- drafts from code
@pytest.fixture
def codebase(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    files = {
        "orders/models.py": '''
from django.db import models

class Customer(models.Model):
    name = models.CharField(max_length=80)
    email = models.EmailField()

class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        SHIPPED = "shipped", "Shipped"
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE)
    status = models.CharField(max_length=20, choices=Status.choices)
    total = models.DecimalField(max_digits=9, decimal_places=2)

class Base(models.Model):
    class Meta:
        abstract = True
''',
        "billing/db.py": '''
from sqlalchemy import Column, ForeignKey, Integer, String
class Invoice(Base):
    __tablename__ = "invoices"
    id = Column(Integer, primary_key=True)
    number = Column(String)
class Line(Base):
    __tablename__ = "lines"
    id = Column(Integer, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id"))
''',
        "prisma/schema.prisma": '''
model Ticket {
  id     String @id
  status TicketStatus
  userId String
  user   User   @relation(fields: [userId], references: [id])
}
model User {
  id      String   @id
  tickets Ticket[]
}
enum TicketStatus {
  OPEN
  CLOSED
}
''',
        "web/src/types.ts": "export type PaymentStatus = 'authorized' | 'captured' | 'refunded';\n",
        "docker-compose.yml": '''
services:
  web:
    build: .
    depends_on: [db, redis]
  worker:
    build: .
    command: celery -A shop worker
    depends_on: [db, redis]
  db:
    image: postgres:16
  redis:
    image: redis:7
''',
        "requirements.txt": "django>=5\ncelery\nstripe\nposthog\n",
    }
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def test_plan_drafts_from_code(codebase):
    drafts = plan_drafts(codebase, "Shop")
    for rel, text in drafts.items():
        assert not errors(validate_script(text)), (rel, [str(e) for e in errors(validate_script(text))])
        assert "%% @draft:" in text
    erd = drafts["data/erd.mmd"]
    for name in ("Customer", "Order", "Invoice", "Line", "Ticket", "User"):
        assert f"  {name} {{" in erd
    assert "Customer ||--o{ Order : customer" in erd and "Invoice ||--o{ Line : invoice_id" in erd
    assert "User ||--o{ Ticket : user" in erd and "Base" not in erd
    states = drafts["states/order.mmd"]
    assert "[*] --> PENDING" in states and "SHIPPED" in states and "orders/models.py" in states
    assert "states/ticket.mmd" in drafts and "states/payment.mmd" in drafts
    c4 = drafts["c4/containers.mmd"]
    assert 'ContainerDb(db, "Db", "PostgreSQL"' in c4 and 'ContainerQueue(redis' in c4
    assert 'Container(worker, "Worker", "Celery"' in c4 and "Rel(worker, db" in c4
    assert "Stripe" in drafts["c4/context.mmd"] and "PostHog" in drafts["c4/context.mmd"]


def test_init_writes_drafts_and_never_overwrites_authored(codebase, capsys):
    assert main(["init", str(codebase), "--name", "Shop"]) == 0
    assert "Drafted from code" in capsys.readouterr().out
    base = codebase / ".mermaid"
    assert (base / "rules.md").exists() and (base / "data/erd.mmd").exists()
    assert scan(codebase).get("data/erd.mmd").draft
    st = json.loads((main(["status", str(codebase), "--json"]), capsys.readouterr().out)[1])
    assert "data/erd.mmd" in st["drafts"] and not st["healthy"]
    (base / "c4/containers.mmd").write_text("C4Container\n  title Authored\n  Person(u, \"U\")\n")
    results = {r.path: r.status for r in write_drafts(codebase, force=True)}
    assert results["c4/containers.mmd"] == "kept" and results["data/erd.mmd"] == "replaced"
    assert {r.status for r in write_drafts(codebase)} <= {"kept", "exists"}


# --------------------------------------------------------------------------- view, glossary CLI, bench
def test_view_page(acme, tmp_path):
    page, how = build(acme)
    assert "cdn.jsdelivr.net" in how and page.count('class="mermaid"') >= 9 and "Rules" in page
    assert "&lt;" in page or "--&gt;" in page  # diagram text is escaped
    js = tmp_path / "mermaid.min.js"
    js.write_text("window.mermaid={initialize(){},run(){}}; '</script>'")
    page, how = build(acme, str(js))
    assert "fully offline" in how and "cdn.jsdelivr" not in page and "<\\/script>" in page


def test_glossary_cli(acme, capsys):
    assert main(["glossary", str(acme), "--write"]) == 0
    out = capsys.readouterr().out
    assert "Missing candidates" in out and "pocketbase" in out
    assert "Candidates (fill in or delete)" in (acme / ".mermaid/glossary.md").read_text()


def test_bench_summarize_and_report(tmp_path):
    spec = importlib.util.spec_from_file_location("bench_run", REPO / "bench" / "run.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    log = tmp_path / "run.jsonl"
    log.write_text("\n".join(json.dumps(e) for e in [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x" * 50}]}},
        {"type": "result", "total_cost_usd": 1.5, "num_turns": 12, "duration_ms": 61000,
         "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 90,
                   "output_tokens": 400}},
    ]) + "\nnot json\n")
    m = bench.summarize(log)
    assert m["cost_usd"] == 1.5 and m["turns"] == 12 and m["tokens"] == 1500 and m["tool_output_chars"] == 50
    rows = [{"task": "t", "kind": "question", "variant": v, "run": i, "cost_usd": c, "tokens": 1, "turns": 1,
             "duration_s": 1, "check": True} for v, i, c in [("baseline", 1, 2.0), ("baseline", 2, 4.0),
                                                              ("skill", 1, 1.0), ("skill", 2, 2.0)]]
    text = bench.report(rows)
    assert "| t | question | baseline | 2 | 3.0 |" in text and "-50.0%" in text
