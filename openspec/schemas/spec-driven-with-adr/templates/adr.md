# NNNN. <Tên quyết định ngắn gọn>

- Status: proposed | accepted | accepted, supersedes ADR-XXXX
- Date: YYYY-MM-DD
- Capability: <kebab-case, ví dụ: document-retrieval>
<!-- Supersedes: ADR-XXXX  (chỉ khi thay thế ADR cũ; bỏ dòng này nếu không) -->

## Interview soundbite

<!-- 1–2 câu trả lời phỏng vấn: vấn đề gì, chọn gì, vì sao. -->

## 1. Ngữ cảnh (Context)

- Vấn đề kỹ thuật / business cốt lõi là gì?
- Ràng buộc hiện có (security, latency, stack, ADR đang in-force)?
- Nếu supersede ADR cũ: giải thích tại sao quyết định trước không còn phù hợp.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | ... | ... | ... | Chọn / Loại |
| 2 | ... | ... | ... | Chọn / Loại |

<!-- Ít nhất 2 phương án thực sự được cân nhắc. -->

## 3. Quyết định (Decision)

<!-- Một đoạn rõ ràng + bullet nếu cần. Dùng SHALL/MUST cho ràng buộc bền vững. -->

## 4. Hệ quả (Consequences)

### Lợi ích

- ...

### Trade-offs / điểm yếu

- ...

### Rủi ro và giảm thiểu

- [Rủi ro] → [Cách giảm thiểu]

## 5. Implementation pointers (không bền — chỉ định vị code)

<!-- Phần này CÓ THỂ lỗi thời khi refactor; không phải hợp đồng kiến trúc. -->

| Mục | Vị trí |
|-----|--------|
| Module / service | `server/app/...` |
| API | `POST /api/...` |
| Config | `ENV_VAR`, `settings.*` |
| OpenSpec spec | `openspec/specs/<capability>/spec.md` |
| Change nguồn | `openspec/changes/<change-id>/` |

## Related

- ADR liên quan: ADR-0001
- Spec: `<capability-name>`
