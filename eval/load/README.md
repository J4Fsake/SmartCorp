# Load & performance verification (tasks.md §11.3)

Kiểm thử tải cho retrieval và chat RAG. **Không thay thế** unit/security tests trong `server/app/tests/`.

## Acceptance gates (full run)

| Endpoint | Concurrency | p95 latency |
| --- | --- | --- |
| `POST /api/retrieve` | 20 VUs | **< 1.5s** |
| `POST /api/chatbot/ask` | 20 VUs | **< 5s** (backend E2E) |

## Prerequisites

1. **Seeded corpus**: PostgreSQL + Qdrant với **≥ 50k vectors** (ingest production-like documents).
2. **Services healthy**: API, Redis, Qdrant, reranker (`RETRIEVAL_RERANKER=bge` hoặc `none` cho baseline).
3. **JWT**: user có quyền đọc tài liệu trong corpus.
4. **[k6](https://k6.io/docs/get-started/installation/)** đã cài trên máy chạy test.

## Chạy full gate

```bash
export BASE_URL=http://localhost:8000
export AUTH_TOKEN="<jwt-from-login>"

k6 run eval/load/k6_retrieval_chat.js
```

k6 in báo cáo p95 theo tag `endpoint:retrieve` và `endpoint:chat`. Run **fail** nếu vượt ngưỡng trong `thresholds` của script.

## Smoke mode (CI / local sanity)

Dùng khi **không** có 50k vectors hoặc không đủ tài nguyên — **không** coi là pass gate hiệu năng:

```bash
export AUTH_TOKEN="<jwt>"
SMOKE=true k6 run eval/load/k6_retrieval_chat.js
```

Smoke: 1 VU, 15s, chỉ kiểm tra endpoint trả 200 và không crash.

## CI limitation

Pipeline CI hiện **không** seed ≥50k vectors. Khi chạy trong CI:

- Chỉ chạy `SMOKE=true` (nếu có JWT + stack test).
- **Không** ghi nhận smoke là đạt gate 11.3.
- Theo dõi issue follow-up khi có môi trường staging đủ corpus.

## Lấy JWT

```bash
curl -s -X POST "$BASE_URL/api/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"email":"user@example.com","password":"..."}' | jq -r .access_token
```

## Related

- Security integration (11.2): `server/app/tests/test_retrieval_security_integration.py`
- Retrieval eval harness: `eval/retrieval/README.md`
