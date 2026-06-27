<!-- OPENSPEC:START -->

# OpenSpec Instructions

These instructions are for AI assistants working in this project.

Always open `@/openspec/AGENTS.md` when the request:

- Mentions planning or proposals (words like proposal, spec, change, plan)
- Introduces new capabilities, breaking changes, architecture shifts, or big performance/security work
- Sounds ambiguous and you need the authoritative spec before coding

Use `@/openspec/AGENTS.md` for artifact paths, schema, and execution rules.

Keep this managed block so 'openspec update' can refresh the instructions.

<!-- OPENSPEC:END -->

# Unified Workflow

We operate in a cycle: **OpenSpec (What) → Beads (How) → Code (Implementation)**.

## 1. Intent Formation

The user initiates with:
`/opsx:propose "Add 2FA authentication"`

OpenSpec creates a change folder (`openspec/changes/<change-id>/`) with artifacts per schema **`spec-driven-with-adr`**:

- `proposal.md` — business value and scope
- `specs/<capability>/spec.md` — requirements per capability
- `design.md` — technical design for this change
- `adr/NNNN-*.md` — durable architecture decisions (repo root, not inside the change folder)
- `tasks.md` — implementation checklist

**Agent Goal**: Edit artifacts until they represent a signable contract.

**DO NOT proceed to step 2 until the user says "Go!" in English.**

## 2. Task Transformation

After approval, run:
`/openspec-to-beads <change-id>`

1. Read change files (proposal, specs, design, tasks).
2. Create a Beads epic referencing `openspec/changes/<change-id>/`.
3. Create Beads tasks (coarse-grained by phase is OK).
4. Set dependencies (`bd dep add`).

## 3. Execution

**Beads is the source of truth for what to work on.**

```
bd ready → bd show <id> → implement → bd close <id> → sync tasks.md checkbox
```

- Only work on tasks from `bd ready`.
- After `bd close`, update matching items in `openspec/changes/<id>/tasks.md` to `[x]`.
- For architecture context, read `adr/` (soundbite first); avoid re-reading full `design.md` every session.
- Read spec sections only when the current task needs them.

## 4. Fixation

When Beads epic and tasks are complete:

- `/opsx:verify <change-id>` — verify implementation vs specs
- `/opsx:archive <change-id>` — archive; sync specs to `openspec/specs/`

---

## Agent Mental Checklist

1. **Start**: Active OpenSpec change? → read `proposal.md`; use `bd ready` for current work.
2. **Plan**: Tasks in Beads? → if no, `/openspec-to-beads`.
3. **Align**: Beads status ↔ `tasks.md` checkboxes ↔ code.

---

## Landing the Plane (Session Completion)

**When ending a work session**, you MUST complete ALL steps below.

1. **File issues** for remaining work (`bd create`)
2. **Run quality gates** (tests, linters) if code changed
3. **Update issue status** — `bd close`; sync `tasks.md`
4. **Persist code** (choose based on branch type):

   **Feature branch with upstream** (has remote tracking):
   ```bash
   git pull --rebase
   bd dolt push
   git push
   git status   # must show up to date with origin
   ```

   **Ephemeral branch (no upstream)** — merged to main locally:
   ```bash
   bd dolt pull
   git add <files> && git commit -m "..."
   git checkout main && git merge <branch>
   bd dolt push
   ```

5. **Hand off** — context for next session

**CRITICAL:** Work is NOT complete until code is on main (via push or local merge).

## Issue Tracking

Run `bd prime` for full Beads workflow.

- `bd ready` — unblocked work
- `bd show <id>` — task context
- `bd close <id>` — complete + sync tasks.md
