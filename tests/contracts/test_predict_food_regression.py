"""
Regression tests for business A: Image-based Food Recommendation.

Flow protected here:
    client photo -> Core `POST /restaurants/search-by-image`
                 -> AI `POST /predict-food` (this service)
                 -> Core searches restaurants by `food_name`.

Core reads `food_name`, `confidence`, `is_confident`, `message` and passes
`nutrition` through unchanged (User FE `/ai-nutri` still renders it).

These tests PIN the current behaviour of `/predict-food`, including parts that
are known to be weak (hand-written nutrition, the 450 kcal default for unknown
dishes, HTTP 500 on unreadable images). They exist so that AI Nutrition work
(package `app.nutrition`) cannot silently change business A. Any intentional
change to `/predict-food` must update these tests in its own reviewed PR.

Two layers:
1. Mocked YOLO model: deterministic contract checks (no torch needed).
2. Golden images with the real `best.pt`: end-to-end check that the deployed
   model + CLAHE pipeline still returns the same dish for fixed test images.
   Skipped when ultralytics or `best.pt` is unavailable.

Regenerate the golden fixture (only after a reviewed model change):
    REGENERATE_PREDICT_FOOD_GOLDEN=1 python -m unittest \
        tests.contracts.test_predict_food_regression.TestPredictFoodGolden
"""

import importlib.util
import io
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

# ultralytics patches PIL.Image.open and may pip-install pi-heif when it sees an
# unreadable image (see test_unreadable_image_currently_returns_500). Never let
# a test run install packages. Must be set before ultralytics is imported.
os.environ.setdefault("YOLO_AUTOINSTALL", "False")

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

import main  # noqa: E402

TEST_AI_KEY = "test_predict_food_regression_key_32c"
HEADERS = {"X-Internal-AI-Key": TEST_AI_KEY}
REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_PATH = Path(__file__).resolve().parent / "fixtures" / "predict_food_golden.json"
CONFIDENCE_TOLERANCE = 0.05

RESPONSE_KEYS = {
    "food_name",
    "original_name",
    "confidence",
    "is_confident",
    "detections",
    "nutrition",
    "message",
}
DETECTION_KEYS = {"food_name", "vietnamese_name", "confidence", "bbox", "nutrition"}
NUTRITION_KEYS = {"calories", "protein_g", "carbs_g", "fat_g", "serving_desc"}

SUCCESS_MESSAGE = "Nhận diện món ăn thành công"
LOW_CONFIDENCE_MESSAGE = (
    "Hình ảnh chưa đủ rõ nét hoặc món ăn nằm ngoài danh mục nhận diện hiện tại. "
    "Vui lòng chụp gần hơn hoặc chọn góc đủ sáng."
)

# Current output for each class of best.pt (names from data.yaml), pinned as-is.
# Values come from app/core/nutrition_data.py and are UNVERIFIED (no source);
# see docs/ai/NUTRITION_DATA_AUDIT.md. Pinned only to protect business A.
CLASS_EXPECTATIONS = {
    "Banh-Mi": (
        "Bánh Mì",
        {"calories": 385, "protein_g": 12.5, "carbs_g": 55.0, "fat_g": 14.0,
         "serving_desc": "1 ổ bánh mì kẹp thịt chả"},
    ),
    "Bot Chien": (
        "Bot Chien",
        {"calories": 480, "protein_g": 11.0, "carbs_g": 52.0, "fat_g": 24.0,
         "serving_desc": "1 đĩa bột chiên 2 trứng"},
    ),
    "Bun": (
        "Bun",
        {"calories": 440, "protein_g": 22.0, "carbs_g": 58.0, "fat_g": 12.0,
         "serving_desc": "1 tô bún nước"},
    ),
    "Goi-Cuon": (
        "Gỏi Cuốn",
        {"calories": 180, "protein_g": 9.0, "carbs_g": 28.0, "fat_g": 2.5,
         "serving_desc": "3 cuốn tôm thịt chấm tương"},
    ),
    "Pho": (
        "Phở",
        {"calories": 460, "protein_g": 24.0, "carbs_g": 62.0, "fat_g": 11.5,
         "serving_desc": "1 tô phở bò tái chín"},
    ),
}


