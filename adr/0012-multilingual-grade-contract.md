# 0012. Multilingual grade contract and grade-retry query resolution

- Status: accepted
- Date: 2026-07-09
- Capability: rag-chat

## Interview soundbite

Grade-retry viết `rewritten_query` nhưng retrieval vẫn search `contextualized_query` — ta sửa thứ tự ưu tiên query và cho grade dùng raw rerank score + ngưỡng riêng tiếng Việt, bổ sung ADR-0004 chứ không sửa file cũ.

## 1. Ngữ cảnh (Context)

ADR-0004 định nghĩa `normalized_score` + `is_fallback` cho confidence gating. ADR-0006 định nghĩa RAG orchestration với grade-retry loop. SmartCope là hệ thống song ngữ (VI + EN): corpus và query có thể là cả hai ngôn ngữ. Code `_rewrite` cập nhật `active_query`/`rewritten_query` nhưng `_retrieval` ưu tiên `contextualized_query`, khiến retry vô hiệu. Contextualize prompt VI-biased có thể đổi ngôn ngữ follow-up khác với user intent (VI→EN hoặc EN→VI), làm lệch retrieval dù corpus chứa nội dung liên quan. Router set `language` nhưng grade không dùng. Min-max `normalized_score` trên batch nhỏ có thể không phản ánh chất lượng reranker thực, đặc biệt với query tiếng Việt.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Ghi đè `contextualized_query` sau rewrite | Retrieval đơn giản | Phá audit trail; vi phạm rag-chat spec | Loại |
| 2 | `_retrieval` ưu tiên `rewritten_query` khi có; giữ `contextualized_query` immutable | Đúng spec audit; retry hiệu quả | Cần test regression | **Chọn** |
| 3 | Chỉ hạ threshold global | Ít code | False positive mọi ngôn ngữ | Loại |
| 4 | `CONFIDENCE_THRESHOLD_VI` + raw rerank score khi `is_fallback=false` | Tune riêng VI; tín hiệu reranker trực tiếp | Cần env mới | **Chọn** (kết hợp D2) |

## 3. Quyết định (Decision)

- Sau grade-retry, retrieval query resolution SHALL be: `rewritten_query` → `contextualized_query` → `active_query` → `current_query`.
- `original_query` và `contextualized_query` MUST NOT bị ghi đè bởi grade-retry rewrite (audit theo ADR-0006).
- Contextualize output MUST preserve user primary language (`vi`/`en`/`mixed`); MUST NOT translate to another language by default (VI↔EN).
- Grade node WHEN `is_fallback=false` and `rerank_score` is present SHALL compare **raw rerank score** against threshold, not min-max `normalized_score`.
- WHEN `language == "vi"`, grade SHALL use `CONFIDENCE_THRESHOLD_VI` (default `0.50`); other languages use `CONFIDENCE_THRESHOLD` / `CONFIDENCE_THRESHOLD_FALLBACK` per ADR-0004.
- `CONFIDENCE_THRESHOLD_FALLBACK` default SHALL be lowered to `0.60` (config).
- Grade-retry LLM fallback suffix MUST be language-aware (`vi` vs `en`).
- Answer prompt SHALL instruct response language matching router `language` when known.

## 4. Hệ quả (Consequences)

### Lợi ích

- Grade-retry loop thực sự thay đổi query search.
- Tiếng Việt ít abstain oan khi reranker cho score tuyệt đối đủ cao.
- Audit vẫn có đủ 3 lớp query (`original`, `contextualized`, `rewritten`).

### Trade-offs / điểm yếu

- `CONFIDENCE_THRESHOLD_VI` thấp hơn có thể tăng false positive answer.
- Raw rerank score khó so sánh cross-request (ADR-0004 vẫn trả `normalized_score` cho client).

### Rủi ro và giảm thiểu

- [False positive VI] → log `score_source` + `raw_top_score`; tune qua eval.
- [Mâu thuẫn ADR-0004] → ADR-0004 vẫn định nghĩa response contract; ADR-0012 bổ sung quy tắc grade nội bộ, không sửa file ADR-0004.

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Query resolution | `server/app/core/chatbot_flow.py` → `_retrieval` |
| Grade | `server/app/core/chatbot_flow.py` → `_grade` |
| Rewrite | `server/app/core/chatbot_flow.py` → `_rewrite` |
| Contextualize prompt | `server/app/prompts/chatbot_contextualize.py` |
| Heuristics | `server/app/core/langgraph_flow.py` |
| Config | `CONFIDENCE_THRESHOLD_VI`, `CONFIDENCE_THRESHOLD_FALLBACK` |
| OpenSpec spec | `openspec/specs/rag-chat/spec.md` |
| Change nguồn | `openspec/changes/fix-vietnamese-retrieval/` |

## Related

- ADR liên quan: ADR-0004, ADR-0006, ADR-0007
- Spec: `rag-chat`
