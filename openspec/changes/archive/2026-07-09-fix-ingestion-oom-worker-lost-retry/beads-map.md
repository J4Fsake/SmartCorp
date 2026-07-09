# Beads map — fix-ingestion-oom-worker-lost-retry

Epic: `SmartCope-l8o` — Implement ingestion OOM worker-lost retry resilience

| Beads ID | Section | tasks.md |
|----------|---------|----------|
| SmartCope-z7c | §1 Dependencies | 1.1–1.2 |
| SmartCope-yfj | §2 Page batching — physical PDF slice (parse stage) | 2.1–2.6 |
| SmartCope-8y6 | §3 All-or-nothing persistence (parse + index) | 3.1–3.5 |
| SmartCope-7d4 | §4 Worker-lost delivery cap | 4.1–4.6 |
| SmartCope-k71 | §5 Stale processing watchdog | 5.1–5.4 |
| SmartCope-02x | §6 Tests (measurable AC) | 6.1–6.9 |
| SmartCope-jne | §7 Ops and documentation | 7.1–7.4 |

## Dependency order

```
§1 → §2 → §3, §4, §5 (parallel after §2) → §6 → §7
```

## Current status (as of §7 complete)

- §1–§7: closed in Beads
- Epic `SmartCope-l8o`: ready for `/opsx:verify fix-ingestion-oom-worker-lost-retry`
