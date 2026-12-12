# AI Nutrition N2a: Nutrition Engine

- **Ngày:** 2026-12-13.
- **Nhánh:** `feat/ai-nutrition-n2a-engine`, tạo từ AI `main` `3848d77` (sau khi N1 merge).
- **Phạm vi:** chỉ có engine tính toán thuần trong `app/nutrition/engine.py`.
  - Không có route/API, không Modal, không đụng BE/FE/Mobile.
  - `/predict-food`, YOLO, `best.pt` không đổi.
- **Dataset `data/nutrition/`: không thay đổi.** Mục 4 chỉ là audit và đề xuất. Mọi thay đổi mapping/ghi chú chờ người dùng quyết định.

## 1. Engine làm gì

| Hàm | Kết quả |
|---|---|
| `lookup_ingredient(ds, id)` | Thông tin một nguyên liệu: tên, trạng thái, `match_quality`, `match_note`, nguồn (`SourceCitation`: dataset, license, FDC ID, mô tả bản ghi), `per_100g`, `eligible_for_recipe`, `blockers`. Id lạ → `found=False`. Chỉ khớp đúng id, không tra mờ. |
| `analyze_dish(ds, key, include_reference_values=False)` | `DishNutrition`: nhãn `data_quality`, `blockers`, `per_100g`, `recipe_grams`, `serving_grams`, `per_serving`, đóng góp từng nguyên liệu, `match_notes`, tham chiếu cấp món, nguồn gốc công thức (ai cân, ngày cân), giả định. |
| `portion_nutrients(result, unit, amount/size)` | Dinh dưỡng cho một khẩu phần theo gram hoặc size M. Nếu không tính được thì trả `nutrients=None` kèm `reason`. |
| `scale`, `per_100g_of`, `sum_nutrients` | Phép tính cơ bản. `None` giữ nguyên là `None`. |
| `analyze_all(ds)` | `analyze_dish` cho mọi món. |

**Cách tính (chỉ cho `recipe_derived`):**
- Đóng góp của từng dòng = `gram × per_100g / 100`.
- Tổng món = cộng theo từng chỉ số.
- `per_100g` = tổng × 100 / tổng gram công thức.
- `per_serving` = `per_100g × serving_grams / 100`.

## 2. Quy tắc độ tin cậy

1. **Chỉ món `recipe_derived` mới có số chính thức.** Engine lấy `dish_readiness()` của N1 làm cổng: công thức nhóm phải đã cân, và mọi nguyên liệu phải:
   - từ nguồn có license (`usable_for_values`);
   - là `exact`, hoặc `close` có `match_note`.
2. **Nguyên liệu `PROXY` hoặc `UNMAPPED` chặn cả món.** License của nguồn **không** đồng nghĩa với độ tương đồng dinh dưỡng: ví dụ `cooking_oil` có số CC0 nhưng vẫn bị chặn vì là proxy.
3. **Tham chiếu FNDDS cấp món luôn tối đa là `reference_proxy`,** kể cả khi ghi `exact`.
   - `per_100g`/`per_serving` của món luôn `None`.
   - Số FNDDS chỉ được gắn vào `references[].per_100g` khi người gọi bật `include_reference_values=True`, và vẫn tách khỏi trường chính thức. Mặc định là tắt, vì Q146 còn mở.
   - Engine **không** dùng `NutritionStatus.AVAILABLE`/`NutritionLookupResult`. Việc nối vào catalog/API để ở N2b.
4. **`no_data`/`reference_proxy` luôn có lý do cụ thể** (`blockers`). Validator của `DishNutrition` từ chối mọi kết quả không phải `recipe_derived` mà lại có số chính thức.
5. **Không tạo số.**
   - Thiếu một chỉ số ở bất kỳ nguyên liệu nào thì tổng chỉ số đó là `None`, không tính là 0.
   - Không có giá trị mặc định.
   - Không tự điền gram.
6. **Khẩu phần:**
   - **gram:** người dùng nhập (`user_confirmed`);
   - **size M** = `serving_grams` đã cân (`default_portion`);
   - **S/L và theo số đơn vị (cuốn):** trả `None` vì dataset chưa có khối lượng cân thật.
7. **Hao hụt khi nấu (Q149 còn mở): không áp hệ số nào.** Tổng khối lượng là tổng gram các dòng, theo trạng thái khai báo của từng nguyên liệu. Giả định này được ghi trong `assumptions` của kết quả.

