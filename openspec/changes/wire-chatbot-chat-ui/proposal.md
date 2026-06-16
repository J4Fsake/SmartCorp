# Proposal: wire-chatbot-chat-ui

## Why

Toàn bộ pipeline RAG (ingestion → retrieval → orchestration) đã hoàn chỉnh, có test và đã archive (`2026-06-14-retrieval-pipeline`). Backend `POST /api/chatbot/ask` trả về câu trả lời grounded, citations, và SSE stream — nhưng **chưa frontend nào gọi nó**. Trang người dùng thấy (`client/app/chatbot/page.tsx`) vẫn là mock 100% (`MOCK_USER/MESSAGES/NODES/SOURCES`).

Đây là mắt xích duy nhất còn thiếu để cả pipeline chạy end-to-end và demo được. Mọi giá trị của các phase trước chỉ "hiện ra" khi feature này hoàn thành.

## What Changes

- Tạo `client/lib/chat-api.ts`: client gọi `POST /api/chatbot/ask` (cookie auth, tái dùng pattern `auth-api.ts`), xử lý cả response JSON lẫn SSE stream.
- Đọc SSE bằng `fetch` + `ReadableStream` reader (KHÔNG dùng `EventSource` — backend là POST + body + cookie). Parse 4 loại event: `metadata`, `token`, `error`, `done`. Rẽ nhánh theo `Content-Type` để xử lý cả khi backend trả JSON (clarify/abstain/error).
- Thay mock trong `page.tsx` bằng state thật: lấy user qua `getCurrentUser()`, quản lý messages, thread_id, trạng thái streaming.
- Map `citations[]` → mục "Sources Cited" trong `InsightsPanel`; **gỡ bỏ** section agent-flow nodes (backend không stream tiến trình node).
- Render đủ 5 status: `success` / `abstain` / `clarify` / `partial_success` / `error`.
- Thêm route guard cho `/chatbot` (mọi user đã đăng nhập; chưa login → redirect `/login`), theo pattern `AdminRouteGuard`.
- Các mock phụ chưa có backend (Quick Actions, selector Model/Length, ThumbsUp/Down) **giữ hiển thị nhưng non-functional**.

## Impact

- **Affected specs:** `chatbot-ui` (capability mới — frontend chat experience).
- **Affected code:**
  - `client/lib/chat-api.ts` (mới)
  - `client/lib/types.ts` (thêm type cho message thật, citation, chat status)
  - `client/app/chatbot/page.tsx` (chuyển sang client component có state thật)
  - `client/components/ChatArea.tsx`, `ChatMessage.tsx`, `ChatInput.tsx` (nhận props/handler thật, render streaming)
  - `client/components/InsightsPanel.tsx` (citations thật, bỏ nodes)
  - `client/components/SideBar.tsx` (user thật; danh sách query để Feature 2 nối)
  - `client/components/auth/` (route guard cho user thường, có thể tái dùng/tách từ `AdminRouteGuard`)
- **Backend:** không đổi.
- **Out of scope:** thread history listing (Feature 2), cleanup backend (Feature 3), agent-flow node visualization, các action Quick Actions/feedback.
