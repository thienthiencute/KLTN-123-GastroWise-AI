# Audit dữ liệu dinh dưỡng hiện có (AI Nutrition N0)

- Ngày: 2026-12-12. Commit gốc: AI `main` `9932854`.
- Phạm vi: mọi số calo/macro mà AI service đang trả hoặc tài liệu đang ghi.
- Kết luận: **không có số nào có nguồn.** Toàn bộ là dữ liệu **chưa xác minh** (`unverified`). Không được dùng làm dữ liệu chính thức của AI Nutrition.
- Theo quyết định Q136 (a): giữ nguyên các số này trong response `/predict-food` để không ảnh hưởng nghiệp vụ A (gợi ý món/quán từ ảnh). N0 chỉ ghi nhận trạng thái, không sửa giá trị.

## 1. Nơi chứa số liệu

| Nơi | Dùng ở đâu | Nguồn | Trạng thái |
| --- | --- | --- | --- |
| `app/core/nutrition_data.py` (`VIETNAMESE_FOOD_NUTRITION`, 25 key, 18 món) | `/predict-food` (`vision_service.get_nutrition_for_dish`), `nlu_service` (copilot/chat) | Không ghi. Thêm vào commit `f29f940` (2026-11-17), không có trích dẫn | unverified |
| Giá trị mặc định trong `vision_service.get_nutrition_for_dish`: 450 kcal, P 18 g, C 55 g, F 12 g, "1 khẩu phần &lt;tên món&gt;" | `/predict-food` khi tên món không khớp dict | Không có (số bịa cho món lạ) | unverified |
| Bảng mục 4 của `docs/ai/FOOD_RECOGNITION.md` (5 món) | Chỉ tài liệu. Collection `food_nutrition_dictionary` không tồn tại trong code | Không ghi | unverified, **mâu thuẫn với dict** |

## 2. Dict `VIETNAMESE_FOOD_NUTRITION`

Giá trị trên một khẩu phần mô tả bằng chữ, không có khối lượng gram. Cột "Atwater" là 4·P + 4·C + 9·F, chỉ để kiểm tính nhất quán nội bộ; khớp Atwater **không** có nghĩa là số đúng.

| Key | kcal | P (g) | C (g) | F (g) | Khẩu phần | Atwater (lệch) |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| `bánh mì` / `banh mi` | 385 | 12.5 | 55.0 | 14.0 | 1 ổ bánh mì kẹp thịt chả | 396 (+3%) |
| `phở` / `pho` | 460 | 24.0 | 62.0 | 11.5 | 1 tô phở bò tái chín | 448 (−3%) |
| `bún` / `bun` | 440 | 22.0 | 58.0 | 12.0 | 1 tô bún nước | 428 (−3%) |
| `bún bò huế` / `bun bo hue` | 530 | 28.0 | 60.0 | 18.0 | 1 tô bún bò Huế đầy đủ | 514 (−3%) |
| `bún chả` | 510 | 25.0 | 65.0 | 15.0 | 1 suất bún chả nướng than hoa | 495 (−3%) |
| `bún đậu mắm tôm` | 580 | 26.0 | 54.0 | 24.0 | 1 mẹt bún đậu thập cẩm | 536 (−8%) |
| `bún riêu` | 420 | 18.0 | 56.0 | 13.0 | 1 tô bún riêu cua đồng | 413 (−2%) |
| `cơm tấm` / `com tam` | 650 | 32.0 | 78.0 | 21.0 | 1 đĩa cơm sườn bì chả | 629 (−3%) |
| `cơm gà` | 590 | 34.0 | 68.0 | 18.0 | 1 đĩa cơm gà xé / luộc | 570 (−3%) |
| `gỏi cuốn` / `goi cuon` | 180 | 9.0 | 28.0 | 2.5 | 3 cuốn tôm thịt chấm tương | 170 (−5%) |
| `bột chiên` / `bot chien` | 480 | 11.0 | 52.0 | 24.0 | 1 đĩa bột chiên 2 trứng | 468 (−2%) |
| `bánh xèo` | 420 | 14.0 | 46.0 | 20.0 | 1 cái bánh xèo giòn rụm | 420 (0%) |
| `bánh cuốn` | 320 | 12.0 | 48.0 | 8.0 | 1 đĩa bánh cuốn nóng chả lụa | 312 (−2%) |
| `hủ tiếu` | 450 | 21.0 | 64.0 | 10.0 | 1 tô hủ tiếu Nam Vang | 430 (−4%) |
| `mì quảng` | 480 | 22.0 | 60.0 | 14.0 | 1 tô mì Quảng tôm thịt | 454 (−5%) |
| `nem nướng` | 390 | 19.0 | 35.0 | 16.0 | 1 phần nem nướng bánh tráng | 360 (−8%) |
| `cà phê sữa đá` | 140 | 2.5 | 22.0 | 4.0 | 1 ly cà phê sữa đá pha phin | 134 (−4%) |
| `chè thái` | 280 | 3.0 | 52.0 | 7.0 | 1 ly chè Thái sầu riêng | 283 (+1%) |

