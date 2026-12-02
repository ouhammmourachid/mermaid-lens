"""Diagram catalog templates and the structural validator for every design diagram type."""

from __future__ import annotations

import pytest

from mermaid_lens.catalog import TYPES, default_path, render_template, resolve
from mermaid_lens.design import parse_diagram
from mermaid_lens.rendering import InkRenderer
from mermaid_lens.validation import errors, validate_script


@pytest.mark.parametrize("dtype", TYPES, ids=lambda t: t.key)
def test_templates_are_valid_and_typed(dtype):
    text = render_template(dtype, f"{dtype.name}: example", system="Acme")
    assert not errors(validate_script(text)), [str(i) for i in validate_script(text)]
    d = parse_diagram(text, default_path(dtype, "x"))
    assert d.type == dtype.key
    assert "missing @summary" in d.issues  # placeholder metadata is flagged until the agent fills it


def test_paths_and_aliases():
    assert default_path(resolve("c4-context")) == "c4/context.mmd"
    assert default_path(resolve("journey"), "Checkout Flow") == "journeys/checkout-flow.mmd"
    assert default_path(resolve("component"), "web") == "c4/components-web.mmd"
    assert default_path(resolve("state"), "order") == "states/order.mmd"
    with pytest.raises(KeyError):
        resolve("gantt")


VALID = {
    "journey": "journey\n  title T\n  section A\n    Do thing: 3: User, App\n",
    "state": "stateDiagram-v2\n  [*] --> A\n  A --> B: go\n  state B {\n    [*] --> C\n  }\n  note right of A\n    hi\n  end note\n  B --> [*]\n",
    "class": 'classDiagram\n  class A {\n    +int x\n  }\n  A "1" *-- "many" B : has\n  A <|-- C\n',
    "c4": 'C4Container\n  Person(u, "User")\n  System_Boundary(s, "S") {\n    Container(w, "Web", "Next")\n  }\n  Rel(u, w, "Uses")\n',
}
INVALID = [
    ("journey\n  section A\n    Do thing: 9: User\n", "score must be 1-5"),
    ("journey\n  section A\n    Missing score\n", "journey line must be"),
    ("stateDiagram-v2\n  [*] --> A\n  state B {\n    A --> B\n", "never closed"),
    ("stateDiagram-v2\n  A -> B\n", "cannot parse"),
    ("classDiagram\n  class A {\n    +x\n", "never closed"),
    ('C4Context\n  Person(u)\n', "needs at least"),
    ('C4Context\n  Persn(u, "U")\n', "unknown C4 function"),
    ('C4Container\n  System_Boundary(s, "S") {\n  Container(w, "W")\n', "never closed"),
    ('C4Context\n  Rel(a, b)\n', "needs at least"),
]


@pytest.mark.parametrize("name", VALID)
def test_valid_design_syntax(name):
    assert not errors(validate_script(VALID[name])), [str(i) for i in validate_script(VALID[name])]


@pytest.mark.parametrize("script, needle", INVALID)
def test_invalid_design_syntax(script, needle):
    errs = errors(validate_script(script))
    assert any(needle in e.message for e in errs), [str(e) for e in errs]


def test_c4_undefined_alias_is_warning():
    issues = validate_script('C4Context\n  Person(u, "U")\n  Rel(u, ghost, "calls")\n')
    assert not errors(issues) and any("ghost" in i.message for i in issues)


def test_existing_flowchart_sequence_erd_checks_still_work():
    assert errors(validate_script("flowchart LR\n  a --> end\n"))
    assert errors(validate_script("sequenceDiagram\n  loop x\n  a->>b: y\n"))
    assert errors(validate_script("erDiagram\n  A {\n  int id PK\n"))


@pytest.mark.network
@pytest.mark.parametrize("dtype", TYPES, ids=lambda t: t.key)
def test_templates_parse_in_real_mermaid(dtype, tmp_path):
    InkRenderer(retries=4, backoff=3).render_svg(render_template(dtype, dtype.name, system="Acme"),
                                                 tmp_path / "t.svg")
    assert "<svg" in (tmp_path / "t.svg").read_text(encoding="utf-8")[:2000]
