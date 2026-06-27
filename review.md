1. SIGKILL = bị OOM (hết RAM), không phải lỗi code
signal 9 (SIGKILL) không bắt được từ trong Python — đây là kernel/Docker giết tiến trình vì vượt giới hạn RAM. Nhìn log thấy rõ nguyên nhân:


HEAD .../yolo_x_layout/resolve/main/yolox_l0.05.onnx   ← model layout hi_res
Reading PDF for file: /tmp/.../document ...            ← rồi chết sau 2 phút
File chỉ 1.3 MB nhưng đang chạy strategy="hi_res" + OCR (chunking_service.py:74). Đường này nạp model YOLOX layout-detection rồi rasterize từng trang thành ảnh độ phân giải cao để dò bảng và OCR. Đỉnh RAM phụ thuộc số trang × độ phân giải, không phụ thuộc dung lượng file. Trên Docker giới hạn 4 GB của máy bạn, một PDF nhiều trang đủ làm tràn.

2. Tự chạy lại = vòng lặp retry vô hạn (đây mới là phần nguy hiểm)
Đây không phải "thử lại thông minh". Nhìn decorator task ingestion_tasks.py:130-135:


@shared_task(
    acks_late=True,
    reject_on_worker_lost=True,
)
Cơ chế: worker bị SIGKILL → Celery coi task là "worker lost" → vì reject_on_worker_lost=True nên task bị đẩy lại vào queue → worker khác nhận → lại OOM → lặp mãi mãi. Đúng như log: ForkPoolWorker-2 chết, rồi ForkPoolWorker-3 nhận lại đúng file đó.

Hậu quả nghiêm trọng hơn việc chỉ một file fail:

Lặp vô hạn vì OOM xảy ra y hệt mỗi lần — không bao giờ có tiến triển.
Khối except ở dòng 220 không bao giờ chạy khi bị SIGKILL (Python không bắt được signal 9). Nên document không bao giờ được đánh dấu FAILED, job kẹt ở trạng thái running mãi.
Mỗi vòng lặp lại nuốt RAM → làm cả máy bạn chậm/treo dần.
Tóm lại: không ổn, cả về tài nguyên lẫn logic retry.

Cách xử lý — hai lớp
Lớp A — chặn OOM (giải quyết triệu chứng ngay):

Tắt đường nặng trong server/.env: INGESTION_ENABLE_TABLE_EXTRACTION=false + INGESTION_ENABLE_OCR=false → chuyển sang strategy="fast", chỉ parse text, nhẹ hơn nhiều lần. File 1.3 MB này nhiều khả năng là PDF text (FastAPI docs) nên không cần OCR.
Hoặc/và tăng mem_limit cho Celery worker trong docker-compose.yml.
Lớp B — sửa vòng lặp vô hạn (đây là bug thật cần sửa):

reject_on_worker_lost=True cần có giới hạn số lần requeue, nếu không một file gây OOM sẽ kẹt hệ thống vĩnh viễn. Cần một cơ chế đếm số lần worker-lost và sau N lần thì đánh dấu document FAILED thay vì requeue tiếp. Hiện tại không có guard nào cho nhánh này.
Mình khuyên làm cả hai: Lớp A để bạn ingest được file ngay, Lớp B để hệ thống không bao giờ rơi vào loop nữa kể cả file lỗi khác.

Bạn muốn mình:

Chỉ chỉnh .env (Lớp A) để bạn thử lại ngay, hay
Sửa luôn cơ chế retry để chặn loop (Lớp B)?
Trước khi sửa, bạn xác nhận giúp: file PDF này là text-native hay là bản scan? Và docker-compose.yml hiện có đặt mem_limit cho worker không — mình cần đọc để đề xuất con số cụ thể.



Vấn đề cốt lõi cần nhìn thẳng
Bạn không thể biết một trang có bảng hay là scan mà không phân tích gì cả. Mẹo là làm bước phát hiện đó rẻ (dùng thư viện nhẹ, không nạp model deep learning). Và quan trọng hơn: hiện tại partition_pdf áp một strategy cho toàn bộ file trong một lần gọi (chunking_service.py:77) — nó rasterize toàn bộ trang vào RAM cùng lúc. Đó mới là thủ phạm OOM thật, không phải dung lượng file.

Hai đòn bẩy, nên kết hợp
Đòn bẩy 1 — Phân loại trang rẻ rồi route (cái bạn hỏi).
Dùng PyMuPDF (fitz) hoặc pdfplumber — chạy bằng CPU thuần, RAM thấp, không nạp YOLOX — để quét nhanh từng trang và gắn nhãn:

Trang không có text layer (page.get_text() rỗng) → là scan → cần OCR.
Trang có đường kẻ bảng / cột canh thẳng hàng → cần hi_res để dò bảng.
Còn lại → text thường → fast.
Sau đó gọi partition_pdf riêng cho từng nhóm trang, dùng starting_page_number để giữ đúng số trang. Phần lớn trang đi đường fast, chỉ số ít trang có bảng/scan mới chịu chi phí hi_res.

Đòn bẩy 2 — Xử lý theo batch trang để chặn trần RAM (bắt buộc).
Kể cả khi giữ hi_res, nếu bạn chia file thành lô 5 trang (config đã có sẵn INGESTION_MAX_PAGES_PER_BATCH=5) thì đỉnh RAM = rasterize 5 trang, không phải cả 200 trang. Đây là cái bảo đảm không bao giờ OOM nữa, bất kể file to đến đâu — trong khi Đòn bẩy 1 chỉ giảm chi phí trung bình.

Riêng Đòn bẩy 1 mà không có Đòn bẩy 2 thì một PDF mà mọi trang đều có bảng vẫn OOM.

Tradeoff cần biết
Lợi: giữ nguyên chất lượng trích xuất bảng/OCR ở những trang thực sự cần, RAM đỉnh giảm mạnh và có trần cố định.
Hại: thêm một bước quét sơ bộ (thêm vài giây/file), thêm phụ thuộc PyMuPDF, và heuristic dò bảng có thể sót/nhầm vài trang (sót bảng → trang đó mất bảng; nhầm → tốn hi_res thừa). Có thể nới heuristic để thà nhầm-thừa còn hơn sót.
Đề xuất
Mình nghiêng về làm cả hai, nhưng làm Đòn bẩy 2 trước vì nó đơn giản hơn và chặn OOM ngay lập tức kể cả file lỗi khác, rồi mới thêm routing thông minh ở Đòn bẩy 1 để tối ưu tốc độ.

Trước khi mình lên kế hoạch cụ thể, cho mình rõ vài điểm:

Bạn đã có PyMuPDF/pdfplumber trong requirements chưa, hay ngại thêm dependency? (mình cần đọc requirements.txt để biết)
Mình nên đọc ingestion_service.py để xem ingest_pdf gọi partition_document thế nào — vì sửa batching nằm ở tầng đó.
Bạn muốn mình khảo sát hai file đó rồi dựng kế hoạch chi tiết (plan mode) không?