# Feature workflow (large changes): design → approve → implement → finish

Use this when the change adds or changes a container, entity/field, state/transition, external system, or
crosses components. Small changes skip it (see SKILL.md "Size the change").

## 1. Start (one call)
`mermaid-py feature start "<Feature name>"` creates `.mermaid/features/<slug>/design.md`, copies the
diagrams most relevant to the name into the feature folder (override with `--from <diagram>` repeated) and
prints the design context: rules that apply, relevant diagrams, past decisions, code anchors and graphify
hits. Add `--no-overview` if the session primer already showed the overview.

## 2. Propose
- Edit the copies to show the new behaviour (steps, states, messages, fields, relations). Keep `@rules`
  pointing at the rules the diagram must respect.
- New diagram: `mermaid-py new <type> <name> --feature <slug>`. Removal: list it under `deleted:` in the
  front matter of design.md.
- Fill design.md: goal, current design, proposed design table, **Decisions** (choice + why + rejected
  alternatives, one line each; future tasks get this back), impact, implementation plan, open questions.

## 3. Review and ask (mandatory stop)
`mermaid-py feature review <slug>` prints, in one call: TODO sections left in design.md, invalid diagrams,
design review notes (decision without a "no" branch, dead-end or unreachable state, sequence without a failure
path, unknown participant, friction step), the diff against the main design, and the **test plan** derived from
the change. Fix real review notes, then show the user the diff and a short summary and wait. On rejection:
revise, or `mermaid-py feature reject <slug>`.

## 4. Implement
- Locate code: code anchors from step 1 → `graphify explain <symbol>` / `graphify path A B` → narrow Grep.
- `mermaid-py impact <file>` before editing a file you did not expect to touch.
- Write the tests in the test plan (each transition, branch, message, field; removed behaviour asserted gone;
  rules still hold). If reality differs from the design, update the proposal diagrams first.

## 5. Finish (one call)
`mermaid-py feature finish <slug> --approved` validates the proposals, records the approval, writes
`tests.md`, merges into the main design (keeping a `_before/` snapshot), marks the feature implemented and
re-indexes. Then add new files to the diagrams' `@code` (`path` or `path:symbol`) and update `overview.md` if
the glossary or key flows changed.

## Pull request
`mermaid-py feature pr <slug> [--out pr.md]`: goal, decisions, before/after diagrams (GitHub renders them),
test plan. Use it as the PR description.

Low-level commands still exist (`feature new|diff|approve|merge|tests`), but the compound ones above save turns.
