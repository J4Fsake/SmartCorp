# Database Overview v2

Tài liệu này mô tả database theo phạm vi v1 của SmartCorp Oracle, bám sát `project_description.md` và tránh các chi tiết over-engineering.

## 1. Mục tiêu

Database cần hỗ trợ 4 luồng chính:

1. lưu người dùng và quyền truy cập
2. lưu tài liệu đã upload cùng metadata cần thiết
3. theo dõi tiến trình ingestion
4. lưu hội thoại, câu trả lời và citation để truy vết nguồn

Nguyên tắc thiết kế:
- đơn giản
- rõ ràng
- đủ dùng cho v1
- chỉ thêm bảng/cột khi có nhu cầu thật

## 2. Các thực thể cốt lõi

### 2.1 `users`

Lưu thông tin người dùng của hệ thống.

Trường tối thiểu:
- `id`
- `email`
- `name`
- `role`
- `created_at`
- `updated_at`

Vai trò thường gặp:
- `admin`
- `manager`
- `viewer`

### 2.2 `roles`

Lưu các vai trò truy cập nếu hệ thống dùng bảng role riêng thay vì chỉ lưu trực tiếp trong `users.role`.

Mục đích:
- kiểm soát truy cập tài liệu theo nhóm quyền
- hỗ trợ lọc kết quả theo quyền tại thời điểm truy vấn

### 2.3 `documents`

Bảng trung tâm của hệ thống.

Trường tối thiểu:
- `id`
- `user_id`
- `filename`
- `file_url`
- `mime_type`
- `file_size_bytes`
- `effective_date`
- `status`
- `error_message`
- `created_at`
- `updated_at`
- `deleted_at` nếu dùng soft delete

`status` nên chỉ có các giá trị đơn giản như:
- `pending`
- `processing`
- `ready`
- `failed`

Ý nghĩa:
- đại diện cho một file đã upload
- là nguồn dữ liệu cho ingestion, search và citation
- `effective_date` là metadata do user chọn trên giao diện upload và được dùng khi lưu document cũng như truy hồi

Không nên thêm ở v1 nếu chưa cần:
- versioning phức tạp
- lineage nhiều lớp
- cơ chế chống trùng file quá chi tiết

### 2.4 `document_permissions`

Bảng nối giữa `documents` và `roles`.

Mục đích:
- xác định role nào được xem tài liệu nào
- phục vụ kiểm soát truy cập theo role tại thời điểm query và retrieval
- lưu danh sách `role_allowed` mà user chọn trên giao diện upload

Quan hệ:
- một document có thể gắn nhiều role
- một role có thể xem nhiều document

Ghi chú:
- khi upload, user sẽ chọn `role_allowed` trên UI
- backend sẽ tạo/cập nhật các bản ghi tương ứng trong `document_permissions`
- Qdrant payload có thể derive lại `allowed_roles` từ bảng này thay vì lưu riêng một nguồn khác

### 2.5 `document_memberships`

Không đưa vào v1.

Lý do:
- hệ thống hiện tại đã đủ với phân quyền theo role
- mỗi user chỉ cần gắn một `role` trong `users`
- tránh thêm bảng nối user-document khi chưa có nhu cầu cấp quyền đặc biệt theo từng cá nhân

Bảng này chỉ nên cân nhắc bổ sung sau nếu phát sinh use case user-specific access override.

### 2.6 `ingestion_jobs`

Bảng theo dõi quá trình xử lý tài liệu ở mức tối giản.

Trường tối thiểu:
- `id`
- `document_id`
- `status`
- `current_stage`
- `last_error`
- `started_at`
- `finished_at`
- `created_at`
- `updated_at`

Mục đích:
- biết document đang ở trạng thái nào trong pipeline
- debug lỗi ingestion cơ bản
- hỗ trợ retry đơn giản

Không nên lưu quá nhiều metadata chi tiết trong bảng này nếu chưa có nhu cầu vận hành sâu.

### 2.7 `ingestion_job_stages`

Không đưa vào v1.

Lý do:
- nếu chưa cần theo dõi chi tiết từng bước extract/chunk/embed/save thì bảng này tạo thêm độ phức tạp không cần thiết
- trạng thái hiện tại của job đã đủ để debug ở mức cơ bản

Nếu sau này cần quan sát pipeline sâu hơn, có thể bổ sung lại bảng này hoặc dùng log/metrics thay thế.

### 2.8 `document_citations`

Bảng lưu citation cho câu trả lời.

