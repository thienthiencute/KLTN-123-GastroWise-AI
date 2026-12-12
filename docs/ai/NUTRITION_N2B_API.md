# AI Nutrition N2b: Nutrition API

- **Ngày:** 2026-12-13.
- **Nhánh:** `feat/ai-nutrition-n2b-api`, tạo từ AI `main` `584cc39` (merge của PR #10, có commit N2a `82ee8ea`).
- **Phạm vi:** HTTP API trên engine N2a, chạy trong **app FastAPI riêng** `nutrition_main.py` và **Modal app riêng** `gastrowise-ai-nutrition` (`modal_nutrition_app.py`).
  - `main.py`, `modal_app.py`, `/predict-food`, YOLO, `best.pt`, catalog nhận diện: **không đổi**.
  - `app/nutrition/engine.py`, `dataset.py`, `catalog.py`, `data/nutrition/`: **không đổi**.
  - Không đụng BE/FE/Admin/Mobile. **Chưa deploy Modal.**
- **Không có endpoint ảnh** (`/nutrition/analyze` nhận ảnh, `/recalculate`): ngoài phạm vi task này, chờ Q153.

## 1. Kiến trúc

| File | Vai trò |
|---|---|
| `app/nutrition/service.py` | Chính sách công bố: cổng provenance công thức (Q156), ẩn số của nguyên liệu không đủ điều kiện, số tham chiếu chỉ khi yêu cầu, model request/response. Không có công thức tính riêng: mọi số đến từ engine N2a. |
| `app/nutrition/router.py` | Route `/nutrition/*`, bắt buộc `X-Internal-AI-Key` (dùng chung `app.core.auth.verify_internal_ai_key`). Chỉ xử lý input/output HTTP. |
| `nutrition_main.py` | App FastAPI riêng: health `/` + router. Không nạp MongoDB, YOLO, torch, pandas. Lỗi 422 không trả lại input thô (xem mục 6). |
| `modal_nutrition_app.py` | Modal app `gastrowise-ai-nutrition`: image `debian_slim` + `requirements-nutrition.txt`, chỉ copy `app/`, `data/nutrition/`, `nutrition_main.py` (không copy `best.pt`). Secret riêng `gastrowise-ai-nutrition-secrets` chỉ cần `INTERNAL_AI_KEY` (không có thông tin MongoDB). `memory=512`, `scaledown_window=60`. |
| `requirements-nutrition.txt` | Tập con của `requirements.txt`, **cùng phiên bản** (fastapi, starlette, opentelemetry-api, pydantic). Không thêm dependency. Test chặn lệch phiên bản. |

## 2. Quy tắc công bố (thêm trên engine N2a)

1. **Cổng provenance công thức (Q156).**
   - `dish_readiness()` của N1/N2a chỉ kiểm license của **nguồn số dinh dưỡng** và **mức khớp** nguyên liệu, không kiểm nguồn gốc **gram** công thức.
   - API chỉ công bố `recipe_derived` khi nguồn `team_weighed_recipes` trong `data/nutrition/sources.json` (do server quản lý) là `verified` **và** `usable_for_values`.
   - Hiện nguồn này `unverified` → **mọi món đều bị chặn**. Món mà engine tính được `recipe_derived` sẽ bị hạ xuống `reference_proxy` (nếu có tham chiếu cấp món) hoặc `no_data`, bỏ hết số chính thức, thêm blocker `recipe provenance: ...`.
   - Thiếu bản ghi nguồn cũng chặn (fail closed).
   - **API không nhận công thức, gram hay cờ license từ client.** Body có trường lạ → 422; query lạ bị bỏ qua và không ảnh hưởng kết quả.
2. **Nguyên liệu:** `ingredient.per_100g` chỉ có số khi `official=true` (nguồn có license **và** `exact` hoặc `close` có note). `proxy`, `unmapped`, `close` thiếu note, nguồn không license → mọi chỉ số `null`, kèm nguồn, FDC ID, `match_quality`, `match_note`, `blockers`.
   - Engine `lookup_ingredient()` vẫn giữ số proxy có license ở nội bộ; API không lộ ra.
3. **Tham chiếu cấp món (FNDDS, công thức Mỹ):** chỉ có số khi `include_reference_values=true`, nằm trong `nutrition.references[].per_100g` (không bao giờ trong `per_100g`/`per_serving`), kèm `reference_values_included=true` và `reference_notice`. Món vẫn là `reference_proxy`, `official=false`.
4. Không dùng nhãn `available`. `null` là chưa biết, không bao giờ là 0.
5. `official` = `data_quality == recipe_derived` (validator chặn mọi trường hợp lệch).

## 3. Endpoints

Mọi route cần header `X-Internal-AI-Key` (thiếu → 401, sai → 403). Health `/` không cần.

| Method | Path | Mô tả |
|---|---|---|
| GET | `/` | Health: số món, số nguyên liệu, `recipe_provenance_verified`. |
| GET | `/nutrition/dishes` | Danh sách món: `dish_key`, `model_class` (lớp `best.pt`), tên, `data_quality`, `official`, `blockers`; và `recipe_provenance_blockers`. |
| GET | `/nutrition/dishes/{dish_key}?include_reference_values=false` | Phân tích một món (`DishResponse`). Món lạ → 404; key sai dạng → 422. |
| POST | `/nutrition/dishes/{dish_key}/portion` | Dinh dưỡng cho khẩu phần (`PortionResponse`). |
| GET | `/nutrition/ingredients/{ingredient_id}` | Tra một nguyên liệu (`IngredientResponse`). Lạ → 404; id sai dạng → 422. |

`dish_key`, `ingredient_id`: `^[a-z0-9_]{1,64}$`, khớp đúng id (không tra mờ).

### 3.1 `DishResponse`

```json
{
  "nutrition": {
    "dish_key": "pho_bo",
    "found": true,
    "data_quality": "reference_proxy",
    "blockers": [
      "team recipe not weighed",
      "ingredient beef_broth: proxy match (a different food), not eligible for recipe_derived",
      "ingredient chili_red_raw: close match without match_note",
      "recipe provenance: source team_weighed_recipes (team recipe grams) has no verified origin and license yet (Q151/Q156)"
    ],
    "per_100g": null, "recipe_grams": null, "serving_grams": null, "per_serving": null,
    "contributions": [],
    "match_notes": {"banh_pho_cooked": "..."},
    "references": [{
      "source": {"source_id": "usda_fdc_fndds_2021_2023", "license": "CC0-1.0", "food_id": "2707124",
                 "food_code": "28310330", "description": "Soup, pho, with meat", "verification": "verified", "...": "..."},
      "match_quality": "proxy",
      "match_note": "FNDDS 'Soup, pho, with meat' (công thức Mỹ ...)",
      "per_100g": {"energy_kcal": 77.0, "protein_g": 5.81, "carbs_g": 5.6, "fat_g": 3.33},
      "portions": {"1 cup": 245.0}
    }],
    "recipe": {"status": "pending_weighing", "measured_by": null, "measured_on": null},
    "assumptions": []
  },
  "official": false,
  "reference_values_included": true,
  "reference_notice": "Reference data only, not official nutrition for this dish: ..."
}
```
(Ví dụ trên là `GET /nutrition/dishes/pho_bo?include_reference_values=true` trên dataset thật. Không có `include_reference_values` thì `references[].per_100g = null`, `portions = {}`, `reference_notice = null`.)

Khi một món đạt `recipe_derived` (chỉ có trong test fixture hiện nay): `per_100g`, `recipe_grams`, `serving_grams`, `per_serving`, `contributions[]` (mỗi dòng: `ingredient_id`, `grams`, `match_quality`, `match_note`, `source` có FDC ID, `nutrients`), `assumptions` (không áp hệ số hao hụt, Q149), `blockers = []`, `official = true`.

### 3.2 Khẩu phần: `PortionRequest` → `PortionResponse`

| `unit` | Trường bắt buộc | Kết quả với món `recipe_derived` |
|---|---|---|
| `grams` | `amount` (0 < g ≤ 5000), không có `size` | Số theo gram, `portion_source = user_confirmed`. |
| `size` | `size` ∈ `S`/`M`/`L`, không có `amount` | `M` = `serving_grams` đã cân (`default_portion`). `S`/`L` → `nutrients = null` + `reason` (chưa có gram cân). |
| `count` | `amount` nguyên 1–50, không có `size` | Luôn `nutrients = null` + `reason` (chưa có gram mỗi đơn vị). |

Món không phải `recipe_derived` → 200, `portion.nutrients = null`, `reason = "dish is <label>: no official numbers"`, kèm `blockers`.

```json
POST /nutrition/dishes/pho_bo/portion   {"unit": "grams", "amount": 350}
→ {"dish_key": "pho_bo", "data_quality": "reference_proxy", "official": false,
   "portion": {"unit": "grams", "amount": 350.0, "grams": null, "nutrients": null,
               "reason": "dish is reference_proxy: no official numbers", "...": "..."},
   "blockers": ["team recipe not weighed", "..."]}
```

### 3.3 `IngredientResponse`

```json
GET /nutrition/ingredients/onion_raw
→ {"official": true,
   "ingredient": {"ingredient_id": "onion_raw", "found": true, "name_vi": "Hành tây", "state": "raw",
     "match_quality": "exact", "match_note": null,
     "source": {"source_id": "usda_fdc_sr_legacy_2018_04", "license": "CC0-1.0", "food_id": "170000", "...": "..."},
     "per_100g": {"energy_kcal": 40.0, "protein_g": 1.1, "carbs_g": 9.34, "fat_g": 0.1},
     "eligible_for_recipe": true, "blockers": []}}

GET /nutrition/ingredients/cooking_oil
→ {"official": false, "ingredient": {"match_quality": "proxy", "match_note": "Dầu ăn Việt Nam ...",
     "source": {"food_id": "171411", "...": "..."},
     "per_100g": {"energy_kcal": null, "protein_g": null, "carbs_g": null, "fat_g": null},
     "eligible_for_recipe": false,
     "blockers": ["ingredient cooking_oil: proxy match (a different food), not eligible for recipe_derived"]}}
```

### 3.4 Lỗi

- 401/403: thiếu/sai key. 404: món/nguyên liệu không có. 422: input sai, dạng `{"detail": [{"type", "loc", "msg"}]}` (không trả lại input).

## 4. Kết quả trên dataset hiện tại

| Món | `data_quality` | `official` |
|---|---|---|
| `pho_bo`, `goi_cuon` | `reference_proxy` (FNDDS, chỉ hiện số khi yêu cầu) | false |
| `banh_mi_thit`, `bun_thit_nuong`, `bot_chien` | `no_data` | false |

Mọi món có thêm blocker provenance (Q156). Không có số chính thức nào.

## 5. Chạy local

```bash
cd <worktree AI>
export INTERNAL_AI_KEY=<key local bất kỳ>
python nutrition_main.py          # http://127.0.0.1:5001, docs: /docs
curl -H "X-Internal-AI-Key: $INTERNAL_AI_KEY" http://127.0.0.1:5001/nutrition/dishes
```
Không cần MongoDB. **Deploy Modal (chỉ khi được duyệt):** `modal secret create gastrowise-ai-nutrition-secrets INTERNAL_AI_KEY=...` rồi `modal deploy modal_nutrition_app.py`.

## 6. Kiểm thử

**`tests/test_nutrition_api.py` (37 test):**
- nguyên liệu: `exact` (số, nguồn, FDC ID), không tồn tại (404), id sai dạng (422), proxy, unmapped, `close` thiếu note, nguồn không license (không số);
- dataset thật: 5 món, không món nào `official`; thiếu gram; món lạ 404; FNDDS ẩn mặc định, chỉ có khi yêu cầu và tách khỏi trường chính thức; món không có tham chiếu; khẩu phần của món không chính thức; không có `"available"`;
- fixture (chỉ trong test): công thức đủ điều kiện + nguồn công thức `verified` → `recipe_derived` với số tính tay; công thức chưa xác minh provenance → `no_data`/`reference_proxy`; thiếu bản ghi nguồn → chặn; client gửi cờ license/công thức → 422 hoặc bị bỏ qua; PROXY, UNMAPPED, `close` thiếu note, nguồn không license → chặn; thiếu một chỉ số → `null` (không phải 0); khẩu phần gram, M, S/L, số đơn vị;
- validation: 15 body sai, NaN/Infinity/JSON hỏng → 422, query sai → 422; auth 401/403 trên mọi route; health; startup nạp dataset thật;
- cô lập: `main.app` không có `/nutrition`; app nutrition chỉ có 5 route; import `nutrition_main` không nạp `main`, torch, ultralytics, pymongo, pandas, cv2, `vision_service`, `nutrition_data`, `app.db.mongo`; pin `requirements-nutrition.txt` trùng `requirements.txt`; hai Modal app tách biệt, app nutrition không copy thư mục gốc hay `*.pt`.

`tests/test_nutrition_dataset.py`: `test_catalog_does_not_use_the_dataset_yet` nay cho phép `service.py` và `router.py` (ngoài `dataset.py`, `engine.py`) đọc dataset; `catalog.py` và các file khác vẫn bị cấm.

**Mutation:** 6 đột biến của `service.py` đều bị test bắt: bỏ cổng provenance; để lộ số nguyên liệu proxy; luôn gắn số tham chiếu; nhận trường lạ từ client; hạ cấp luôn thành `no_data`; nhận số đơn vị lẻ.

**Lỗi phát hiện khi test:** handler 422 mặc định của FastAPI trả lại input; với `NaN`/`Infinity` thì không encode được JSON → 500. App nutrition có handler riêng (không trả input). **`main.py` cũng bị** (`POST /recommend` body `{"query": NaN}` → 500); không sửa trong task này vì thuộc nghiệp vụ A.

## 7. Chưa làm / giới hạn

- Endpoint ảnh (nhận diện → `model_class` → `dish_key`), nhiều ảnh, đo p50/p95/RAM: chờ Q153.
- Chưa deploy Modal; secret `gastrowise-ai-nutrition-secrets` chưa tạo.
- `EMPTY_CATALOG`/`NutritionLookupResult` không dùng cho API (Q155): API trả thẳng `DishNutrition`. Nếu sau này cần catalog chính thức, chỉ món `official=true` mới được đưa vào.
- Cổng provenance đang ở mức **nguồn** (`team_weighed_recipes` cho mọi công thức). Ghi chú trong `sources.json` nói nguồn này sẽ được xác minh **theo từng công thức**; muốn vậy cần thêm trường provenance cho từng công thức trong dataset (thay đổi schema N1, cần duyệt riêng).
- Dữ liệu: Q152, Q154 (mapping/note), Q148/Q149 (cân, hao hụt), Q150, Q145, Q151.
