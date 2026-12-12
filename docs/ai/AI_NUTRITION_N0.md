# AI Nutrition N0: nền móng, regression test và benchmark

- Ngày: 2026-12-12. Nhánh `feat/ai-nutrition-n0-foundation`, tạo từ AI `main` `9932854`.
- Phạm vi N0 do người dùng duyệt: regression test cho nghiệp vụ A; package `app/nutrition` độc lập; audit dữ liệu dinh dưỡng; benchmark YOLO; adapter RF-DETR. **Không** đổi `/predict-food`, `best.pt`, dataset; không deploy; không thêm dependency.

## 1. Hai nghiệp vụ AI

| | A. Gợi ý món/quán từ ảnh (đang chạy) | B. AI Nutrition (mới) |
| --- | --- | --- |
| Luồng | Ảnh → Core `POST /restaurants/search-by-image` → AI `POST /predict-food` → Core tìm quán theo `food_name` | Một hoặc nhiều ảnh → nhận diện từng món → người dùng chỉnh khẩu phần → tính dinh dưỡng từ dữ liệu có nguồn → tổng các món được chọn |
| Code AI | `app/api/v1/vision.py`, `app/core/vision_service.py`, `app/schemas/vision.py`, `app/core/nutrition_data.py`, `best.pt` | `app/nutrition/` (N0: chưa có route) |
| Trạng thái N0 | **Không đổi.** Được bảo vệ bởi `tests/contracts/test_predict_food_regression.py` | Nền móng và test |

Lưu ý: trang User FE `/ai-nutri` hiện vẫn gọi `search-by-image` (API của A) và hiển thị trường `nutrition` lấy từ dict viết tay. Theo Q142, trang này sẽ được tách khỏi luồng tìm quán ở milestone FE sau. N0 không đụng tới.

## 2. Regression test cho nghiệp vụ A

File `tests/contracts/test_predict_food_regression.py`:
- **Với model giả (14 test, không cần torch):**
  - cấu trúc response và OpenAPI;
  - tên tiếng Việt và dinh dưỡng của cả 5 lớp;
  - thứ tự sắp xếp, ngưỡng 0.45 (kể cả đúng bằng 0.45), `conf=0.25`, ảnh RGB qua CLAHE;
  - mặc định 450 kcal, ảnh hỏng trả 500, thiếu model trả 503, kiểm khoá nội bộ;
  - không có route `nutrition`.
- **Golden với `best.pt` thật:** 10 ảnh trong `datasets/test` (2 ảnh mỗi lớp, top-1 đúng, độ tin cậy ≥ 0.63), so `food_name`, `nutrition` và độ tin cậy (sai số cho phép ±0.05). Fixture: `tests/contracts/fixtures/predict_food_golden.json`. Test tự bỏ qua nếu thiếu ultralytics.
- **Kiểm thử ngược (mutation):** đổi ngưỡng 0.45, mặc định 450, `conf`, bỏ CLAHE, hoặc đổi 500 thành 400 đều làm test fail.
- **Đổi model có chủ đích:** chạy lại với `REGENERATE_PREDICT_FOOD_GOLDEN=1` (xem docstring), trong một PR riêng có review.

## 3. Package `app/nutrition`

| Module | Nội dung |
| --- | --- |
| `sources.py` | Enum nguồn: nhận diện (`model`, `user_selected`), khẩu phần (`size` S/M/L, `grams`, `count`; nguồn `default_portion`, `count_based`, `user_confirmed`; **không có** `ai_estimated`), dinh dưỡng (`recipe_derived`, `referenced`, `unknown`), xác minh (`verified`, `unverified`) |
| `schemas.py` | `NutrientValues` (`None` = chưa biết, không bao giờ coi là 0); `NutritionLookupResult`: `no_data` thì không có số, `available` thì phải có nguồn `verified`; `DataSourceRef`; `DetectedItem` |
| `detections.py` | Ngưỡng theo từng lớp, bỏ box trùng khác lớp trong **cùng một ảnh**, gom món đếm được; không gộp giữa các ảnh (Q138) |
| `image_io.py` | Nhận diện định dạng bằng magic bytes (JPEG/PNG/WEBP), gọi thẳng plugin decoder của Pillow (không qua `Image.open`, xem mục 5), tối đa 8 MB và 5 ảnh (Q122), giới hạn số pixel, xoay theo EXIF, chuyển RGB, mã lỗi ổn định và không lộ chi tiết thư viện |
| `catalog.py` | Tra cứu khớp chính xác, không khớp chuỗi con. N0 để **rỗng**, nên mọi món đều trả `no_data` |

Cách ly với A được kiểm bằng test: package không import `app.core.nutrition_data`, `app.core.vision_service`, `app.api`, `main`, `torch` hay `ultralytics`; và không module nào của app import package này.

## 4. Benchmark detector (`evaluation/vision`)

```bash
# từ thư mục gốc repo AI; ghi kết quả ra ngoài dataset
python -m evaluation.vision.benchmark_detectors --detector yolo --weights best.pt \
  --data data.yaml --split test --preprocess none --output /tmp/yolo-none.json
python -m evaluation.vision.benchmark_detectors --detector yolo --weights best.pt \
  --data data.yaml --split test --preprocess clahe --output /tmp/yolo-clahe.json
```

- Đo: mAP50 và mAP50-95 theo hai kiểu tính (COCO, và bản port của ultralytics), AP từng lớp, top-1 theo quy tắc của A (ngưỡng 0.45), độ trễ p50/p95, RAM đỉnh (RSS).
- Chỉ đọc dataset, không ghi `labels.cache`, không gọi API hay DB.
- Nên chạy mỗi detector trong một process riêng để số RAM so sánh được.

