# OpenSpec Agent Guide (SmartCope)

Schema: **`spec-driven-with-adr`** (see `openspec/config.yaml`).

## Artifact order

```
proposal → specs → design → adr → tasks
```

| Artifact | Path | Purpose |
|----------|------|---------|
| Proposal | `openspec/changes/<id>/proposal.md` | Why and scope |
| Specs | `openspec/changes/<id>/specs/<capability>/spec.md` | Requirements (delta) |
| Design | `openspec/changes/<id>/design.md` | How for this change |
| ADR | `adr/NNNN-*.md` | Durable architecture (persists after archive) |
| Tasks | `openspec/changes/<id>/tasks.md` | Implementation checklist (mirror of Beads) |

## Execution source of truth

- **Beads (`bd`)** owns what to implement next: `bd ready` → `bd show <id>` → code → `bd close <id>`.
- **`tasks.md`** is a **mirror**: when closing a Beads task, sync matching checkboxes `- [ ]` → `- [x]`.
- Read **`adr/`** for architecture (prefer Interview soundbite over re-reading full `design.md`).
- Read **spec sections** only when the current task needs behavioral contract detail.

## Commands

- `/opsx:propose`, `/opsx:ff` — create change artifacts
- `/openspec-to-beads <change-id>` — after user says **Go!**
- `/opsx:apply` — implement (follow Beads + tiered context in apply skill)
- `/opsx:verify` — verify before archive
- `/opsx:archive` — archive change; sync specs to `openspec/specs/`

## Spec format

- Requirements: `### Requirement:` + `#### Scenario:` (exactly 4 `#` on scenarios)
- Delta headers: `## ADDED Requirements`, `## MODIFIED Requirements`, etc.

See `adr/README.md` for ADR conventions.
