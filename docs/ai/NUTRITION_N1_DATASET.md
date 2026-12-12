# AI Nutrition N1: chuẩn bị dữ liệu dinh dưỡng và audit nguồn

- Ngày: 2026-12-12. Nhánh `feat/ai-nutrition-n1-dataset`, tạo từ AI `main` `deebfea` (sau khi merge N0, PR #8).
- Phạm vi: audit nguồn dữ liệu, thiết kế mapping, dữ liệu thử nghiệm cho 5 món, schema, đánh giá khả năng tích hợp với `app/nutrition/`.
- **Không** có API mới, **không** đổi `/predict-food`, **không** đưa dữ liệu nào vào catalog runtime (`EMPTY_CATALOG` vẫn rỗng), không dùng dịch vụ trả phí.

## 1. Kết luận nhanh

| Nguồn | Giấy phép | Dùng được trong N1? |
| --- | --- | --- |
| USDA FoodData Central (SR Legacy, FNDDS, Foundation) | **CC0 1.0** (đã xác minh) | **Có.** Mọi số trong `data/nutrition/` đều lấy từ đây |
| Bảng thành phần thực phẩm Việt Nam 2007 (Viện Dinh dưỡng, NXB Y học) | **Không tìm thấy** license hay điều khoản tái sử dụng | **Không.** Chỉ liệt kê, chưa chép số nào |
| Cổng tra cứu giá trị dinh dưỡng của Viện Dinh dưỡng (viendinhduong.vn) | "Free access", điều khoản không nêu | **Không** (đọc miễn phí không có nghĩa là được chép vào dataset) |
| Công thức nhóm tự cân (Q120) | Thuộc dự án | Chưa có dữ liệu |

**Hệ quả:** chưa món nào đủ điều kiện vào catalog. Phở và gỏi cuốn có số tham chiếu dạng **proxy** (công thức Mỹ trong FNDDS). Bánh mì, bún và bột chiên chưa có số ở cấp món.

## 2. Audit nguồn dữ liệu

### 2.1 USDA FoodData Central

- **Giấy phép:** trang API Guide (fdc.nal.usda.gov/api-guide), mục *Licensing*, ghi:
  - "USDA FoodData Central data are in the public domain and they are not copyrighted. They are published under CC0 1.0 Universal (CC0 1.0)";
  - "No permission is needed for their use, but we request that users list FoodData Central as the source of the data".
- **Dùng thương mại:** FAQ của FDC liệt kê "Developing commercial nutrient analysis software and applications" là một cách dùng.
- **Trích dẫn đề nghị:** "U.S. Department of Agriculture, Agricultural Research Service. FoodData Central, 2019. fdc.nal.usda.gov."
- **Tải về:** bản dump CSV/JSON, không cần tài khoản. N1 dùng 3 bản, tải ngoài repo; SHA-256 ghi trong `data/nutrition/sources.json`:

| Bộ dữ liệu | Bản | Kích thước nén | Vai trò |
| --- | --- | --- | --- |
| SR Legacy (CSV) | 2018-04, bản cuối, không cập nhật thêm | ~6 MB | Nguyên liệu |
| FNDDS 2021–2023 (JSON) | 2024-10-31 | ~3.6 MB | Món chế biến, khẩu phần, công thức tham khảo |
| Foundation Foods (JSON) | 2026-10-29 | ~0.7 MB | Dự phòng cho N2 (424 thực phẩm, chưa dùng) |

- **API:** cần key data.gov; DEMO_KEY bị giới hạn 30 request/giờ và 50 request/ngày, key thường 1.000 request/giờ. **N1 không dùng API**, chỉ dùng bản dump offline, nên không cần key và không phát sinh chi phí.
- **Không tải:** Branded Foods (3 GB, dữ liệu nhãn hàng hoá Mỹ, không cần).

### 2.2 Bảng thành phần thực phẩm Việt Nam 2007

- Trích dẫn: Viện Dinh dưỡng (2007). *Bảng thành phần thực phẩm Việt Nam*. Hà Nội: Nhà xuất bản Y học.
- **Thư mục FAO/INFOODS:**
  - bản 2017 (Bộ Y tế, 302 trang) được ghi là "Print-only";
  - mục 2007 trỏ tới cổng tra cứu của Viện Dinh dưỡng ("Free access", "Searchable website");
  - cả hai trang **không** có câu nào về bản quyền hay license.
- Các bản PDF trên trang bên thứ ba (ví dụ academia.edu) **không phải nguồn được phép**. Không tải, không dùng.
- **Kết luận:** coi là **có bản quyền, chưa được phép** cho tới khi có văn bản cho phép của Viện Dinh dưỡng hoặc NXB Y học. Trong `sources.json`, nguồn này có `verification = unverified` và `usable_for_values = false`; validator **từ chối** mọi số trỏ vào nó.
- Ghi chú cho đồ án:
  - Trích dẫn vài số liệu trong báo cáo khoá luận (mục đích học thuật, có ghi nguồn) khác với việc chép cả bảng vào dataset của sản phẩm.
  - Việc thứ hai cần được phép. Câu hỏi Q145.

### 2.3 Nguồn khác đã cân nhắc

- **Nutrition5k** (CC BY 4.0) và **FoodSeg103** (Apache-2.0) đã ghi ở phiên 35. Đây là dataset ảnh và phân đoạn, không phải bảng thành phần. Không dùng trong N1.

## 3. Thiết kế mapping

1. **Tên:** mỗi mục có `name_vi` (có dấu), `name_en` và `aliases_vi` (tên gọi khác, không dấu hoặc theo vùng). Tra cứu runtime vẫn dùng `dish_key` khớp chính xác (`catalog.normalize_dish_key`), không khớp chuỗi con (bài học từ `nutrition_data.py`, mục 3 của `NUTRITION_DATA_AUDIT.md`).
2. **Nối với detector:** `model_class` của món là **tên lớp trong `data.yaml`** (`Banh-Mi`, `Bot Chien`, `Bun`, `Goi-Cuon`, `Pho`), không phải `food_name` hiển thị của `/predict-food`. Test kiểm 5 món phủ đúng 5 lớp.
3. **Nối với USDA:** `source_ref = {source_id, food_id (fdcId), food_code (NDB number hoặc FNDDS food code), description}`. Mỗi mapping có `match_quality`:
   - `exact`: cùng thực phẩm, cùng trạng thái;
   - `close`: cùng thực phẩm, khác nhỏ (cách cắt, giống, độ ẩm);
   - `proxy`: thực phẩm khác nhưng gần về dinh dưỡng, **bắt buộc** có `match_note` giải thích;
   - `unmapped`: không có bản ghi phù hợp, giá trị để `null`.
4. **Đơn vị chuẩn:** mọi giá trị là **trên 100 g phần ăn được** (`per_100g`). Gồm 4 chỉ số: năng lượng (kcal, FDC nutrient 1008/208), protein (1003/203), carbohydrate theo hiệu số (1005/205), chất béo tổng (1004/204). Không có giá trị nào thì để `null`, không bao giờ để 0.
5. **Nguyên liệu và món chế biến:**
   - `ingredients.json` chỉ chứa nguyên liệu, có `state` = `raw` / `cooked` / `processed`;
   - `dishes.json` chứa món chế biến (`kind = prepared_dish`), gồm:
     - `references`: bản ghi cấp món từ nguồn có license, luôn là proxy;
     - `team_recipe`: công thức nhóm tự cân.
6. **Kết quả mapping hiện tại:** 38 nguyên liệu, gồm 13 `exact`, 16 `close`, 7 `proxy`, 2 `unmapped`.
   - `unmapped`: **chả lụa** và **tía tô / kinh giới**.
   - `proxy`: nước dùng bò, giấm gạo, bánh mì ổ, pa tê, bơ trứng, bột năng, dầu ăn.

## 4. 5 món thử nghiệm

Chọn đúng 5 lớp của `best.pt`, để N2 nối được với output detector.

| `dish_key` | Lớp model | Biến thể chọn | Tham chiếu có license | Chất lượng hiện tại |
| --- | --- | --- | --- | --- |
| `pho_bo` | `Pho` | Phở bò tái-chín | FNDDS 2707124 "Soup, pho, with meat": 77 kcal, P 5.81, C 5.6, F 3.33 /100 g; 1 cup = 245 g | `reference_proxy` |
| `goi_cuon` | `Goi-Cuon` | Gỏi cuốn tôm thịt | FNDDS 2708704 "Roll with meat and/or shrimp, vegetables and rice paper, not fried": 112 kcal, P 5.65, C 17.2, F 2.65 /100 g; 1 cuốn = 71 g | `reference_proxy` |
| `banh_mi_thit` | `Banh-Mi` | Bánh mì thịt nguội | Không có trong FNDDS | `no_data` |
| `bun_thit_nuong` | `Bun` | Bún thịt nướng (**tạm chọn**, Q147) | Không có | `no_data` |
| `bot_chien` | `Bot Chien` | Bột chiên trứng | Không có | `no_data` |

**Về tham chiếu FNDDS (proxy):**
- Đây là công thức Mỹ.
  - Phở: 100 g gồm 50 g nước, 20 g bánh phở, 20 g thịt bò, 5 g giá, 5 g hành và muối.
  - Gỏi cuốn: nhiều cà rốt và giá, có đậu phộng, không có bún và thịt ba chỉ.
- Không đại diện cho món Việt Nam bán ở quán.
- Chỉ dùng để **so sánh và kiểm tra độ hợp lý** khi có công thức cân thật. Có hiển thị cho người dùng hay không là câu hỏi Q146.
- Trong `recipe` của tham chiếu, `grams` là khối lượng nguyên liệu của mẻ công thức FNDDS, **không** phải trên 100 g. Gỏi cuốn tổng 420 g, phở tổng 100.9 g. FNDDS còn áp dụng hệ số hao hụt và độ ẩm nên không cộng thẳng được.

**Về công thức nhóm (`team_recipe`):**
- Mỗi món có danh sách nguyên liệu thường gặp, ghi `composition_basis` là "mô tả món, chưa có định lượng".
- **Mọi `grams` và `serving_grams` đều là `null`**, `status = pending_weighing`.
- Validator từ chối nếu công thức đang chờ cân mà lại có số gram. Không có định lượng nào do Claude tự đặt.
- Khi nhóm cân xong:
  - `status = weighed`;
  - mỗi dòng đều có gram;
  - có `serving_grams`, `measured_by`, `measured_on`.

## 5. Schema dữ liệu

File trong `data/nutrition/`, cùng `schema_version = 1`, được kiểm bởi `app/nutrition/dataset.py` (pydantic, `extra = forbid`).

```
sources.json      SourceRecord[]
  source_id, name, publisher, release, license, license_url, license_evidence,
  url, download_url, download_sha256, citation,
  verification (verified|unverified), usable_for_values (bool), checked_on, notes

ingredients.json  IngredientEntry[]                     (Ingredient mapping)
  ingredient_id, name_vi, name_en, aliases_vi[], state (raw|cooked|processed),
  source_ref {source_id, food_id, food_code, description} | null,
  match_quality (exact|close|proxy|unmapped), match_note,
  per_100g {energy_kcal, protein_g, carbs_g, fat_g}       (Nutrition values)

dishes.json       DishEntry[]                           (Food catalog)
  dish_key, model_class, name_vi, name_en, aliases_vi[], kind, variant_note,
  references[] {source_ref, match_quality, match_note, per_100g,
                portions {mô tả: gram}, recipe[] {source_food_code, description, grams, ingredient_id}}
  team_recipe {status (pending_weighing|weighed), composition_basis,
               lines[] {ingredient_id, grams|null, note},   (Recipe ingredients)
               serving_grams|null, measured_by, measured_on} (Serving weight)
```

**Ràng buộc** (validator và test):
- Mọi số phải trỏ tới nguồn có `usable_for_values = true`. Chỉ nguồn `verified` mới được đặt `usable_for_values = true`.
- Nguyên liệu `unmapped` không có số. Nguyên liệu đã map thì bắt buộc có số. `proxy` bắt buộc có ghi chú.
- Không trùng id. Công thức chỉ được tham chiếu nguyên liệu có trong `ingredients.json`.
- Giá trị không âm. Thiếu thì để `null`.

**Confidence / data quality** (`data_quality()`):

| Nhãn | Điều kiện |
| --- | --- |
| `recipe_derived` | Công thức nhóm đã cân **và** mọi nguyên liệu vừa có nguồn có license đã xác minh, vừa là `exact` hoặc `close` có `match_note` (`dish_readiness()` trả rỗng). `proxy` và `unmapped` luôn chặn |
| `reference_proxy` | Chưa đủ điều kiện trên, nhưng có tham chiếu cấp món (FNDDS). Tham chiếu cấp món không bao giờ làm món thành `recipe_derived`, kể cả khi ghi `exact` |
| `no_data` | Không có gì |

`match_quality` của từng nguyên liệu là độ tin cậy ở mức nguyên liệu.

**License khác độ tương đồng (sửa sau review PR #9):** nguồn có license (FDC CC0) chỉ cho biết **được phép dùng số**, không cho biết số đó **mô tả đúng món Việt**. `ingredient_blockers()` kiểm hai điều kiện riêng:
- nguồn `usable_for_values`;
- `match_quality` thuộc `RECIPE_ELIGIBLE_MATCHES` (`exact`, `close`), và `close` phải có `match_note`.

`recipe_match_notes()` trả `match_note` của các nguyên liệu trong công thức nhóm, để N2 giữ ghi chú `close` cạnh số liệu.

Hệ quả với dữ liệu hiện tại: cả 5 món đều còn ít nhất một nguyên liệu `proxy` hoặc `unmapped`, nên **cân công thức thôi chưa đủ** để món nào thành `recipe_derived`. 4 nguyên liệu `close` chưa có `match_note`: `chili_red_raw`, `lettuce_raw`, `shrimp_cooked`, `soy_sauce`.

## 6. Công cụ và cách kiểm lại

- `evaluation/nutrition/fdc_extract.py` điền và kiểm số từ bản dump FDC:
  - không mạng, không key;
  - chỉ sửa giá trị, mô tả, mã, khẩu phần và công thức tham khảo;
  - không sửa quyết định mapping.
- Mọi số hiện có đều được điền bằng `--fill`, không gõ tay. Người review kiểm lại như sau:

```bash
# tải 2 file từ https://fdc.nal.usda.gov/download-datasets, giải nén NGOÀI repo
python -m evaluation.nutrition.fdc_extract --check \
  --sr-legacy-dir /path/FoodData_Central_sr_legacy_food_csv_2018-04 \
  --fndds-json /path/surveyDownload.json
# -> OK: dataset matches the FDC dumps
```

- Bản dump **không** được commit vào repo; chỉ ghi URL và SHA-256.

## 7. Đánh giá khả năng tích hợp với `app/nutrition/`

| Thành phần N0 | Ảnh hưởng của N1 |
| --- | --- |
| `schemas.NutrientValues` | Dùng lại cho `per_100g` (cùng 4 trường, `None` = chưa biết) |
| `sources.VerificationStatus` | Dùng lại cho `SourceRecord.verification` |
| `schemas.NutritionLookupResult` (`available` cần nguồn `verified`) | Khớp: món `recipe_derived` có nguồn FDC verified. Việc chuyển đổi để ở N2 |
| `sources.NutritionSource` (`recipe_derived`, `referenced`) | Khớp với `DataQuality` (`recipe_derived`, `reference_proxy`) |
| `sources.PortionUnit` (S/M/L, grams, count) | `serving_grams` là cơ sở cho khẩu phần M. S/L và gram mỗi đơn vị (gỏi cuốn theo cuốn) cần thêm trường ở N2 |
| `catalog.NutritionCatalog` / `EMPTY_CATALOG` | **Không đổi**, vẫn rỗng. N2 sẽ dựng catalog từ những món `dish_readiness() == []` |
| `detections` (ngưỡng theo lớp) | `model_class` nối 1-1 với tên lớp detector |

**Việc N2 cần làm** (chưa làm, chờ review N1):
1. Bộ tính trên 100 g: tổng (gram × giá trị /100) chia tổng gram.
2. Xử lý **hao hụt khi nấu**: dùng nguyên liệu ở trạng thái đã nấu, hoặc cân thành phẩm (Q149).
3. Chuyển đổi sang `NutritionLookupResult`.
4. Quy đổi S/M/L và theo số đơn vị.
5. Trên ingredient cho `match_quality` vào response.

**Isolation:** test kiểm rằng code runtime (trừ `dataset.py`) không đọc `data/nutrition` và không import `app.nutrition.dataset`. Nghiệp vụ A không bị ảnh hưởng.

## 8. Dữ liệu còn thiếu hoặc chưa xác minh

1. **Định lượng công thức của cả 5 món:** chờ nhóm cân (Q120, Q148).
2. **Khối lượng khẩu phần** (`serving_grams`) và S/M/L: chưa có.
3. **License Bảng thành phần thực phẩm Việt Nam 2007:** chưa xác minh (Q145).
4. **Nguyên liệu `unmapped`:** chả lụa, tía tô / kinh giới (Q150).
5. **Proxy cần thay khi có nguồn tốt hơn:** nước dùng bò (mỡ và xương khác stock Mỹ), bánh mì ổ Việt Nam, pa tê, bơ trứng, dầu thấm khi chiên.
6. **Hệ số hao hụt khi nấu:**
   - thịt nướng, ba chỉ luộc, nạm bò, bánh bột hấp rồi chiên;
   - đường thấm vào đồ chua.
7. **Biến thể món:** lớp `Bun` gộp nhiều món bún (Q147); lớp `Pho` không phân biệt bò/gà.
8. **Năng lượng:** dùng FDC nutrient 1008 (kcal) như dữ liệu gốc, không tự tính lại. Test kiểm Atwater (4P + 4C + 9F) lệch dưới 12% với nguyên liệu trên 100 kcal, chỉ để bắt lỗi chép.

## 9. Câu hỏi cần xác nhận trước N2

- **Q145:** Có liên hệ Viện Dinh dưỡng / NXB Y học xin phép dùng Bảng thành phần thực phẩm Việt Nam 2007 (hoặc 2017) trong dataset sản phẩm không? Nếu chưa xin được, N2 chỉ dùng USDA (CC0) và ghi rõ giới hạn "số liệu USDA cho nguyên liệu tương đương".
- **Q146:** Có cho hiển thị số tham chiếu FNDDS (proxy, công thức Mỹ) cho phở và gỏi cuốn, với nhãn "tham khảo, công thức Mỹ", khi chưa có công thức cân? Hay giữ `no_data` cho tới khi có công thức cân (đề xuất)?
- **Q147:** Lớp `Bun` nên đại diện cho món nào: bún thịt nướng (đang tạm chọn), bún bò Huế hay bún chả? Hay bắt người dùng chọn biến thể sau khi nhận diện?
- **Q148:** Quy trình cân của nhóm:
  - số mẫu mỗi món (đề xuất ≥ 3 quán, ≥ 2 suất mỗi quán);
  - cân thành phẩm hay cân nguyên liệu sống;
  - loại cân (độ chính xác 1 g);
  - ai cân, khi nào.
- **Q149:** Hao hụt khi nấu: cân nguyên liệu ở trạng thái đã nấu (đơn giản, đề xuất), hay dùng hệ số retention/yield của USDA (phức tạp hơn)?
- **Q150:** Chả lụa, tía tô / kinh giới chưa có nguồn có license: chấp nhận bảng dinh dưỡng trên nhãn sản phẩm chả lụa đóng gói (cần ảnh nhãn làm bằng chứng), bỏ qua tía tô (khối lượng rất nhỏ, ghi `unmapped`), hay chờ Q145?
- **Q151:** License cho dữ liệu nhóm tự cân và ảnh tự chụp (liên quan Q132), ví dụ CC BY 4.0?