## 3. Kết quả trên dataset hiện tại

| Món | Nhãn | Lý do chặn chính |
|---|---|---|
| `pho_bo` | `reference_proxy` | chưa cân; `beef_broth` proxy; `chili_red_raw` thiếu note |
| `goi_cuon` | `reference_proxy` | chưa cân; `perilla_raw` unmapped; `shrimp_cooked`, `lettuce_raw` thiếu note |
| `banh_mi_thit` | `no_data` | chưa cân; 3 proxy + `cha_lua` unmapped; 2 nguyên liệu thiếu note |
| `bun_thit_nuong` | `no_data` | chưa cân; `cooking_oil` proxy; `perilla_raw` unmapped; 2 nguyên liệu thiếu note |
| `bot_chien` | `no_data` | chưa cân; `tapioca_starch`, `cooking_oil`, `vinegar` proxy; `soy_sauce` thiếu note |

Không món nào có số chính thức. `EMPTY_CATALOG` vẫn rỗng.

## 4. Audit dữ liệu (chỉ đề xuất, chưa sửa dataset)

**Cách làm:**
- Tải lại 3 bản dump FDC chính thức. SHA-256 khớp `sources.json`.
- `fdc_extract --check` → `OK: dataset matches the FDC dumps`.
- Tra mô tả trong SR Legacy (CSV 2018-04), FNDDS 2021–2023 (JSON 2024-10-31) và Foundation (JSON 2026-10-29).
- Mọi số dưới đây lấy từ dump, tính trên 100 g, theo thứ tự kcal / P / C / F.

**Lưu ý về Foundation:** năng lượng ở đây là "Energy (Atwater …)", không phải nutrient 1008 như SR. Không nên trộn với SR khi chưa thống nhất.

### 4.1 Bốn nguyên liệu `CLOSE` thiếu `match_note` (Q152)

| Nguyên liệu | Mapping hiện tại | Ứng viên khác | Đề xuất `match_note` (chưa ghi vào dataset) | Mức tin |
|---|---|---|---|---|
| `chili_red_raw` | SR **170106** (NDB 11819) "Peppers, hot chili, red, raw": 40 / 1.87 / 8.81 / 0.44 | 170497 "Peppers, hot chili, green, raw": 40 / 2.0 / 9.46 / 0.2 | "SR không ghi giống ớt; ớt hiểm / ớt sừng Việt Nam có thể khác độ ẩm. Khối lượng dùng rất nhỏ (vài gram), ảnh hưởng tổng không đáng kể." | Cao: cùng loại thực phẩm, cùng trạng thái |
| `lettuce_raw` | SR **169249** (NDB 11253) "Lettuce, green leaf, raw": 15 / 1.36 / 2.87 / 0.15 | 168429 butterhead (xà lách mỡ): 13 / 1.35 / 2.23 / 0.22; Foundation 2346391 "Lettuce, leaf, green, raw" (Atwater 22.0 / 1.09 / 4.07 / 0.16) | "Xà lách lá xanh; quán có thể dùng xà lách mỡ (butterhead, SR 168429, 13 kcal). Chênh ≤ 2 kcal/100 g." | Cao. Cần xác nhận loại xà lách quán dùng |
| `shrimp_cooked` | SR **171971** (NDB 15151) "Crustaceans, shrimp, mixed species, cooked, moist heat (may contain additives to retain moisture)": 119 / 22.78 / 1.52 / 1.7 | **175180** (NDB 15271) "Crustaceans, shrimp, cooked": 99 / 23.98 / 0.2 / 0.28; FNDDS 2706363 "Shrimp, steamed or boiled": 90 / 17.2 / 1.15 / 1.28 | Nếu giữ 171971: "Tôm luộc, nhiều loài; bản ghi có thể gồm phụ gia giữ nước, tôm tươi luộc tại quán thường không có. Bản ghi thay thế 175180 (99 kcal)." | **Trung bình: cần quyết định.** Hai bản ghi SR lệch khoảng 20 kcal (17%), fat 1.7 so với 0.28. FNDDS gỏi cuốn cũng dùng 171971. |
| `soy_sauce` | SR **174277** (NDB 16123) "Soy sauce made from soy and wheat (shoyu)": 53 / 8.14 / 4.93 / 0.57 | 174279 HVP (thủy phân): 60 / 7.0 / 7.84 / 0.51; 174278 tamari: 60 / 10.51 / 5.57 / 0.1 | "Nước tương / xì dầu ở Việt Nam có cả loại lên men và loại thủy phân (HVP, SR 174279); loại cụ thể tùy nhãn quán dùng. Chênh ≤ 7 kcal/100 g, dùng vài gram." | Cao về độ lớn; loại cụ thể chưa rõ |

