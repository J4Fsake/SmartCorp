## Context

Threads/messages đã tồn tại ([thread.py](server/app/model/thread.py), [message.py](server/app/model/message.py)) và `/chatbot/ask` đã persist cả user/assistant message với ownership check ([chatbot.py:57-103](server/app/routers/chatbot.py#L57-L103)). Nhưng:

- Rewriter hiện tại ([langgraph_flow.py:464](server/app/core/langgraph_flow.py#L464)) chỉ sửa typo (`rewrite_markers`), **không nhận conversation history**.
- `Message` chỉ lưu `content` text — **citation không được persist theo message**. Citation runtime sống trong `document_citations` với FK `ondelete="CASCADE"` ([document_citation.py:17](server/app/model/document_citation.py#L17)) → khi xóa document, citation biến mất, mở lại thread cũ không hiển thị lại được citation.
- `threads` chưa có `title`.

Ràng buộc cứng (CLAUDE.md): role-based access enforce ở 3 điểm; embedding 768d cố định; in-force ADR-0002→0006. Change này tiêu thụ retrieval contract sẵn có, không đổi pipeline order.

## Goals / Non-Goals

**Goals:**
- Contextualize follow-up bằng N lượt history → standalone query, history chỉ vào bước rewrite (không vào embed/BM25).
- Persist citation theo từng assistant message qua bảng mới `message_citations` (không cascade-xóa theo document).
- Thread có `title` tự sinh từ câu hỏi đầu.
- Endpoint list/get thread cho sidebar; re-check quyền khi mở lại thread.
- Đánh dấu citation orphaned khi document bị xóa; che câu trả lời khi mất quyền.

**Non-Goals:**
- Summarization các lượt cũ (chỉ cắt N lượt gần nhất).
- Xóa thread, đổi title nâng cao (chỉ cho phép cắt câu đầu làm title v1).
- Đổi pipeline retrieval, score contract, streaming mechanism (giữ nguyên ADR-0006).
- Per-user ACL.

## Decisions

### D1 — Contextualize step đặt TRƯỚC router; GỘP luôn việc làm sạch typo (bỏ nhánh router→REWRITE)

Thêm bước **contextualize-query** nhận `history` (N lượt gần nhất) + `current_query`, gọi LLM sinh standalone query **đồng thời làm sạch typo/nhiễu** trong cùng một lần gọi. Bước này thay thế hoàn toàn nhánh `router → REWRITE_QUERY` (typo-fix) hiện có — xem D1b.

**Vị trí trong graph (bắt buộc):**

```
START → AUTH_CONTEXT_LOADER → CONTEXTUALIZE_QUERY → INTENT_ROUTER → {CLARIFY | RETRIEVAL | FALLBACK} → …
```

So với graph cũ, nhánh `INTENT_ROUTER → REWRITE_QUERY` (đường typo-fix trước retrieval) bị **gỡ bỏ**. Router chỉ còn route sang CLARIFY / RETRIEVAL / FALLBACK. Nhánh `GRADE → REWRITE_QUERY` (grade-retry) **giữ nguyên**.

**Router REWRITE deprecation — phải sửa code, không chỉ gỡ edge (review 1.3 — P0):** hiện `router_node` vẫn emit `QueryAction.REWRITE` → set `node_state = REWRITE_QUERY` ([langgraph_flow.py:343-349](server/app/core/langgraph_flow.py#L343-L349)), và graph vẫn wire edge `INTENT_ROUTER → REWRITE_QUERY` ([chatbot_flow.py:49-58](server/app/core/chatbot_flow.py#L49-L58)). Nếu chỉ "gỡ trên giấy" mà LLM router vẫn trả `REWRITE`, `_rewrite` sẽ ghi đè `current_query`/`active_query` ([chatbot_flow.py:205-207](server/app/core/chatbot_flow.py#L205-L207)) → tái hiện đúng bug D1b muốn diệt. Bắt buộc: (1) `router_node` ngừng phát `QueryAction.REWRITE` (map case noisy → RETRIEVAL vì contextualize đã làm sạch typo, hoặc bỏ action khỏi router decision); (2) xóa edge `INTENT_ROUTER → REWRITE_QUERY` khỏi `_build`; (3) chỉ `_route_after_grade` còn dẫn tới `REWRITE_QUERY`.

Contextualize **phải chạy trước router**. Lý do (P0 từ review 1.1): router fallback hiện classify `it`/`this`/`that` và marker mơ hồ → `CLARIFY` ([langgraph_flow.py:430](server/app/core/langgraph_flow.py#L430)). Nếu contextualize chạy sau router, follow-up "thế còn cái kia?" bị chặn ở CLARIFY trước khi kịp giải nghĩa → Success Criteria #1 không đạt. Router **MUST** nhận `contextualized_query` (output của contextualize), không phải raw message.

**Định nghĩa "turn" (review 1.2):** 1 turn = 1 user message + tối đa 1 assistant message liền kề. Load history theo `created_at DESC`, cap `CONVERSATION_HISTORY_TURNS` turns, **loại trừ user message của lượt hiện tại** (xem D7).

**Vì sao gộp typo vào contextualize (review P1-3)**: graph cũ dùng chung node `_rewrite` cho cả typo-fix (trước retrieval) lẫn grade-retry, node này ghi đè `current_query`. Nếu giữ nhánh typo-fix *sau* contextualize, nó có thể đè lên standalone query đã đúng → phá retrieval của follow-up sạch (TH1). Gộp lại: **một nơi duy nhất biến đổi query đầu vào**, không còn hai bước giành nhau ghi. Contextualize đằng nào cũng gọi LLM nên thêm "sửa typo" vào prompt gần như miễn phí. Trường hợp query mới có typo nhưng không có history (TH3) vẫn được làm sạch vì contextualize vẫn chạy (chỉ skip khi muốn tiết kiệm — xem dưới).

**Vì sao history chỉ vào contextualize**: history nhồi vào embed/BM25 làm loãng vector và match nhầm keyword lượt cũ. Chỉ nhồi vào bước contextualize giữ retrieval sạch và là cơ chế kiểm soát context window (chỉ N lượt vào, không phải toàn thread). Khi không phải follow-up và không có typo, contextualizer trả gần nguyên văn → vô hại.

**Skip điều kiện**: chỉ skip contextualize khi history rỗng **VÀ** query không match noise heuristic — để vẫn làm sạch typo cho query mới (TH3). Thực tế: thread mới + query sạch → skip; còn lại → chạy.

"Không nhiễu" được xác định bằng cách kiểm tra trực tiếp danh sách `rewrite_markers` (tại `_classify_query_fallback`, [langgraph_flow.py:424](server/app/core/langgraph_flow.py#L424)) — **KHÔNG** phụ thuộc vào output của router (router chưa chạy tại điểm này). Danh sách `rewrite_markers` phải được extract thành một constant dùng chung giữa skip-check và router fallback để tránh drift giữa hai nơi (rủi ro: một bên cập nhật marker, bên kia không).

`CONVERSATION_HISTORY_TURNS` (env, default 5) giới hạn số lượt.

**Degrade path khi contextualize LLM fail (review 1.7 — P1):** nếu LLM timeout (`CONTEXTUALIZE_TIMEOUT_MS`) hoặc trả lỗi, hệ thống **MUST** fallback: set `contextualized_query = original_query` (coi như query đã standalone), ghi `answer_metadata["contextualize_degraded"] = true` vào audit log, và tiếp tục flow bình thường (router + retrieval dùng `original_query`). Không fail request (503) — UX ưu tiên hơn chất lượng 1 lượt cá biệt. Hallucination guard (output divergent khỏi intent) là Open Question cho phase sau; v1 chỉ guard timeout/error.

**History state contract (review 1.11 — P1):** history cho contextualize được truyền vào graph qua field `state["history_turns"]` — một list các dict `{"role": str, "content": str}` đã truncate (max ~500 char user / ~800 char assistant, không full citation blob). Load **một lần** trong `/chatbot/ask` (trước khi persist user message — xem D7) và truyền vào `init_chat_state`. Contextualize node đọc field này, **KHÔNG** tự gọi DB lần 2. Nếu thread mới (history rỗng) → `history_turns = []`.

### D1b — State contract cho query; chỉ MỘT bước biến đổi đầu vào (review 1.5, P1-3)

Sau khi gộp typo vào contextualize, chỉ còn hai lớp biến đổi query, tách field riêng trong `ChatState`:

| Field | Sinh bởi | Ý nghĩa |
|---|---|---|
| `original_query` | client | raw message người dùng gõ (giữ nguyên, chỉ để audit) |
| `contextualized_query` | contextualize node (D1) | standalone query đã giải nghĩa follow-up + làm sạch typo — **đầu vào chuẩn** cho router và retrieval |
| `rewritten_query` | grade-retry rewrite ([chatbot_flow.py:183](server/app/core/chatbot_flow.py#L183)) | chỉ sinh khi retrieval quality thấp, viết lại từ `contextualized_query` |

Ràng buộc (P1-3):
- Router và retrieval **MUST** tiêu thụ `contextualized_query`.
- **Clarify node MUST** đọc `contextualized_query` — hiện tại `clarify_query_node` đọc `active_query || current_query` ([langgraph_flow.py:372](server/app/core/langgraph_flow.py#L372)); phải sửa để đọc `contextualized_query` (review 2.8).
- Grade-retry rewrite **MUST** đọc & viết lại trên `contextualized_query`, ghi kết quả vào `rewritten_query`; **MUST NOT** reset về `original_query`.
- `original_query` **immutable** sau khi client gửi — không bước nào được ghi đè.
- Audit log ghi cả 3 field để debug lớp nào gây retrieval sai.

### D2 — `message_citations` bảng riêng, document_id không cascade

Bảng mới:

```
message_citations
  id                   UUID PK
  message_id           UUID FK -> messages.id ON DELETE CASCADE
  document_id          UUID  (giá trị thường, KHÔNG FK cascade tới documents)
  document_version_id  String nullable   (snapshot — version trả lời dựa trên)
  chunk_id             String
  block_id             String nullable   (snapshot)
  citation_no          Integer
  page_number          Integer nullable
  source_title         String nullable   (snapshot tại thời điểm trả lời)
  snippet              Text nullable      (snapshot)
  is_orphaned          Boolean default false
  created_at           timestamptz
```

`document_id` lưu dạng giá trị + snapshot `source_title`/`snippet`/`document_version_id`/`block_id` để câu trả lời cũ vẫn hiển thị được ngay cả khi document bị xóa hoặc lên version mới. `is_orphaned` đánh dấu document nguồn đã bị gỡ.

**Vì sao**: nếu FK cascade theo `documents` thì xóa document sẽ mất citation lịch sử → không đánh dấu "đã gỡ" được (yêu cầu 3a). Snapshot cho phép immutable lịch sử. `document_version_id`/`block_id` snapshot (review 2.3): khi document lên version mới, citation lịch sử vẫn trỏ đúng version đã trả lời thay vì deep-link mơ hồ vào version hiện tại. Đây là **historical citation** — không guarantee deep-link còn resolve được ở version mới.

**Propagation (review 2.1):** `document_version_id` và `block_id` phải được propagate từ retrieval lên citation dict trong `_answer` ([chatbot_flow.py:232-240](server/app/core/chatbot_flow.py#L232-L240)). Hiện tại `document_version_id` vắng mặt; `block_id` chỉ tồn tại nested trong [retrieval.py:526](server/app/core/retrieval.py#L526) và chưa được copy lên. Nếu ingestion pipeline chưa sản xuất `document_version_id`, field để `null` — citation persist không bị block, nhưng deep-link lịch sử sẽ không hoạt động cho đến khi pipeline hỗ trợ. Documenting limitation này là bắt buộc khi implement.

### D3 — Đánh dấu orphaned khi xóa document (không xóa citation)

Khi document bị xóa (soft `deleted_at`; hard delete hiện **chưa tồn tại** trong codebase — chỉ soft-delete qua `_mark_document_deleted` tại [items.py:227](server/app/routers/items.py#L227)), set `message_citations.is_orphaned = true WHERE document_id = ?`. Text assistant message giữ nguyên; UI render citation orphaned ở trạng thái vô hiệu, không click được.

**Mọi đường set `deleted_at` phải gọi hook orphan** (review 2.4) — không chỉ `DELETE /documents/{id}` ([items.py:420](server/app/routers/items.py#L420)) mà cả reupload supersede ([items.py:168-172](server/app/routers/items.py#L168-L172)). Đặt hook trong `_mark_document_deleted` (điểm hội tụ của mọi soft-delete) là an toàn nhất.

**Định nghĩa orphaned theo trạng thái document, KHÔNG chỉ theo cờ (review 1.4 — P0):** Khi GET thread, một citation được coi là orphaned nếu `message_citations.is_orphaned = true` **HOẶC** document nguồn không còn active (`deleted_at IS NOT NULL`, `status != 'ready'`, hoặc `document_id` không resolve được). Tức là trạng thái document hiện tại là nguồn sự thật cuối — nếu hook orphan-mark bị bỏ sót, get-thread vẫn nhận diện đúng nhờ kiểm tra trực tiếp `documents`. Cờ `is_orphaned` chỉ là cache để query nhanh.

**Vì sao**: lịch sử là sự thật tại thời điểm đó (immutable); nhưng không cho click tới doc đã thu hồi (bảo mật/đúng đắn). Dung hòa: giữ text, vô hiệu link. Kiểm tra theo trạng thái document tránh được lỗ hổng khi hook orphan miss (review 1.4).

### D3b — Redact snippet của citation orphaned (review 1.7)

Khi một citation là orphaned (theo định nghĩa D3), GET thread trả **metadata tối thiểu**:

- Giữ: `citation_no` (để khớp marker `[n]` inline trong answer text), `is_orphaned = true`, `source_title` (tên tài liệu — metadata phân loại, không phải nội dung).
- **Bỏ** (`null`): `snippet`, `page_number`, `chunk_id`, `document_version_id`, `block_id`.

**Vì sao**: `snippet` là **trích đoạn nguyên văn** từ tài liệu. Document bị gỡ có thể vì lý do thu hồi/bảo mật → trả lại snippet là leak chính nội dung tài liệu đã gỡ, qua kênh khác với masking D4. `source_title` (tên tài liệu) thường chỉ là nhãn phân loại, giữ lại để user hiểu câu trả lời cũ dựa trên nguồn nào. Đây là trade-off cân bằng bảo mật/khả dụng cho v1; nếu sau này cần chặt hơn có thể phân loại lý do xóa (revoked vs superseded) — ngoài scope v1.

### D4 — Re-check quyền khi mở lại thread (dùng FULL contract)

Endpoint GET 1 thread re-check quyền hiện tại của user với `document_id` của mỗi assistant message. **Phải dùng `ChatbotContractService.resolve_retrieval_contract(db, user)` + `assert_document_access(contract, doc_id)`** ([chatbot_contract.py:80,128](server/app/core/chatbot_contract.py#L80)) — **KHÔNG** reimplement SQL chỉ theo `DocumentPermission` (review 2.1 — P0). Contract đã gồm **cả** `DocumentMembership` (quyền user-level) **và** `DocumentPermission` (quyền role-level) cộng lifecycle gate (`status=ready`, `deleted_at IS NULL`, `effective_date`). Nếu chỉ check `DocumentPermission` sẽ mask oan câu trả lời mà user vẫn có quyền qua membership (false positive).

Nếu user mất quyền với (các) document nguồn của một câu trả lời → **che nội dung câu trả lời đó** (thay bằng placeholder), citation cũng ẩn.

**Vì sao**: role-based access là ràng buộc cứng (CLAUDE.md, 3 điểm enforce). Lịch sử không được trở thành kênh rò rỉ tài liệu đã thu hồi quyền. Tái dùng contract đảm bảo re-check **mirror đúng** logic phân quyền của retrieval, không phân kỳ.

**Quy tắc che**: câu trả lời bị che khi user mất quyền với **bất kỳ** document nguồn non-orphaned của câu đó. Citation orphaned (doc đã xóa, theo D3) không tính vào quyết định che — đã xử lý bởi D3/D3b. Lưu ý: document đã `deleted_at` không nằm trong contract → câu trả lời chỉ dựa trên doc đã xóa sẽ có toàn bộ citation orphaned → KHÔNG bị mask (chỉ hiển thị citation "đã gỡ"), giữ đúng yêu cầu "text immutable" (review 1.4).

**Contract resolve một lần / thread, dedupe document_id (review 3.4):** thu thập tập `document_id` non-orphaned duy nhất của cả thread → gọi contract **một lần** → map quyết định mask cho từng message. Không query lặp theo từng message.

### D5 — Title tự sinh từ câu hỏi đầu

Khi tạo thread mới, `title` = câu hỏi đầu cắt ~50 ký tự (không gọi LLM v1). Nullable; có thể nâng cấp LLM-summary sau.

### D6 — Endpoint sidebar

- `GET /chatbot/threads` — list thread của user (id, title, updated_at), sắp xếp mới nhất trước.
- `GET /chatbot/threads/{id}` — 1 thread đầy đủ: messages theo thứ tự thời gian + citation đã persist, sau khi áp D4 (che câu mất quyền) và đánh dấu orphaned (D3/D3b).

Cả hai enforce ownership (`Thread.user_id == current_user.id`), trả 404 nếu không phải chủ.

**Shape response cố định (review 4.2 — để test tự động hóa được):**

- Masked message (D4): `content` = placeholder string `"[Nội dung không khả dụng — bạn không còn quyền xem tài liệu nguồn của câu trả lời này.]"`, kèm cờ `is_redacted: true`, `citations: []`.
- Orphaned citation (D3b): `{ citation_no, is_orphaned: true, source_title, snippet: null, page_number: null, chunk_id: null }`.
- Citation bình thường: đầy đủ field như snapshot.
- List threads rỗng: `200` với `[]` (không phải 404).
- `contextualized_query` chỉ expose trong audit log, **không** trả trong response API công khai.

Placeholder string và shape này là contract — pin trong Pydantic schema + fixture test.

### D7 — Loại current message khỏi history; persist trả về message_id

**Loại lượt hiện tại khỏi history (review 1.3 — P0):** `/chatbot/ask` persist user message **trước** khi invoke flow ([chatbot.py:209-215](server/app/routers/chatbot.py#L209-L215)). Nếu load N message gần nhất từ DB để contextualize sẽ dính cả message vừa insert → contextualizer nhận current query 2 lần → bias rewrite. **Giải pháp**: load history **trước** khi persist user message, hoặc exclude `message.id` vừa tạo. Khuyến nghị: load history trước, truyền vào state, rồi mới persist.

**`_persist_message` phải trả `message_id` (review 2.2 — P0 blocker):** hiện `_persist_message` ([chatbot.py:77-103](server/app/routers/chatbot.py#L77-L103)) không return id → không có khóa để gắn `message_citations`. Refactor trả `(thread_id, message_id)`. Citation insert trong **cùng transaction** với assistant message. Trên streaming path ([chatbot.py:161-172](server/app/routers/chatbot.py#L161-L172)), citation persist cùng block ghi assistant message sau khi stream xong.

**Persist khi `partial_success` / stream fail (review P1-4):** quy tắc dựa trên *retrieval đã thành công hay chưa*, không dựa trên answer text:

- **`success`**: persist assistant message (content đầy đủ) + citations. Bình thường.
- **`partial_success`** (retrieval OK, LLM sinh answer lỗi — [chatbot_flow.py:265-273](server/app/core/chatbot_flow.py#L265-L273)): vẫn persist assistant message với `content` rỗng/null + **persist citations** đã retrieve được. Lý do: citation là sản phẩm của retrieval (đã chạy xong), mở lại thread vẫn thấy "câu này đã tìm được nguồn X nhưng chưa sinh được trả lời". Tránh orphan message không citation.
- **`abstain` / `clarify`** (không retrieve hoặc không đủ context): persist assistant message (placeholder/clarify text), **KHÔNG** citations.
- **Stream fail giữa chừng** (client ngắt, LLM lỗi giữa stream): áp dụng như `partial_success` — persist phần content đã stream (nếu có) + citations đã chuẩn bị trước khi stream.

**Idempotency**: nếu một `(thread_id, message_id)` đã có citations, ghi lại phải replace, không nhân đôi — dùng delete-then-insert trong cùng transaction khi retry.

**Transaction boundary (review 1.8 — P0):** hiện `_persist_message` gọi `db.commit()` mỗi lần ([chatbot.py:102-103](server/app/routers/chatbot.py#L102-L103)) — user message commit riêng, assistant message commit riêng. D7 đòi assistant + citations cùng một transaction, nhưng nếu `_persist_message` commit sớm thì assistant message đã committed trước khi citations được insert → crash giữa chừng để lại message mồ côi không có citations. Giải pháp: refactor `_persist_message` thành flush-only (`db.flush()` thay `db.commit()`); caller (ask handler) giữ session mở, insert citations, rồi mới `db.commit()` một lần duy nhất bao cả assistant message + citations. Stream path dùng `SessionLocal` riêng sau stream vẫn giữ atomicity trong block đó (flush message → insert citations → commit).

### D8 — `threads.updated_at` phải đổi khi có message mới (review 2.5)

Sidebar sort theo `updated_at`, nhưng `_persist_message` chỉ `db.add(Message(...))` — SQLAlchemy `onupdate=func.now()` **không** fire khi insert child message, chỉ fire khi UPDATE row `threads`. Hệ quả: thread có message mới không nổi lên đầu sidebar. **Giải pháp**: set explicit `thread.updated_at = func.now()` trong persist path. Thêm index `threads(user_id, updated_at DESC)` cho query list.

### D9 — Threat model của masking/redaction (review 1.6, 1.7)

**Phạm vi bảo vệ**: masking D4 + redaction D3b bảo vệ chống **rò rỉ RBAC giữa user qua API** — user mất quyền không đọc được nội dung tài liệu đã thu hồi khi xem lại lịch sử.

**KHÔNG nằm trong phạm vi**: `messages.content` và snapshot trong `message_citations` vẫn lưu **plaintext** trong DB. Đây là quyết định có chủ đích:

- `messages.content` là **câu trả lời tổng hợp do LLM sinh cho chính user đó** tại thời điểm họ có quyền hợp pháp — là lịch sử hội thoại của user, không phải bản sao tài liệu. Redact/xóa nó tại nguồn = viết lại quá khứ, phá vỡ tính immutable (yêu cầu 3a) và mất lịch sử của các user-còn-quyền-khác trong cùng thread.
- Các mối đe dọa tầng hạ tầng (admin đọc DB, backup leak, SQL injection) phải giải bằng **encryption-at-rest toàn DB + DB access control + audit truy cập**, KHÔNG bằng redact một cột (redact một cột là security theater — actor đọc được `messages.content` cũng đọc được mọi bảng khác).

Nếu sau này có yêu cầu compliance (PCI/PHI) → mở change riêng cho DB encryption-at-rest, không nhồi vào v1.

**Redaction = API boundary only (review P2-5):** D3b null-hóa các field ở **response**, KHÔNG xóa `message_citations.snippet` trong DB. DB snapshot giữ nguyên cho audit nội bộ (trusted zone) — nhất quán với threat model trên. "Redact" trong toàn bộ tài liệu này luôn nghĩa là "không trả ra API", không phải "purge khỏi DB".

### D10 — Loại clarify turn khỏi history (review P1-6)

Khi load history cho contextualize, **loại các assistant message là clarify** (status `clarification_generated` / `needs_clarification`, citations rỗng — [langgraph_flow.py:368-391](server/app/core/langgraph_flow.py#L368-L391)). Lý do: clarify prompt ("Bạn muốn hỏi tài liệu nào?") không phải nội dung hội thoại thực, nhồi vào contextualize làm nhiễu standalone query. Chỉ giữ các cặp Q&A có answer thực (status `success` / `partial_success`).

## Risks / Trade-offs

- **[Snapshot citation lệch với document hiện tại]** → Chấp nhận: snapshot là cố ý (immutable lịch sử). Document hiện tại tra qua link khi chưa orphaned.
- **[Re-check quyền mỗi lần mở thread tốn query]** → Resolve contract **một lần/thread**, dedupe `document_id` (D4); thread thường ngắn.
- **[Contextualizer thêm 1 LLM call mỗi query]** → Skip khi history rỗng; input ngắn, rẻ. Thêm `CONTEXTUALIZE_TIMEOUT_MS` + metric `contextualize_latency_ms` trong audit (review 3.1).
- **[History token explosion]** → Cap per-message khi đưa vào history prompt (~500 char user / ~800 char assistant); không nhồi full citation blob của lượt cũ (review 3.2).
- **[Hook orphan bị bỏ sót ở một đường xóa]** → D3: get-thread kiểm tra trực tiếp trạng thái document (`deleted_at`/`status`), không chỉ tin cờ `is_orphaned` → miss hook vẫn an toàn.
- **[GET thread payload lớn với thread dài]** → Pagination cursor cho messages (`?before=&limit=50`); list threads `?limit=&offset=` (review 3.3).
- **[2 request đồng thời cùng thread_id / 2 tab cùng uuid]** → ordering theo `created_at`; chấp nhận không lock chặt ở v1, ghi vào Open Questions (review 1.8).

## Migration Plan

- Migration Alembic: thêm cột `threads.title` (nullable String); tạo bảng `message_citations`; index `threads(user_id, updated_at DESC)`, `message_citations(document_id)`, và `message_citations(message_id)`.
- Backfill: thread cũ `title = NULL` (UI fallback hiển thị câu đầu hoặc "Untitled"). Message cũ không có citation persisted → hiển thị không citation (chấp nhận, dữ liệu cũ).
- Config mới: `CONVERSATION_HISTORY_TURNS` (default 5), `CONTEXTUALIZE_TIMEOUT_MS`.
- Rollback: drop bảng + cột; contextualize step degrade về rewriter cũ.

## Open Questions

- Concurrency cùng `thread_id` (2 tab / 2 request song song): v1 không lock chặt — cần policy nếu xảy ra ghi đè title hoặc lệch thứ tự message.
- Document re-ingest version mới: snapshot `document_version_id`/`block_id` giữ link lịch sử, nhưng deep-link tới chunk cũ có thể không resolve — chốt hành vi UI khi implement.