### 4.1 Kết quả YOLO (`best.pt`), test split 100 ảnh

Máy đo: Mac CPU, Python 3.9.6, torch 2.8.0, ultralytics 8.4.216.

| Tiền xử lý | mAP50 (COCO) | mAP50-95 (COCO) | mAP50 (kiểu ultralytics) | Top-1 của A (đúng / sai / từ chối) | p50 / p95 | RAM đỉnh |
| --- | ---: | ---: | ---: | --- | --- | --- |
| none | 0.714 | 0.413 | 0.713 | 0.70 (70 / 12 / 18) | 101 / 106 ms | 671 MB |
| CLAHE (như A) | 0.653 | 0.383 | 0.654 | 0.66 (66 / 11 / 23) | 104 / 113 ms | 694 MB |

Để đối chiếu, `ultralytics val` chạy trên **bản sao** của test split cho mAP50 **0.764**, mAP50-95 **0.437** (khớp phiên 32), RAM đỉnh khoảng 4.1 GB (batch 16).

### 4.2 Nhận xét

1. **0.764 khác 0.714 vì chế độ NMS, không phải vì cách tính.**
   - `ultralytics val` gọi NMS với `multi_label=True`: một box có thể cho nhiều lớp.
   - Chế độ predict, cũng là chế độ `/predict-food` dùng, thì không.
   - Bản port cách tính của ultralytics chạy trên dự đoán ở chế độ predict vẫn ra 0.713.
   - Vì vậy, khi so model cho nghiệp vụ thật, dùng số ở chế độ predict của harness này.
2. **CLAHE đang làm giảm độ chính xác của A** trên test split: top-1 giảm từ 0.70 xuống 0.66, mAP50 giảm từ 0.714 xuống 0.653. Model có lẽ được train trên ảnh không qua CLAHE.
   - Đây là phát hiện cho nghiệp vụ A. N0 **không sửa**; muốn đổi thì phải làm trong một PR riêng, có golden test mới và được duyệt.
3. **RAM:** predict từng ảnh một có RSS đỉnh khoảng 0.67–0.70 GB, thấp hơn con số 1.5–1.6 GB ghi ở phiên 35 (cách đo của phiên 35 không được ghi lại). Con số 4.1 GB chỉ xảy ra khi chạy `val` batch 16. Cần đo lại trên Modal app riêng (Q140) trước khi kết luận về rủi ro OOM.
4. **Dataset:** test split chỉ có 1/100 ảnh nhiều lớp, nên chưa đánh giá được trường hợp "1 ảnh nhiều món".

### 4.3 RF-DETR

- `RfDetrAdapter` chỉ import gói `rfdetr` (Apache-2.0) khi được gọi. Gói này **không** nằm trong requirements và CI không cài. Không có gói thì adapter báo `AdapterUnavailable`.
- Adapter **chưa chạy với checkpoint RF-DETR thật.** Trước lần chạy đầu cần kiểm:
  - tên lớp model và tham số `--rfdetr-variant` (mặc định `RFDETRBase`);
  - ánh xạ `class_id` (`--class-id-offset` nếu checkpoint đánh số từ 1);
  - định dạng trả về của `predict()` (`xyxy`, `confidence`, `class_id`);
  - ngưỡng `threshold`.
- Muốn so công bằng thì RF-DETR phải được **fine-tune trên cùng 5 lớp**. Checkpoint COCO gốc không biết các món Việt. Việc fine-tune và benchmark sẽ làm trên Modal app riêng có giới hạn chi phí (Q140), ngoài phạm vi N0.

## 5. Rủi ro phát hiện trên nghiệp vụ A (không sửa trong N0)

1. **ultralytics có thể tự cài package khi đang phục vụ request.**
   - Cơ chế: ultralytics 8.4 vá `PIL.Image.open`. Khi Pillow không nhận dạng được ảnh, bản vá gọi `check_requirements("pi-heif")`. Nếu `YOLO_AUTOINSTALL` không bị tắt và máy có mạng, hàm này chạy `pip install pi-heif` ngay trong request.
   - Với `/predict-food`: model được load trước khi `Image.open` chạy, nên một ảnh rác gửi tới endpoint có thể kích hoạt việc cài package trong container Modal.
   - Đề xuất cho PR hardening riêng: đặt `YOLO_AUTOINSTALL=False` (và có thể `YOLO_OFFLINE=1`) trong môi trường Modal, rồi đổi ảnh hỏng thành 400.
   - Đã xử lý ở phía B và test:
     - `app/nutrition/image_io.py` không gọi `Image.open` mà nhận dạng magic bytes rồi gọi thẳng plugin của Pillow;
     - test đặt `YOLO_AUTOINSTALL=False` để CI không cài gì.
2. **CLAHE làm giảm độ chính xác** (mục 4.2).
3. **Ảnh hỏng trả 500 và lộ `str(e)`; suy luận chặn event loop.** Đã có trong kế hoạch PR hardening riêng.

## 6. Giới hạn của N0

- Chưa có API cho nghiệp vụ B, chưa có dữ liệu dinh dưỡng có nguồn (N1), chưa có lớp tính toán khẩu phần.
- Các sửa lỗi trên luồng A (ảnh hỏng trả 400 không lộ `str(e)`, `run_in_threadpool` kèm lock) để ở **PR riêng** theo quyết định của người dùng.
- Golden test chọn ảnh có độ tin cậy ≥ 0.63. Nếu nâng torch/ultralytics làm độ tin cậy lệch quá 0.05, test sẽ báo; khi đó cần review lại trước khi regenerate.