## 3. Vấn đề phát hiện

1. **Không nguồn, không gram:** khẩu phần chỉ là mô tả ("1 tô"), nên không quy đổi được sang S/M/L, gram hay số đơn vị (Q137).
2. **Mâu thuẫn với tài liệu:** `FOOD_RECOGNITION.md` ghi phở bò 480 kcal, cơm tấm 680, bún chả 520, bánh mì 390, gỏi cuốn 220 (3 cuốn, 18 g đạm). Dict ghi lần lượt 460, 650, 510, 385, 180 (9 g đạm). Không bên nào có nguồn.
3. **Khớp chuỗi con sai món:** sau khi khớp chính xác thất bại, `get_nutrition_for_dish` lấy key đầu tiên là chuỗi con của tên món (hoặc ngược lại). Ví dụ "Bún Bò" (từ mapping `bun bo`) nhận số của `bún` (440), "Phở Gà" nhận số của phở bò (460).
4. **Mặc định 450 kcal:** mọi món không khớp đều nhận cùng một bộ số. Với 5 lớp hiện tại của `best.pt` thì nhánh này **không chạy** (cả 5 tên đều khớp dict: `Bánh Mì`, `Bot Chien`, `Bun`, `Gỏi Cuốn`, `Phở`), nhưng sẽ chạy ngay khi model thêm lớp.
5. **Tên hiển thị không dấu:** lớp `Bun` trả `food_name` "Bun" và lớp `Bot Chien` trả "Bot Chien", vì `EN_VI_MAPPING` thiếu key `bun` và `bot chien`. Đây là hành vi của nghiệp vụ A, đã được pin trong regression test; N0 không sửa.

## 4. Quy tắc cho AI Nutrition (nghiệp vụ B)

- Package `app/nutrition` **không import** `app.core.nutrition_data`. Test `tests/test_nutrition_foundation.py` kiểm tra điều này.
- Thiếu dữ liệu thì trả `status="no_data"` và mọi giá trị là `None`. Không có giá trị mặc định.
- Một kết quả `available` phải có ít nhất một nguồn `verified` (schema bắt buộc). Dữ liệu trong dict này không bao giờ đạt điều kiện đó.
- Nguồn dự kiến cho N1 (Q119): Bảng thành phần thực phẩm Việt Nam 2007 kết hợp USDA FoodData Central (CC0). Phải xác minh license của bảng Việt Nam và ghi trích dẫn cho từng số. Công thức món do nhóm tự cân (Q120).
- Kết quả N1: xem `docs/ai/NUTRITION_N1_DATASET.md`. USDA FDC đã xác minh CC0; bảng Việt Nam 2007 **chưa** tìm thấy license nên chưa dùng.

## 5. Không làm trong N0

- Không đổi, xoá hay thêm số trong dict.
- Không đổi response `/predict-food`, kể cả mặc định 450 kcal.
- Không sửa `nlu_service`.