**Đề xuất:**
- Giữ 3 mapping `chili_red_raw`, `lettuce_raw`, `soy_sauce` và thêm note như trên.
- Với `shrimp_cooked`: cần bạn chọn giữ 171971 + note, hay đổi sang 175180.
- **Chưa ghi note nào vào dataset** (quy tắc Q152: không viết thay người dùng).

### 4.2 Bảy nguyên liệu `PROXY` (Q154)

| Nguyên liệu | Mapping hiện tại | Ứng viên USDA rà được | Tương đồng / khác biệt ảnh hưởng dinh dưỡng | Đề xuất |
|---|---|---|---|---|
| `beef_broth` | SR **172883** "Soup, stock, beef, home-prepared": 13 / 1.97 / 1.2 / 0.09 | 171538 "Soup, beef broth or bouillon canned, ready-to-serve": 7 / 1.14 / 0.04 / 0.22; FNDDS 2707132 "Soup, broth": 6; FNDDS phở (2707124) không có dòng nước dùng riêng | Không có bản ghi nào gần nước phở hơn. Nước phở hầm xương, mỡ nổi, đường phèn, gia vị nên năng lượng và chất béo có thể cao hơn nhiều so với stock Mỹ. | **Giữ PROXY.** Cách duy nhất là nhóm đo hoặc cân (Q148). |
| `baguette_vn` | SR **172675** "Bread, french or vienna (includes sourdough)": 272 / 10.75 / 51.88 / 2.42 | 172795 "Rolls, french": 277 / 8.6 / 50.2 / 4.3; FNDDS 2707604 "Bread, Cuban": 272 / 10.8 / 51.9 / 2.42; FNDDS 2707663 hoagie roll: 279 | Ứng viên lệch nhau ≤ 2% kcal/100 g. Khác biệt chính của bánh mì Việt là ruột xốp (khối lượng ổ) và có thể pha bột gạo; chưa có số đo. | **Giữ PROXY** tới khi bạn quyết. Có thể cân nhắc CLOSE + note, vì khối lượng ổ sẽ được cân riêng. |
| `liver_pate` | SR **172930** "Pate, liver, not specified, canned": 319 / 14.2 / 1.5 / 28.0 | 173870 "Liver sausage, liverwurst, pork": 326 / 14.1 / 2.2 / 28.5; 171621 Braunschweiger (pork): 327 / 14.5 / 3.1 / 28.5; 172928 "Pate, chicken liver, canned": 201 / 13.45 / 6.55 / 13.1 | Pa tê Việt thường từ gan heo + mỡ heo nên gần nhóm liverwurst heo, nhưng số gần như bản ghi hiện tại. Khoảng 201–327 kcal cho thấy độ bất định lớn (fat 13–28 g). | **Giữ PROXY.** Không có bản ghi tốt hơn rõ rệt. |
| `mayonnaise` | SR **171009** "Salad dressing, mayonnaise, regular": 680 / 0.96 / 0.57 / 74.85 | 171010 "mayonnaise, soybean and safflower oil, with salt": 717 / 1.1 / 2.7 / 79.4; 171418 (cùng số, không muối) | "Bơ" bánh mì thường là sốt trứng-dầu tự làm (tỷ lệ lòng đỏ khác), có nơi dùng bơ thực vật. Chưa biết quán dùng loại nào. | **Giữ PROXY.** Cần xác nhận "bơ" là loại gì. |
| `cooking_oil` | SR **171411** "Oil, soybean, salad or cooking": 884 / 0 / 0 / 100 | 171015 "Oil, palm": 884 / 0 / 0 / 100; 172370 "Oil, vegetable, soybean, refined": 884 / 0 / 0 / 100; 167737 "Oil, corn, peanut, and olive": 884 / 0 / 0 / 100 | Các dầu ăn thông dụng trong SR (đậu nành, cọ, canola, hỗn hợp) đều 884 kcal / 100 g fat; vài bản ghi dầu công nghiệp ghi 900 kcal (lệch < 2%). Loại dầu chủ yếu đổi thành phần acid béo, gần như không đổi kcal/P/C/F. Rủi ro thật là **lượng dầu thấm**, phải cân. | **Có thể chuyển CLOSE + note** (đề xuất của Claude). Chờ bạn duyệt. |
| `tapioca_starch` | SR **169717** "Tapioca, pearl, dry": 358 / 0.19 / 88.69 / 0.02 | SR không có "tapioca starch"; 169698 "Cornstarch": 381 / 0.26 / 91.27 / 0.05 (khác cây) | Bột năng và trân châu khô đều là tinh bột sắn. Chính USDA dùng 169717 làm nguyên liệu bột năng trong công thức FNDDS "Rice paper" (FDC 2708166: tapioca 5 g + bột gạo 85 g). | **Có thể chuyển CLOSE + note** (đề xuất). Chờ bạn duyệt. |
| `vinegar` | SR **172237** "Vinegar, distilled": 18 / 0 / 0.04 / 0 | 173469 "Vinegar, cider": 21 / 0 / 0.93 / 0; FNDDS 2709351 "Vinegar": 21 / 0 / 0.93 / 0; không có giấm gạo | Không có bản ghi giấm gạo. Năng lượng rất thấp, ảnh hưởng dưới 1 kcal mỗi suất. | **Giữ PROXY** hoặc CLOSE + note. Tác động rất nhỏ, cần bạn quyết. |

