## Why



SmartCope là hệ thống Q&A song ngữ (tiếng Việt + tiếng Anh): corpus và query có thể là VI, EN, hoặc mixed. Hiện tại **query tiếng Việt** cho chất lượng retrieval thấp hoặc abstain (`low_confidence`) dù corpus chứa nội dung liên quan — trong khi **đường EN phải không bị regression**. Phân tích code cho thấy nhiều lỗ hổng hợp đồng: hybrid search mất nhánh sparse lúc query, contextualize/rewrite không nhất quán ngôn ngữ (VI-biased prompt có thể đổi follow-up sang EN), grade-retry không đổi query search thực tế, và thiếu chuẩn hóa text tiếng Việt đồng bộ giữa ingest và retrieval. Change này sửa gap retrieval VI mà không làm hệ thống thành Vietnamese-only.



## What Changes



- Bật sparse embedding (`Qdrant/bm25`) lúc query qua factory dùng chung với ingestion — đối xứng dense+sparse theo ADR-0002 (áp dụng mọi ngôn ngữ).

- Chuẩn hóa text tiếng Việt (Unicode NFC, fold dấu cho sparse leg) ở **cả query và ingestion**; text EN chỉ qua NFC + whitespace collapse (không fold dấu); yêu cầu **re-ingest** corpus hiện có sau deploy.

- Contextualize MUST giữ ngôn ngữ user (`vi`/`en`/`mixed`); mở rộng heuristic typo/ambiguous cho tiếng Việt **bổ sung** heuristic EN hiện có.

- Grade-retry: retrieval pass sau rewrite MUST dùng `rewritten_query`, không lặp `contextualized_query`.

- Grade/confidence: ưu tiên raw rerank score khi reranker thành công; threshold theo `language` từ router (`vi` → `CONFIDENCE_THRESHOLD_VI`; `en`/`mixed`/khác → `CONFIDENCE_THRESHOLD`).

- Router `language` được truyền xuống grade, rewrite fallback, và answer prompt.

- Stream `partial_success`: phân loại `error.code` rõ hơn; UI hiển thị thông báo locale-aware (VI + EN) theo mã lỗi (không nhầm với lỗi retrieval).



## Capabilities



### New Capabilities



- `document-retrieval`: Hợp đồng retrieval đối xứng ingest/query (sparse BM25), chuẩn hóa text (VI-specific sparse fold + EN-safe path), và embedding factory dùng chung — capability mới sync vào `openspec/specs/` khi archive.



### Modified Capabilities



- `rag-chat`: Giữ ngôn ngữ khi contextualize/rewrite (VI, EN, mixed); grade-retry query resolution; heuristic đa ngôn ngữ; language-aware orchestration; regression guard cho đường EN.

- `chatbot-ui`: Thông báo `partial_success` / stream error theo `error.code`, locale-aware VI + EN.



## Impact



- Backend: `server/app/core/retrieval.py`, `server/app/routers/retrieval.py`, `server/app/routers/chatbot.py`, `server/app/core/chatbot_flow.py`, `server/app/core/langgraph_flow.py`, `server/app/services/embedding_service.py`, `server/app/services/ingestion_service.py`, `server/app/tasks/ingestion_tasks.py`, prompts (`chatbot_contextualize`, `chatbot_rewrite`).

- Frontend: `client/components/ChatMessage.tsx`, `client/lib/chat-api.ts`.

- ADR mới: 0010 (sparse symmetry), 0011 (VI text normalization), 0012 (multilingual grade contract).

- Ops: re-ingest toàn bộ document `ready` (VI + EN + mixed) sau deploy normalize; verify BGE reranker sidecar healthy.

- Không thay đổi database schema (`docs/database_overall_v2.md`).


