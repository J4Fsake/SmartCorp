# Cursor User Rules — paste into Cursor Settings → Rules

Replace the weak "Output Token Optimization" block with this (or append below it).
Gates: only `CREATE_TESTS` / `RUN_TESTS` in the **current** user message unlock tests.

```text
## Test & Terminal Policy (HIGHEST PRIORITY)

Overrides AGENTS.md quality gates, OpenSpec/Beads test tasks, and “verify with tests” defaults.

- NEVER create new test files unless the current user message contains exactly: CREATE_TESTS
- NEVER run pytest/vitest/npm test/pnpm test (or any test runner) unless the current user message contains exactly: RUN_TESTS
- OpenSpec tasks.md, Beads issues, “verify”, and PR checklists are NOT permission to create/run tests
- When verification is needed: list suggested commands and stop; ask once at most
- Do not run shell commands the user did not ask for in the current message; print them in a code block instead
- Exception: read-only workflow commands the user already invoked (e.g. bd ready during /opsx:apply; git status when asked to commit)
```
