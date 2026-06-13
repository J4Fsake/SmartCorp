---
name: /openspec-to-beads
id: openspec-to-beads
category: OpenSpec
description: Use this command after an OpenSpec change is approved (user said Go!).
---

## What to do

1. Ask the user (if not provided) which OpenSpec change ID to use.
2. Read:
   - `openspec/changes/<id>/proposal.md`
   - `openspec/changes/<id>/tasks.md`
   - any `openspec/changes/<id>/specs/**/spec.md`
3. Based on these files:
   - Create a Beads epic: `bd create "Implement <feature-name>" --type epic --priority 0 --description "See openspec/changes/<id>/."`
   - For each phase in `tasks.md` (## headings), create a child task with mapped checkbox range in description.
   - Add dependencies: `bd dep add <child-id> <parent-id>` (infra → backend → API → tests).
4. Run `bd ready` and summarize ready tasks.
5. Print epic ID, task IDs, dependency graph.

## Sync rule (mandatory during implementation)

- **Beads = source of truth** for progress.
- On `bd close <id>`: update matching `- [ ]` → `- [x]` in `openspec/changes/<id>/tasks.md`.
- Do not tick tasks.md without closing the corresponding Beads task (or document why tasks are 1:many).

## Beads mapping (retrieval-pipeline reference)

| Beads ID | Section | tasks.md |
|----------|---------|----------|
| SmartCope-3fx | §1 Config | 1.1–1.3 |
| SmartCope-amz | §2 Pipeline | 2.1–2.5 |
| SmartCope-054 | §3 Reranker | 3.1–3.4 |
| SmartCope-0m7 | §4 Score | 4.1–4.3 |
| SmartCope-1bb | §5 Citations | 5.1–5.2 |
| SmartCope-ysr | §6 Retrieve API | 6.1–6.4 |
| SmartCope-wvd | §7 RAG | 7.1–7.7 |
| SmartCope-jaz | §8 Chat API | 8.1–8.3 |
| SmartCope-vjy | §9 Audit | 9.1–9.3 |
| SmartCope-z7q | §10 Eval | 10.1–10.4 (in progress) |
| SmartCope-wdf | §11 Integration | 11.1–11.3 |
