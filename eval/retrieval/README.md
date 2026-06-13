# Retrieval Evaluation Plan

Tài liệu này là **nguồn sự thật** cho đánh giá chất lượng lớp `document-retrieval`. OpenSpec spec giữ contract runtime và gate testable; file này định nghĩa methodology, dataset, metrics, và ngưỡng pass/fail.

## Mục tiêu

- Đo **ranking quality** trên tài liệu nội bộ thật (không dùng BEIR/MTEB làm gate).
- Đảm bảo **zero unauthorized leakage** (RBAC negative cases).
- So sánh pipeline variants: `RETRIEVAL_RERANKER=none|bge|cohere`.

## Phạm vi

| Trong phạm vi | Ngoài phạm vi (change khác) |
| --- | --- |
| Hybrid search + PG re-check + rerank | RAG answer quality (→ `eval/rag/` sau) |
| recall@k, MRR, nDCG@k | UI / streaming |
| Per-role eval cases | Semantic cache |

## Cấu trúc thư mục

```
eval/retrieval/
  README.md                   ← file này
  golden_retrieval.jsonl        ← labeled queries (30 cases: 20 positive + 10 negative)
  corpus_doc_slots.yaml         ← logical doc slots → template UUIDs
  export_corpus_manifest.py     ← export ready docs + chunk IDs từ PostgreSQL
  apply_corpus_manifest.py      ← sync golden set với corpus thật
  thresholds.yaml               ← pass/fail gates + confidence defaults
  run_eval.py                   ← harness chính
  run_baselines.py              ← chạy none|bge|cohere, ghi results/
  role_tokens.example.json      ← mẫu JWT map theo role
  test_run_eval.py              ← unit tests metric/golden validation
  results/                      ← baseline JSON reports
```

## Golden set format (`golden_retrieval.jsonl`)

Mỗi dòng là một JSON object:

```json
{
  "id": "ret-001",
  "query": "Chính sách nghỉ phép năm 2025 là gì?",
  "role": "analyst",
  "language": "vi",
  "expected_document_ids": ["<uuid>"],
  "expected_chunk_ids": ["<parent_id>:0"],
  "negative": false,
  "notes": "Optional context for reviewers"
}
```

**Negative case** (`negative: true`): user `role` không có quyền doc trong `expected_document_ids` → hệ thống **không được** trả chunk từ doc đó.

Khuyến nghị v1: tối thiểu **30 query** (20 positive + 10 negative), mix Việt/Anh.

## Metrics

| Metric | Ý nghĩa |
| --- | --- |
| `recall@k` | Tỷ lệ expected doc/chunk xuất hiện trong top-k |
| `MRR` | Mean Reciprocal Rank của hit đầu tiên |
| `nDCG@k` | Chất lượng ranking có trọng số vị trí |
| `unauthorized_leak_rate` | Tỷ lệ negative case trả về chunk bị cấm — **phải = 0** |

Tính bằng **ranx** hoặc **pytrec_eval** trên output của `RetrievalService` / retrieve API.

## Sync golden set với corpus thật (bắt buộc trước khi tune ranking gates)

Golden set hiện dùng **template document UUIDs** (`corpus_doc_slots.yaml`). Trước baseline có ý nghĩa:

```bash
# 1) Export IDs từ DB đã ingest (cần server/.env + PostgreSQL)
cd server && python ../eval/retrieval/export_corpus_manifest.py \
  --output ../eval/retrieval/corpus_manifest.json

# 2) Áp manifest vào golden set (in-place)
python ../eval/retrieval/apply_corpus_manifest.py \
  --golden ../eval/retrieval/golden_retrieval.jsonl \
  --manifest ../eval/retrieval/corpus_manifest.json

# 3) Validate format (không gọi API)
python ../eval/retrieval/run_eval.py \
  --golden ../eval/retrieval/golden_retrieval.jsonl \
  --thresholds ../eval/retrieval/thresholds.yaml \
  --validate-only
```

> **Đường dẫn:** `eval/retrieval/` nằm ở **repo root**, không phải trong `server/`. Từ `server/` dùng tiền tố `../eval/retrieval/`.

## Cách chạy eval

```bash
# Từ repo root (SmartCope/)
python eval/retrieval/run_eval.py \
  --golden eval/retrieval/golden_retrieval.jsonl \
  --thresholds eval/retrieval/thresholds.yaml \
  --endpoint http://localhost:8000/api/retrieve \
  --role-tokens eval/retrieval/role_tokens.json \
  --reranker bge \
  --output eval/retrieval/results/bge.json
```

Harness phải:

1. Load golden set.
2. Gọi retrieval với `role` tương ứng mỗi case.
3. Tính metrics + `unauthorized_leak_rate`.
4. So sánh với `thresholds.yaml` → exit code 0/1 cho CI.

### Role token mapping

Harness gọi API theo role nên cần map JWT cho từng role trong golden set:

```bash
export RETRIEVAL_EVAL_ROLE_TOKENS='{"analyst":"<jwt_analyst>","general":"<jwt_general>"}'
```

Copy `role_tokens.example.json` → `role_tokens.json` và điền JWT thật. Hoặc:

```bash
export RETRIEVAL_EVAL_ROLE_TOKENS="$(cat eval/retrieval/role_tokens.json)"
```

## So sánh reranker

Chạy cả 3 mode và ghi `results/baseline_summary.json`:

```bash
python eval/retrieval/run_baselines.py \
  --endpoint http://localhost:8000/api/retrieve \
  --role-tokens eval/retrieval/role_tokens.json
```

Hoặc từng mode:

```bash
RETRIEVAL_RERANKER=none python eval/retrieval/run_eval.py --golden eval/retrieval/golden_retrieval.jsonl --thresholds eval/retrieval/thresholds.yaml --reranker none --output eval/retrieval/results/none.json
RETRIEVAL_RERANKER=bge python eval/retrieval/run_eval.py --golden eval/retrieval/golden_retrieval.jsonl --thresholds eval/retrieval/thresholds.yaml --reranker bge --output eval/retrieval/results/bge.json
RETRIEVAL_RERANKER=cohere python eval/retrieval/run_eval.py --golden eval/retrieval/golden_retrieval.jsonl --thresholds eval/retrieval/thresholds.yaml --reranker cohere --output eval/retrieval/results/cohere.json
```

Ghi `is_fallback` rate khi reranker fail-open. Sau corpus sync, cập nhật `thresholds.yaml` theo metrics thực tế.

## Unit tests (offline)

```bash
# Từ server/ (pytest path tương đối)
cd server && python -m pytest ../eval/retrieval/test_run_eval.py -q

# Hoặc từ repo root
python -m pytest eval/retrieval/test_run_eval.py -q
```

## Validate-only (từ repo root)

```bash
python eval/retrieval/run_eval.py \
  --golden eval/retrieval/golden_retrieval.jsonl \
  --thresholds eval/retrieval/thresholds.yaml \
  --validate-only
```

## Liên kết OpenSpec

| Artifact | Vai trò |
| --- | --- |
| `specs/document-retrieval/spec.md` | Gate: zero leak, evaluable fields, tham chiếu plan này |
| `design.md` → Retrieval Evaluation | Tóm tắt approach |
| `tasks.md` | Task implement harness + populate golden set |
| `thresholds.yaml` | Ngưỡng số (draft) |

## Phase 2

`eval/rag/` — RAGAS hoặc custom metrics cho `rag-chat` (faithfulness, citation accuracy). Tách riêng, không gộp vào eval retrieval.
