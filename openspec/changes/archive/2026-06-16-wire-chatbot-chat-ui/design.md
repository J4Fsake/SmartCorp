# Design: wire-chatbot-chat-ui

## Bối cảnh

Backend `POST /api/chatbot/ask` đã ổn định (xem `adr/0006-rag-orchestration-backend.md`). Đây là change **frontend-only**: nối UI vào hợp đồng có sẵn. Không tạo ADR mới — không có quyết định kiến trúc durable nào phát sinh; mọi lựa chọn dưới đây là chi tiết triển khai client.

## Hợp đồng backend (đọc từ code, bất biến trong change này)

`POST /api/chatbot/ask` — auth bằng cookie (`credentials: 'include'`), body JSON:

```
ChatRequest { message: string (min 1), thread_id?: string, stream?: boolean }
```

Hai dạng phản hồi tùy nhánh:

1. **JSON** (`application/json`) — khi `clarify`, `abstain`, `error`, hoặc `success` không stream:
   ```
   ChatResponse {
     status: "success" | "abstain" | "clarify" | "partial_success" | "error"
     thread_id: string
     answer: string | null
     citations: ChatCitationResponse[]   // {citation_no, document_id, chunk_id, page_number, source_title?, snippet?}
     retrieved_chunks: RetrievalChunkResponse[]
     partial_success: boolean
     abstain: boolean
     clarify: boolean
     clarification_prompt: string | null
     abstain_reason: "no_context" | "low_confidence" | null
     error: { code, message, details } | null
   }
   ```

2. **SSE** (`text/event-stream`) — chỉ khi `stream:true` AND `status==success` AND `stream_ready`. Thứ tự event:
   - `metadata` → `{ thread_id, citations[], retrieved_chunks[] }`
   - `token` (lặp) → `{ delta: string }`
   - `error` (tùy chọn, nếu LLM lỗi giữa chừng) → `{ status: "partial_success", error: {...} }`
   - `done` → `{ status: "success"|"partial_success", answer, partial_success }`

**Hệ quả thiết kế:** client KHÔNG biết trước response là JSON hay SSE cho tới khi đọc `Content-Type`. Vì vậy `chat-api.ts` luôn rẽ nhánh theo header.

## Quyết định 1 — Đọc SSE bằng fetch + ReadableStream (không EventSource)

`EventSource` chỉ hỗ trợ GET, không gửi được JSON body và không tùy biến được việc gửi cookie cross-path. Backend là POST + body + cookie → bắt buộc dùng `fetch` rồi đọc `response.body.getReader()`, decode bằng `TextDecoder`, tách event theo ranh giới `\n\n`, parse dòng `event:` và `data:`.

Một parser SSE tối giản trong `chat-api.ts`:
- buffer chuỗi, split theo `\n\n`
- mỗi block: lấy `event:` (mặc định `message`) và gom các dòng `data:` → `JSON.parse`
- callback theo loại event: `onMetadata`, `onToken`, `onError`, `onDone`

Hàm public đề xuất:

```
askChatbot(message, { threadId, stream, signal }, handlers): Promise<ChatResult>
```
- `handlers = { onToken, onMetadata, onStatus }` (tùy chọn) cho luồng stream.
- Nếu `Content-Type` là JSON → resolve thẳng `ChatResponse`, bỏ qua handlers token.
- Trả về `ChatResult` hợp nhất để `page.tsx` xử lý đồng nhất bất kể nhánh nào.

Lỗi auth: tái dùng `fetchWithAuthRetry` pattern từ `auth-api.ts` (retry 1 lần sau refresh khi 401). Với stream, chỉ retry trước khi bắt đầu đọc body.

## Quyết định 2 — State ở page.tsx, không thêm thư viện state

`page.tsx` chuyển thành client component (`'use client'`). State cục bộ bằng `useState`:
- `messages: ChatUiMessage[]` — `{ id, role, content, status?, citations?, isStreaming? }`
- `threadId: string | null`
- `isSending: boolean`
- `user: AuthUser | null`

Token stream cập nhật message assistant cuối cùng bằng cách append `delta`. Không cần Redux/Zustand cho phạm vi này.

`Message.content` hiện là `React.ReactNode` (mock nhúng JSX). Đổi message thật sang `content: string` + render markdown/định dạng đơn giản. Giữ kiểu mock cũ tách biệt hoặc thay hẳn — sẽ thay hẳn vì mock bị loại bỏ.

## Quyết định 3 — Route guard cho user thường

Tách logic guard dùng chung: tạo `AuthRouteGuard` (hoặc tham số hóa) chỉ kiểm tra "đã đăng nhập" (gọi `getCurrentUser()`, 401 → `/login`), khác `AdminRouteGuard` ở chỗ không kiểm allowlist role. Bọc nội dung `/chatbot`. Tránh sửa `AdminRouteGuard` đang chạy ổn — ưu tiên thêm component mới hoặc trích xuất phần chung.

## Quyết định 4 — InsightsPanel & SideBar: dữ liệu thật, dọn mock

- **InsightsPanel:** Xóa prop `nodes` + `MOCK_NODES` (component vốn chưa từng render section này) và performance widget hardcode (`124.5 tps`). Map `citations[]` → Sources Cited: nhãn `source_title` (fallback `document_id`), kèm `page_number`. Citation **non-navigable** — backend không trả URL và không có document viewer cho end-user, nên tránh link `#` gây hiểu nhầm. Quick Actions, Model/Length, thumbs up/down: giữ markup, no-op handler.
- **SideBar:** User thật từ `getCurrentUser()` (`name` + `role`). `AuthUser` **không có `avatar`** → fallback bằng initials trên vòng tròn màu, bỏ `<Image>` mock. Recent Queries hiển thị empty state ("No conversations yet") cho tới khi có thread-list API (Feature 2); bỏ `MOCK_QUERIES`.

## Quyết định 5 — Answer render plain text (v1)

Answer hiển thị plain text, giữ xuống dòng (`whitespace-pre-wrap`). Citation `[n]` inline từ backend giữ nguyên dạng text. Markdown rendering (react-markdown) là enhancement sau, ngoài scope change này — tránh thêm dependency cho demo.

## Rủi ro & xử lý

| Rủi ro | Xử lý |
|---|---|
| CORS/cookie không gửi kèm khi khác origin | Dùng `credentials: 'include'` + `NEXT_PUBLIC_API_BASE_URL` đúng như `auth-api.ts` |
| Stream bị buffer bởi proxy | Backend đã set `X-Accel-Buffering: no`; client đọc incremental |
| 401 giữa lúc stream | Retry refresh chỉ trước khi đọc body; nếu đang đọc mà đứt → coi như partial |
| `Content-Type` thiếu charset | So khớp prefix `text/event-stream` thay vì so bằng tuyệt đối |

## Out of scope

Thread history listing (Feature 2), backend cleanup (Feature 3), agent-flow visualization, các action chưa có backend.