def _png_bytes(size=(32, 32), color=(200, 120, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class _FakeXyxy:
    def __init__(self, coords):
        self._coords = coords

    def tolist(self):
        return list(self._coords)


class _FakeBox:
    def __init__(self, cls_id, conf, coords=(10.04, 20.06, 110.0, 220.55)):
        self.cls = cls_id
        self.conf = conf
        self.xyxy = [_FakeXyxy(coords)]


class _FakeResult:
    def __init__(self, names, boxes):
        self.names = names
        self.boxes = boxes


class _FakeModel:
    """Mimics the subset of the ultralytics API used by vision_service."""

    def __init__(self, names, boxes):
        self._result = _FakeResult(names, boxes)
        self.calls = []

    def __call__(self, image, conf=None):
        self.calls.append({"conf": conf, "mode": getattr(image, "mode", None)})
        return [self._result]


BEST_PT_NAMES = {0: "Banh-Mi", 1: "Bot Chien", 2: "Bun", 3: "Goi-Cuon", 4: "Pho"}


class TestPredictFoodContractMocked(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app, raise_server_exceptions=False)

    def _post(self, model, body=None, filename="dish.png", content_type="image/png"):
        body = _png_bytes() if body is None else body
        with patch.dict(os.environ, {"INTERNAL_AI_KEY": TEST_AI_KEY}), \
             patch("app.core.vision_service.get_yolo_model", return_value=model):
            return self.client.post(
                "/predict-food",
                files={"file": (filename, body, content_type)},
                headers=HEADERS,
            )

    def test_requires_internal_key(self):
        with patch.dict(os.environ, {"INTERNAL_AI_KEY": TEST_AI_KEY}):
            resp = self.client.post(
                "/predict-food",
                files={"file": ("dish.png", _png_bytes(), "image/png")},
            )
        self.assertIn(resp.status_code, (401, 403))

    def test_confident_detection_response_shape_and_values(self):
        model = _FakeModel(BEST_PT_NAMES, [_FakeBox(4, 0.9123456)])
        resp = self._post(model)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(set(body), RESPONSE_KEYS)
        self.assertEqual(body["food_name"], "Phở")
        self.assertEqual(body["original_name"], "Phở")
        self.assertEqual(body["confidence"], 0.9123)
        self.assertTrue(body["is_confident"])
        self.assertEqual(body["message"], SUCCESS_MESSAGE)
        self.assertEqual(body["nutrition"], CLASS_EXPECTATIONS["Pho"][1])

        self.assertEqual(len(body["detections"]), 1)
        det = body["detections"][0]
        self.assertEqual(set(det), DETECTION_KEYS)
        self.assertEqual(det["food_name"], "Phở")
        self.assertEqual(det["vietnamese_name"], "Phở")
        self.assertEqual(det["confidence"], 0.9123)
        self.assertEqual(det["bbox"], {"x1": 10.0, "y1": 20.1, "x2": 110.0, "y2": 220.6})
        self.assertEqual(set(det["nutrition"]), NUTRITION_KEYS)

    def test_model_called_once_with_conf_025_on_rgb_clahe_image(self):
        model = _FakeModel(BEST_PT_NAMES, [_FakeBox(0, 0.8)])
        self._post(model)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(model.calls[0]["conf"], 0.25)
        self.assertEqual(model.calls[0]["mode"], "RGB")

    def test_each_best_pt_class_maps_to_current_name_and_nutrition(self):
        for cls_id, raw_name in BEST_PT_NAMES.items():
            with self.subTest(cls=raw_name):
                expected_name, expected_nutrition = CLASS_EXPECTATIONS[raw_name]
                body = self._post(_FakeModel(BEST_PT_NAMES, [_FakeBox(cls_id, 0.8)])).json()
                self.assertEqual(body["food_name"], expected_name)
                self.assertEqual(body["nutrition"], expected_nutrition)
                self.assertEqual(body["detections"][0]["nutrition"], expected_nutrition)

    def test_detections_sorted_by_confidence_and_primary_is_highest(self):
        boxes = [_FakeBox(2, 0.31), _FakeBox(0, 0.88), _FakeBox(3, 0.52)]
        body = self._post(_FakeModel(BEST_PT_NAMES, boxes)).json()
        self.assertEqual(
            [d["food_name"] for d in body["detections"]],
            ["Bánh Mì", "Gỏi Cuốn", "Bun"],
        )
        self.assertEqual([d["confidence"] for d in body["detections"]], [0.88, 0.52, 0.31])
        self.assertEqual(body["food_name"], "Bánh Mì")
        self.assertEqual(body["confidence"], 0.88)
        # Every detection keeps its own (unverified) nutrition block.
        self.assertTrue(all(d["nutrition"] is not None for d in body["detections"]))

    def test_below_threshold_is_not_confident_and_has_no_primary(self):
        body = self._post(_FakeModel(BEST_PT_NAMES, [_FakeBox(4, 0.4499)])).json()
        self.assertIsNone(body["food_name"])
        self.assertIsNone(body["original_name"])
        self.assertIsNone(body["nutrition"])
        self.assertFalse(body["is_confident"])
        self.assertEqual(body["confidence"], 0.4499)
        self.assertEqual(body["message"], LOW_CONFIDENCE_MESSAGE)
        self.assertEqual(len(body["detections"]), 1)

    def test_exactly_threshold_is_confident(self):
        body = self._post(_FakeModel(BEST_PT_NAMES, [_FakeBox(4, 0.45)])).json()
        self.assertTrue(body["is_confident"])
        self.assertEqual(body["food_name"], "Phở")

    def test_no_detection_returns_not_confident_zero(self):
        body = self._post(_FakeModel(BEST_PT_NAMES, [])).json()
        self.assertIsNone(body["food_name"])
        self.assertFalse(body["is_confident"])
        self.assertEqual(body["confidence"], 0.0)
        self.assertEqual(body["detections"], [])
        self.assertEqual(body["message"], LOW_CONFIDENCE_MESSAGE)

    def test_unknown_class_keeps_legacy_450_kcal_default(self):
        """Pins the legacy default. Business B (app.nutrition) must never use it."""
        body = self._post(_FakeModel({0: "Mystery Dish"}, [_FakeBox(0, 0.9)])).json()
        self.assertEqual(body["food_name"], "Mystery Dish")
        self.assertEqual(
            body["nutrition"],
            {"calories": 450, "protein_g": 18.0, "carbs_g": 55.0, "fat_g": 12.0,
             "serving_desc": "1 khẩu phần Mystery Dish"},
        )

    def test_unreadable_image_currently_returns_500(self):
        """Current behaviour (Core maps it to 503). Changing it belongs to the
        separate hardening PR, not to AI Nutrition N0."""
        resp = self._post(_FakeModel(BEST_PT_NAMES, []), body=b"not-an-image",
                          filename="x.jpg", content_type="image/jpeg")
        self.assertEqual(resp.status_code, 500)
        self.assertIn("detail", resp.json())

    def test_model_unavailable_returns_503(self):
        resp = self._post(None)
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["detail"], "Model AI chưa sẵn sàng")

    def test_openapi_route_and_schema_unchanged(self):
        schema = main.app.openapi()
        self.assertIn("/predict-food", schema["paths"])
        self.assertEqual(set(schema["paths"]["/predict-food"]), {"post"})
        props = schema["components"]["schemas"]["VisionPredictResponse"]["properties"]
        self.assertEqual(set(props), RESPONSE_KEYS)
        nutri = schema["components"]["schemas"]["NutritionInfo"]
        self.assertEqual(set(nutri["properties"]), NUTRITION_KEYS)
        self.assertEqual(set(nutri["required"]), NUTRITION_KEYS)

    def test_no_nutrition_routes_exposed(self):
        """N0 must not wire app.nutrition into any HTTP route."""
        paths = main.app.openapi()["paths"]
        self.assertEqual([p for p in paths if "nutrition" in p.lower()], [])


def _real_model_available() -> bool:
    return (
        importlib.util.find_spec("ultralytics") is not None
        and (REPO_ROOT / "best.pt").is_file()
        and GOLDEN_PATH.is_file()
    )


@unittest.skipUnless(_real_model_available(), "ultralytics or best.pt not available")
class TestPredictFoodGolden(unittest.TestCase):
    """End-to-end: real best.pt + CLAHE through the HTTP endpoint."""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app, raise_server_exceptions=False)
        cls.golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        cls._cwd = os.getcwd()
        os.chdir(REPO_ROOT)  # vision_service loads "best.pt" relative to CWD

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls._cwd)

    def _predict(self, rel_path):
        path = REPO_ROOT / rel_path
        with patch.dict(os.environ, {"INTERNAL_AI_KEY": TEST_AI_KEY}):
            return self.client.post(
                "/predict-food",
                files={"file": (path.name, path.read_bytes(), "image/jpeg")},
                headers=HEADERS,
            )

    def test_golden_images_keep_same_prediction(self):
        if os.environ.get("REGENERATE_PREDICT_FOOD_GOLDEN") == "1":
            self._regenerate()
        self.assertGreaterEqual(len(self.golden["cases"]), 10)
        for case in self.golden["cases"]:
            with self.subTest(image=case["image"]):
                resp = self._predict(case["image"])
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertEqual(set(body), RESPONSE_KEYS)
                self.assertEqual(body["food_name"], case["food_name"])
                self.assertEqual(body["original_name"], case["original_name"])
                self.assertTrue(body["is_confident"])
                self.assertEqual(body["message"], SUCCESS_MESSAGE)
                self.assertEqual(body["nutrition"], case["nutrition"])
                self.assertAlmostEqual(body["confidence"], case["confidence"],
                                       delta=CONFIDENCE_TOLERANCE)
                self.assertEqual(body["detections"][0]["food_name"], case["food_name"])

    def _regenerate(self):
        cases = []
        for case in self.golden["cases"]:
            body = self._predict(case["image"]).json()
            cases.append({
                "image": case["image"],
                "ground_truth_class": case["ground_truth_class"],
                "food_name": body["food_name"],
                "original_name": body["original_name"],
                "confidence": body["confidence"],
                "nutrition": body["nutrition"],
            })
        self.golden["cases"] = cases
        GOLDEN_PATH.write_text(
            json.dumps(self.golden, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    unittest.main()