Trường tối thiểu:
- `id`
- `document_id`
- `page_number`
- `snippet`
- `block_id`
- `chunk_id` nếu cần map với retrieval chunk
- `created_at`

Mục đích:
- cho người dùng biết câu trả lời dựa trên nguồn nào
- hỗ trợ mở lại đúng đoạn trong tài liệu gốc

### 2.9 `document_evidence`

Bảng lưu provenance hoặc evidence chi tiết hơn nếu thật sự cần.

Mục đích:
- phục vụ trace nguồn sâu hơn citation
- hỗ trợ debug chất lượng retrieval hoặc extraction

Nếu v1 chưa có nhu cầu rõ ràng, có thể giữ tối thiểu hoặc gộp logic sử dụng với citation, nhưng không nên tạo thêm cấu trúc phức tạp ngoài phạm vi cần thiết.

### 2.10 `threads`

Bảng lưu một phiên hội thoại.

Trường tối thiểu:
- `id`
- `user_id`
- `created_at`
- `updated_at`

Mục đích:
- giữ conversation history theo `thread_id`
- hỗ trợ follow-up questions trong cùng ngữ cảnh

### 2.11 `messages`

Bảng lưu từng tin nhắn trong một thread.

Trường tối thiểu:
- `id`
- `thread_id`
- `role`
- `content`
- `created_at`

`role` thường là:
- `user`
- `assistant`

### 2.12 `message_citations` nếu cần

Bảng nối giữa `messages` và `document_citations` chỉ nên có nếu hệ thống cần map rõ từng câu trả lời với nhiều citation.

Nếu chưa có nhu cầu truy vết ở mức này, có thể không cần bảng riêng.

## 3. Qdrant / retrieval payload

Qdrant dùng để lưu vector và chunk phục vụ semantic/hybrid search.

Ở mức tối giản, mỗi point nên có các trường payload sau:
- `document_id`: để lọc theo tài liệu
- `chunk_id`: định danh chunk trong tài liệu
- `page_number`: hỗ trợ mở đúng vị trí nguồn
- `chunk_index` hoặc `chunk_order`: giữ thứ tự chunk trong tài liệu
- `filename` nếu cần hiển thị nhanh trong UI
- `allowed_roles`: phục vụ filter quyền truy cập theo role
- `effective_date`: dùng cho truy hồi và trace ngữ cảnh tài liệu
- `source_type` nếu muốn phân biệt nội dung từ text/table/image OCR
- `citation_text` hoặc snippet ngắn nếu cần preview nhanh trong kết quả tìm kiếm

Nguyên tắc cho payload:
- chỉ lưu metadata phục vụ trực tiếp cho retrieval, filter quyền và truy vết nguồn
- không nhồi dữ liệu dài hoặc lặp lại toàn bộ nội dung tài liệu vào payload nếu có thể lấy từ storage khác
- giữ payload đủ nhẹ để query nhanh và dễ maintain
- `allowed_roles` và `effective_date` nên được truyền từ dữ liệu upload/user selection hoặc derive từ bảng quan hệ, không để frontend tự quyết ở bước retrieval

Nếu sau này cần mở rộng, có thể thêm:
- `section_title`
- `page_range`
- `document_version`
- `language`

Nhưng những trường này không nên coi là bắt buộc cho v1.

## 4. Quan hệ chính giữa các bảng

Các quan hệ cốt lõi:

- `users` 1 - N `documents`
- `documents` N - N `roles` qua `document_permissions`
- `documents` N - N `users` qua `document_memberships` nếu cần
- `documents` 1 - N `ingestion_jobs`
- `ingestion_jobs` 1 - N `ingestion_job_stages`
- `documents` 1 - N `document_citations`
- `threads` 1 - N `messages`
- `messages` có thể liên kết với `document_citations` qua `message_citations` nếu sản phẩm cần

## 5. Những thứ không nên làm trong v1

- versioning tài liệu phức tạp
- lineage nhiều lớp cho một file
- audit trail chi tiết cho mọi hành động nhỏ
- metadata provenance quá sâu khi chưa có use case rõ ràng
- tối ưu hóa chống duplicate quá sớm
- schema quá nhiều bảng chỉ để dự phòng

## 6. Kết luận

Database v1 của SmartCorp Oracle nên tập trung vào 4 mục tiêu: tài liệu, ingestion, citation và conversation history.

Thiết kế tốt nhất là giữ schema gọn, rõ, và đúng nhu cầu hiện tại. Mọi phần mở rộng nên được thêm sau khi có use case cụ thể, thay vì dựng sẵn một kiến trúc quá nặng ngay từ đầu.