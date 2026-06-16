# Tasks: wire-chatbot-chat-ui

> Mirror của Beads. Khi `bd close <id>`, đồng bộ checkbox tương ứng `[ ]` → `[x]`.

## 1. Chat API client (`client/lib/chat-api.ts`)

- [x] 1.1 Định nghĩa types khớp hợp đồng backend: `ChatRequest`, `ChatResponse`, `ChatCitationResponse`, `ChatError`, `ChatStatus`, `AbstainReason` (đặt trong `chat-api.ts` hoặc `types.ts`).
- [x] 1.2 Viết SSE parser tối giản: đọc `response.body.getReader()` + `TextDecoder`, tách event theo `\n\n`, parse `event:`/`data:`.
- [x] 1.3 Hàm `askChatbot(message, opts, handlers)`: POST `/api/chatbot/ask` với `credentials:'include'`; rẽ nhánh theo `Content-Type` (JSON vs `text/event-stream`).
- [x] 1.4 Tái dùng pattern retry-on-401 + refresh từ `auth-api.ts` (retry trước khi đọc body stream).
- [x] 1.5 Map lỗi mạng/HTTP về `ChatError` để page xử lý đồng nhất.

## 2. Route guard cho `/chatbot`

- [x] 2.1 Tạo `AuthRouteGuard` (chỉ kiểm "đã đăng nhập", 401 → `/login`), tách phần chung với `AdminRouteGuard` mà không sửa hành vi của `AdminRouteGuard`.
- [x] 2.2 Bọc nội dung `/chatbot` bằng guard mới.

## 3. Trang chatbot có state thật (`client/app/chatbot/page.tsx`)

- [x] 3.1 Chuyển sang `'use client'`; xóa `MOCK_USER/QUERIES/MESSAGES/NODES/SOURCES`.
- [x] 3.2 Load user thật qua `getCurrentUser()`; truyền vào `SideBar`.
- [x] 3.3 State: `messages`, `threadId`, `isSending`; thêm user message ngay khi submit.
- [x] 3.4 Gọi `askChatbot` với `stream:true`; append token vào message assistant đang stream.
- [x] 3.5 Lưu & gửi lại `thread_id` giữa các lượt; "New Chat" reset hội thoại + bỏ `thread_id`.

## 4. Render đủ trạng thái & streaming

- [x] 4.1 `ChatInput`: thành controlled input + onSubmit handler (Enter / nút gửi), disable khi `isSending`.
- [x] 4.2 `ChatMessage`/`ChatArea`: render `content: string`, hỗ trợ message đang stream (con trỏ/nhấp nháy tùy chọn).
- [x] 4.3 Render phân biệt `success` / `clarify` (hiện `clarification_prompt`) / `abstain` (theo `abstain_reason`) / `partial_success` (giữ partial + cảnh báo) / `error` (hiện message + cho retry).

## 5. InsightsPanel: citations thật, bỏ nodes

- [x] 5.1 Bỏ prop `nodes` + `MOCK_NODES`; bỏ luôn performance widget hardcode (`124.5 tps`/thanh 85%); cập nhật type.
- [x] 5.2 Map `citations[]` → Sources Cited (`source_title`, fallback `document_id`, `page_number`); non-navigable, không link `#`; empty state khi không có citation.
- [x] 5.3 Giữ Quick Actions / Model-Length / thumbs up-down hiển thị nhưng non-functional (no-op, không báo hiệu giả).

## 6. SideBar: user thật + empty state

- [x] 6.1 Hiển thị user từ `getCurrentUser()`: `name` + `role`; avatar fallback bằng initials (AuthUser không có `avatar`), không dùng `<Image>` mock.
- [x] 6.2 Recent Queries hiển thị empty state ("No conversations yet"); bỏ `MOCK_QUERIES`. Thread-list API thuộc Feature 2.

## 7. Dọn types & kiểm tra

- [x] 7.1 Cập nhật `client/lib/types.ts`: `Message.content` mock JSX → message thật (`content: string`); gỡ type không còn dùng (`FlowNode`, `Source` mock nếu thay bằng citation type).
- [x] 7.2 `pnpm lint` + `pnpm build` (hoặc `tsc`) sạch.
- [x] 7.3 Verify thủ công: login → `/chatbot` → câu có tài liệu (stream + citation), câu mơ hồ (clarify), câu không có tài liệu (abstain); chưa login → redirect `/login`; avatar initials hiển thị đúng.
