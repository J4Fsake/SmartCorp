# Beads map — fix-vietnamese-retrieval

Epic: `SmartCope-804` — Implement fix-vietnamese-retrieval

| Beads ID | Section | tasks.md |
|----------|---------|----------|
| SmartCope-804.1 | §1 OpenSpec alignment | 1.1–1.3 |
| SmartCope-804.2 | §2 Embedding factory and sparse symmetry (ADR-0010) | 2.1–2.6 |
| SmartCope-804.3 | §3 Vietnamese text normalization (ADR-0011) | 3.1–3.6 |
| SmartCope-804.4 | §4 RAG orchestration fixes (ADR-0012) | 4.1–4.9 |
| SmartCope-804.5 | §5 Stream partial_success UX | 5.1–5.6 |
| SmartCope-804.6 | §6 Verification and close-out | 6.1–6.4 |

## Dependency order

```
§1 → §2 → §3 → §4 → §5 → §6
```

## Sync rule

On `bd close <id>`: tick matching checkboxes in `openspec/changes/fix-vietnamese-retrieval/tasks.md` per table above.
