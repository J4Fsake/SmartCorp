## Why

Hiện tại chatbot RAG đã persist message vào `threads`/`messages` ([chatbot.py](../../../server/app/routers/chatbot.py)), nhưng lịch sử hội thoại **không được khai thác**: mỗi câu hỏi được xử lý độc lập, không có ngữ cảnh từ lượt trước. Người dùng không hỏi follow-up được — câu như "thế còn cái kia?" không có từ khóa để retrieve, dẫn tới trả lời chung chung hoặc sai. Người dùng cũng không xem lại được hội thoại cũ vì không có endpoint list/get thread và sidebar.

Đồng thời tồn tại hai vấn đề vòng đời chưa xử lý:

1. **Citation không được lưu theo message.** `Message` chỉ có `content` text; citation chỉ sống trong response API lúc đó và trong `document_citations` (bị `ON DELETE CASCADE` khi xóa document). Mở lại thread cũ hiện **không hiển thị lại được citation nào**.
2. **Xóa document làm mất truy vết lịch sử.** Khi một document bị xóa, citation của nó biến mất khỏi câu trả lời cũ — lịch sử bị "viết lại" âm thầm.
3. **Quyền thay đổi giữa các lượt.** Câu trả lời cũ dựa trên document mà người dùng nay không còn quyền xem vẫn hiển thị — vi phạm role-based access (ràng buộc cứng, CLAUDE.md).

## What Changes

- Thêm **bước contextualize-query** đặt **TRƯỚC** intent router (graph order `AUTH → CONTEXTUALIZE_QUERY → INTENT_ROUTER → …`): dùng N lượt gần nhất của thread (env `CONVERSATION_HISTORY_TURNS`, mặc định 5) để viết lại follow-up thành **standalone query** đồng thời làm sạch typo, trong một lần gọi LLM. Bước này **thay thế** nhánh typo-fix `router → REWRITE_QUERY` cũ (gộp về một nơi biến đổi query). History đi vào bước contextualize, **KHÔNG** đi vào retrieve — tránh loãng embedding/BM25 và là cơ chế kiểm soát context window.
- Thêm cột **`threads.title`** — tự sinh từ câu hỏi đầu tiên (cắt ~50 ký tự). Chỉnh sửa title thủ công = out of scope v1.
- Thêm bảng mới **`message_citations`** — persist citation theo từng assistant message. `document_id` lưu dạng giá trị (KHÔNG FK cascade) + cờ `is_orphaned`, snapshot `source_title`/`snippet`/`page_number`/`document_version_id`/`block_id` tại thời điểm trả lời.
- **Xóa document → đánh dấu `is_orphaned=true`** cho mọi `message_citations` trỏ tới document đó, thay vì để mất citation. Text câu trả lời giữ nguyên (immutable); citation hiển thị "đã gỡ", vô hiệu click.
- **Re-check quyền khi mở lại thread**: khi GET một thread, dùng **full retrieval contract** (`DocumentMembership` + `DocumentPermission`, không chỉ một bảng) kiểm tra user hiện tại còn quyền với document nguồn non-orphaned không; nếu mất quyền → che câu trả lời đó. Citation của document đã gỡ bị **redact** (bỏ `snippet`/`page`/`chunk_id`, giữ `citation_no` + tên tài liệu).
- Thêm **endpoint list/get threads** cho sidebar: GET danh sách thread (id, title, updated_at) + GET một thread đầy đủ (messages + citations đã re-check).
- Sửa `/chatbot/ask`: persist citation vào `message_citations`, tự sinh title khi tạo thread mới.

## Scope

### In scope

- Contextualize-query bằng N lượt history trước retrieval, đặt trước router; gộp luôn việc làm sạch typo và thay thế nhánh `router → REWRITE_QUERY` cũ ([langgraph_flow.py:464](../../../server/app/core/langgraph_flow.py#L464)). Nhánh grade-retry rewrite (sau khi chấm điểm retrieval) giữ nguyên.
- Migration: `threads.title`; bảng `message_citations` (không cascade theo document, cờ `is_orphaned`).
- Persist citation theo message; tự sinh title.
- Xóa document → đánh dấu orphaned citation.
- Re-check quyền khi mở lại thread.
- Endpoint list threads + get thread đầy đủ.
- Test backend: contextualize follow-up, orphaned-citation marking, permission re-check.

### Out of scope

- Summarization các lượt cũ (chỉ lấy N lượt gần nhất ở bản đầu).
- Xóa thread, đổi title nâng cao.
- Token streaming (giữ nguyên cơ chế SSE hiện có).
- Frontend UI chi tiết (sidebar render component) — backend cung cấp contract; UI là phần tích hợp riêng.
- Per-user ACL (vẫn theo vai trò).

## Success Criteria

- **Follow-up hoạt động**: "thế còn cái kia?" được contextualize thành standalone query → retrieve đúng tài liệu.
- **Lịch sử immutable + truy vết**: mở lại thread cũ hiển thị lại Q&A + citation đã lưu.
- **Xóa document an toàn**: text câu trả lời giữ nguyên, citation trỏ doc đã xóa đánh dấu "đã gỡ", không click được.
- **An toàn quyền (trong phạm vi API; xem ADR-0007 §3b)**: role bị hạ quyền → câu trả lời dựa trên doc không còn quyền bị che khi mở lại thread. Masking/redaction bảo vệ rò rỉ RBAC giữa user qua API, KHÔNG phải threat tầng DB-at-rest.
- **Context window kiểm soát**: chỉ N lượt gần nhất vào contextualizer; thread dài không vỡ context.

## Capabilities

### New Capabilities

- `conversation-history`: quản lý vòng đời hội thoại — contextualize follow-up bằng N lượt gần nhất, persist citation theo message, đánh dấu orphaned khi xóa document, re-check quyền khi đọc lại, endpoint list/get thread.

### Modified Capabilities

- `rag-chat`: bổ sung bước contextualize-query bằng history trước retrieval; persist citation vào `message_citations`; tự sinh title.

## Impact

- **Backend (FastAPI/Python)**: bước contextualize mới trong langgraph flow; router thread list/get; sửa `/chatbot/ask`; hook xóa document.
- **Database**: migration thêm `threads.title`; bảng mới `message_citations`.
- **Phụ thuộc sẵn có**: `threads`, `messages`, `documents`, `document_permissions`, `RetrievalContract`/`ChatbotContractService`, langgraph flow.
- **Phụ thuộc MỚI**: không có dependency ngoài.
- **Config MỚI**: `CONVERSATION_HISTORY_TURNS` (mặc định 5), `CONTEXTUALIZE_TIMEOUT_MS`.
