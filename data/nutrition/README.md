# data/nutrition (AI Nutrition N1)

Dữ liệu chuẩn bị cho AI Nutrition. **Không** được runtime đọc; catalog runtime (`app/nutrition/catalog.py`) vẫn rỗng.

- `sources.json`: nguồn dữ liệu, license, bằng chứng license, SHA-256 bản dump.
- `ingredients.json`: mapping nguyên liệu (tên Việt/Anh, USDA FDC id, mức khớp, giá trị trên 100 g).
- `dishes.json`: 5 món ứng với 5 lớp của `best.pt`: tham chiếu FNDDS (proxy) và công thức nhóm **chưa cân** (gram = `null`).

Quy tắc:
- Không sửa số bằng tay. Mọi số được điền bằng `python -m evaluation.nutrition.fdc_extract --fill` từ bản dump chính thức của FDC (CC0). Kiểm lại bằng `--check`.
- Không thêm số từ nguồn có `usable_for_values = false`.
- Validator: `app/nutrition/dataset.py`. Test: `tests/test_nutrition_dataset.py`.

Chi tiết: `docs/ai/NUTRITION_N1_DATASET.md`.
