# 0007. Conversation history persistence and access lifecycle

- Status: accepted
- Date: 2026-06-16
- Capability: conversation-history

## Interview soundbite

Lịch sử hội thoại là immutable: citation snapshot vào bảng riêng `message_citations` (document_id không FK-cascade) nên xóa document không mất lịch sử — chỉ đánh dấu `is_orphaned`. Nhưng quyền được re-check mỗi lần mở thread bằng **full retrieval contract** (membership + role): mất quyền với document nguồn → che câu trả lời. Follow-up được contextualize bằng N lượt gần nhất ở MỘT bước **trước router** (gộp luôn làm sạch typo, thay nhánh router→REWRITE cũ); history không vào embed/BM25. Masking/redaction bảo vệ RBAC giữa user qua API, KHÔNG phải threat tầng DB.

## 1. Ngữ cảnh (Context)

`/chatbot/ask` (ADR-0006) đã persist message text vào `threads`/`messages`, nhưng citation chỉ sống ở `document_citations` với FK `ondelete="CASCADE"` tới `documents`. Hệ quả: xóa document → citation biến mất → mở lại thread cũ không tái hiện được nguồn đã trích dẫn. Đồng thời rewriter hiện tại chỉ sửa typo, không nhận history nên follow-up ("thế còn cái kia?") retrieve sai.

Hai vấn đề đan vào nhau là **vòng đời lịch sử khi tài liệu/quyền thay đổi**:
- Lịch sử là sự thật tại thời điểm tạo (không được viết lại quá khứ).
- Nhưng role-based access là ràng buộc cứng (CLAUDE.md: enforce 3 điểm) — lịch sử không được thành kênh rò rỉ tài liệu đã thu hồi quyền.

Ràng buộc in-force: ADR-0002→0006 (pipeline order, score contract, RAG orchestration) không đổi. Change này tiêu thụ retrieval contract sẵn có.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Citation chỉ ở `document_citations` (CASCADE) | Không thêm bảng | Xóa document mất lịch sử citation; không đánh dấu "đã gỡ" được | Loại |
| 2 | Nhồi JSON citation vào cột trên `messages` | Nhanh, snapshot cứng | Khó query/đánh dấu theo document; không join được | Loại |
| 3 | Bảng riêng `message_citations`, document_id giá trị thường + snapshot + `is_orphaned` | Immutable lịch sử; query/orphan-mark theo document dễ | Thêm migration + hook khi xóa document | **Chọn** |
| 4 | Lịch sử immutable, KHÔNG re-check quyền khi mở lại | Đơn giản | Rò rỉ tài liệu đã thu hồi quyền — vi phạm RBAC cứng | Loại |
| 5 | Re-check quyền khi mở thread, che câu trả lời mất quyền | Tôn trọng RBAC; lịch sử vẫn immutable về text | Thêm batch query mỗi lần mở thread | **Chọn** |
| 6 | History nhồi thẳng vào embed/BM25 retrieval | Không thêm LLM call | Loãng vector, match nhầm keyword lượt cũ → retrieval kém | Loại |
| 7 | Contextualize bằng N lượt history, gộp luôn typo-fix, đặt trước router | Retrieval sạch; kiểm soát context window; một nơi biến đổi query | Thêm 1 LLM call/query (rẻ) | **Chọn** |
| 8 | Giữ nhánh typo-fix `router→REWRITE` riêng, song song contextualize | Ít đụng graph cũ | Hai bước cùng ghi query → typo-rewrite có thể đè standalone query đã đúng (phá follow-up) | Loại |

## 3. Quyết định (Decision)

Conversation-history SHALL:

- Persist citation theo từng assistant message vào bảng **`message_citations`**. `document_id` lưu dạng **giá trị thường (không FK cascade tới `documents`)**; `source_title`/`snippet`/`document_version_id`/`block_id` là **snapshot** tại thời điểm trả lời; `is_orphaned` mặc định `false`. Citation rows ghi trong **cùng transaction** với assistant message, khóa theo `message_id`.
- Khi document bị xóa (soft delete — hard delete chưa tồn tại trong codebase), hook tại điểm hội tụ `_mark_document_deleted` set `message_citations.is_orphaned = true WHERE document_id = ?`. Text assistant message **MUST NOT** bị sửa hay xóa. Khi GET thread, một citation được coi orphaned nếu `is_orphaned = true` **HOẶC** document nguồn không còn active (`deleted_at`/`status != 'ready'`/không resolve) — trạng thái document hiện tại là nguồn sự thật cuối, hook miss vẫn an toàn.
- **Redact** citation orphaned khi trả về: giữ `citation_no`/`source_title`/`is_orphaned`, null hóa `snippet`/`page_number`/`chunk_id`/`document_version_id`/`block_id` — snippet là trích đoạn nguyên văn, không trả khi doc đã gỡ.
- Re-check quyền hiện tại của user khi mở 1 thread bằng **full contract** `resolve_retrieval_contract` + `assert_document_access` (gồm **cả** `DocumentMembership` user-level **và** `DocumentPermission` role-level + lifecycle gate) — **MUST NOT** reimplement check chỉ theo `DocumentPermission`. Contract resolve **một lần/thread**, dedupe `document_id`. Câu trả lời bị **che** (placeholder, `is_redacted: true`, ẩn citation) khi user mất quyền với **bất kỳ** document nguồn non-orphaned của câu đó. Câu chỉ dựa trên doc orphaned → KHÔNG mask (giữ text immutable).
- Contextualize follow-up bằng tối đa `CONVERSATION_HISTORY_TURNS` (default 5) lượt gần nhất → standalone query; bước contextualize đặt **TRƯỚC** intent router (router tiêu thụ `contextualized_query`, không phải raw follow-up). Bước này **gộp luôn việc làm sạch typo** trong cùng một lần gọi LLM, **thay thế** nhánh `router → REWRITE_QUERY` cũ — chỉ còn MỘT nơi biến đổi query đầu vào. Nhánh `GRADE → REWRITE_QUERY` (grade-retry) giữ nguyên, viết lại trên `contextualized_query`, ghi `rewritten_query`, không reset về `original_query`. History **MUST NOT** đi vào embedding/BM25. Skip khi history rỗng VÀ query không nhiễu (thread mới + query sạch). Loại user message của lượt hiện tại + các clarify turn khỏi history.
- Thread có `title` tự sinh từ câu hỏi đầu (cắt ~50 ký tự, không gọi LLM v1), nullable. `threads.updated_at` set explicit khi có message mới để sidebar sort đúng.
- Endpoint list/get thread enforce ownership (`Thread.user_id == current_user.id`), trả 404 nếu không phải chủ.

## 3b. Threat model của masking/redaction

Masking (re-check quyền) + redaction (orphaned snippet) bảo vệ chống **rò rỉ RBAC giữa user qua API** — user mất quyền không đọc lại được nội dung tài liệu đã thu hồi.

**KHÔNG nằm trong phạm vi**: `messages.content` và snapshot trong `message_citations` vẫn lưu **plaintext** trong DB — có chủ đích. `messages.content` là câu trả lời LLM sinh cho chính user đó khi họ còn quyền hợp pháp (lịch sử hội thoại, không phải bản sao tài liệu); redact tại nguồn = viết lại quá khứ, phá vỡ immutable. Threat tầng hạ tầng (admin đọc DB, backup leak, SQL injection) giải bằng encryption-at-rest + DB access control, KHÔNG bằng redact một cột (security theater). Compliance nặng (PCI/PHI) → change riêng cho DB encryption, ngoài scope v1.

## 4. Hệ quả (Consequences)

### Lợi ích

- Lịch sử immutable về text — không viết lại quá khứ.
- Citation tái hiện được kể cả khi document đã xóa (snapshot), với trạng thái "đã gỡ" rõ ràng.
- RBAC vẫn được tôn trọng ở lớp lịch sử — không rò rỉ tài liệu đã thu hồi quyền.
- Follow-up retrieve đúng nhờ standalone query; retrieval không bị loãng bởi history.

### Trade-offs / điểm yếu

- Snapshot citation có thể lệch với document hiện tại (cố ý — immutable lịch sử).
- Re-check quyền thêm batch query mỗi lần mở thread.
- Contextualizer thêm 1 LLM call mỗi query (input ngắn, rẻ).

### Rủi ro và giảm thiểu

- [Xóa document bỏ sót hook orphan-mark] → endpoint get thread coi citation không resolve được document là orphaned.
- [Re-check quyền tốn query] → batch `document_id IN (...)` như tầng PG retrieval; thread thường ngắn.
- [History làm loãng retrieval] → chỉ vào bước rewrite, không vào embed/BM25.

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Model | `server/app/model/thread.py` (cột `title`), `server/app/model/message_citation.py` (mới) |
| Contextualize | `server/app/core/langgraph_flow.py`, `server/app/core/chatbot_flow.py` |
| API | `GET /chatbot/threads`, `GET /chatbot/threads/{id}`, `POST /chatbot/ask` |
| Config | `CONVERSATION_HISTORY_TURNS` (default 5) |
| Orphan hook | nơi xóa document (service/listener) |
| OpenSpec spec | `openspec/specs/conversation-history/spec.md` |
| Change nguồn | `openspec/changes/add-conversation-history/` |

## Related

- ADR liên quan: ADR-0001, ADR-0006
- Spec: `conversation-history`, `rag-chat`