**Hệ quả nếu bạn duyệt 3 đề xuất CLOSE** (`cooking_oil`, `tapioca_starch`, `vinegar`) và note `soy_sauce`:
- `bot_chien` sẽ chỉ còn chờ nhóm cân công thức. Đây là món gần `recipe_derived` nhất.
- Các món khác vẫn bị chặn bởi `beef_broth`, `baguette_vn`/`liver_pate`/`mayonnaise`/`cha_lua` hoặc `perilla_raw`.

## 5. Kiểm thử

**`tests/test_nutrition_engine.py` (32 test):**
- tra nguyên liệu `exact`/`close`/`close` thiếu note/proxy/unmapped/không tồn tại/nguồn không license;
- công thức đủ dữ liệu: vector tính tay; số thật FDC;
- công thức chưa cân;
- công thức có PROXY, UNMAPPED, `close` thiếu note, nguồn không license;
- món không tồn tại;
- FNDDS chỉ là `reference_proxy` (mặc định không có số, opt-in vẫn không thành số chính thức, ghi `exact` cũng không);
- validator từ chối số trên món không `recipe_derived`;
- `None` lan truyền, không âm;
- `scale`/`per_100g_of`, khẩu phần gram / M / S / L / số đơn vị;
- dataset thật: không món nào có số;
- `catalog.py` không import engine.

**Gram và số liệu giả chỉ nằm trong test,** không bao giờ vào `data/nutrition/`.

**Test cô lập sẵn có:**
- `test_nutrition_foundation.py` quét mọi file trong package (gồm `engine.py`), cấm import ultralytics/torch/`app.core.*`/`app.api`, và cấm app runtime import `app.nutrition`;
- `test_catalog_does_not_use_the_dataset_yet` nay cho phép riêng `engine.py` đọc dataset.

**Kiểm thử ngược (mutation):** 4 đột biến của engine đều bị test bắt:
- bỏ cổng readiness;
- coi `None` là 0;
- luôn gắn số tham chiếu;
- lộ số từ nguồn không license.

**Kết quả local (Python 3.9.6):**
- `tests` **134 OK**, gồm golden `/predict-food` với `best.pt` thật;
- `evaluation/tests` **36 OK**;
- 3 file gốc **24 OK**.

## 6. Việc tiếp theo (cần duyệt riêng)

- **N2b:** API `/nutrition/analyze|recalculate|dishes` trên Modal app riêng (Q140, Q153). Cần quyết định cách nối `DishNutrition` vào `NutritionLookupResult`/catalog mà không để proxy thành `available`.
- **Dữ liệu:** Q152 (note), Q154 (proxy), Q148/Q149 (cân và hao hụt), Q150 (chả lụa, tía tô), Q145 (bảng Việt Nam), Q151 (license dữ liệu nhóm tự cân; nguồn `team_weighed_recipes` hiện `unverified`).
