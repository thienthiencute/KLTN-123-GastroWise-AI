"""
Unit tests for the offline detector benchmark (evaluation/vision).

No model, no network: metrics on synthetic boxes, label parsing, adapters
driven by fake modules. RF-DETR is never imported for real.
"""

import tempfile
import types
import unittest
from pathlib import Path

from PIL import Image

from evaluation.vision.benchmark_detectors import run_benchmark
from evaluation.vision.detection_metrics import (
    Box,
    ImageRecord,
    average_precision,
    business_a_top1,
    evaluate,
    parse_yolo_label_file,
    percentile,
)
from evaluation.vision.detectors import AdapterUnavailable, DetectorAdapter, RfDetrAdapter

NAMES = ["Banh-Mi", "Pho"]


def _rec(image_id, gt, preds):
    return ImageRecord(image_id=image_id, ground_truth=list(gt), predictions=list(preds))


class TestDetectionMetrics(unittest.TestCase):
    def test_perfect_predictions(self):
        recs = [
            _rec("a", [Box("Pho", (0, 0, 10, 10))], [Box("Pho", (0, 0, 10, 10), 0.9)]),
            _rec("b", [Box("Banh-Mi", (5, 5, 20, 20))], [Box("Banh-Mi", (5, 5, 20, 20), 0.8)]),
        ]
        result = evaluate(recs, NAMES)
        self.assertAlmostEqual(result["map50"], 1.0)
        self.assertAlmostEqual(result["map50_95"], 1.0)

    def test_no_predictions_scores_zero(self):
        recs = [_rec("a", [Box("Pho", (0, 0, 10, 10))], [])]
        self.assertEqual(average_precision(recs, "Pho", 0.5), 0.0)

    def test_class_without_ground_truth_is_excluded(self):
        recs = [_rec("a", [Box("Pho", (0, 0, 10, 10))], [Box("Pho", (0, 0, 10, 10), 0.9)])]
        result = evaluate(recs, NAMES)
        self.assertIsNone(result["per_class"]["Banh-Mi"]["ap50"])
        self.assertAlmostEqual(result["map50"], 1.0)

    def test_wrong_class_is_false_positive(self):
        recs = [_rec("a", [Box("Pho", (0, 0, 10, 10))], [Box("Banh-Mi", (0, 0, 10, 10), 0.9)])]
        self.assertEqual(average_precision(recs, "Pho", 0.5), 0.0)

    def test_confident_false_positive_lowers_ap(self):
        recs = [
            _rec("a", [Box("Pho", (0, 0, 10, 10))], [Box("Pho", (0, 0, 10, 10), 0.6)]),
            _rec("b", [], [Box("Pho", (0, 0, 10, 10), 0.9)]),
        ]
        ap = average_precision(recs, "Pho", 0.5)
        self.assertAlmostEqual(ap, 0.5)

    def test_iou_dependent_ap50_95(self):
        # IoU = 0.62 -> TP at 0.50, 0.55, 0.60 only -> mAP50-95 = 3/10.
        recs = [_rec("a", [Box("Pho", (0, 0, 10, 10))], [Box("Pho", (0, 0, 10, 6.2), 0.9)])]
        result = evaluate(recs, ["Pho"])
        self.assertAlmostEqual(result["map50"], 1.0)
        self.assertAlmostEqual(result["map50_95"], 0.3)

    def test_duplicate_prediction_counts_once(self):
        recs = [_rec("a", [Box("Pho", (0, 0, 10, 10))],
                     [Box("Pho", (0, 0, 10, 10), 0.9), Box("Pho", (0, 0, 10, 10), 0.8)])]
        # One TP then one FP after full recall: AP stays 1.0 (COCO convention).
        self.assertAlmostEqual(average_precision(recs, "Pho", 0.5), 1.0)

    def test_ultralytics_style_perfect_scores_0995(self):
        recs = [_rec("a", [Box("Pho", (0, 0, 10, 10))], [Box("Pho", (0, 0, 10, 10), 0.9)])]
        result = evaluate(recs, ["Pho"], style="ultralytics")
        self.assertAlmostEqual(result["map50"], 0.995)

    def test_styles_differ_in_interpolation(self):
        # One of two GTs found (recall 0.5, precision 1.0), plus a later FP.
        gts = [Box("Pho", (0, 0, 10, 10)), Box("Pho", (100, 100, 110, 110))]
        preds = [Box("Pho", (0, 0, 10, 5.5), 0.9), Box("Pho", (0, 0, 10, 10), 0.8)]
        recs = [_rec("a", gts, preds)]
        # COCO step: 51 of 101 recall points reach precision 1.
        self.assertAlmostEqual(average_precision(recs, "Pho", 0.5, style="coco"), 51 / 101)
        # Ultralytics trapezoid: 0.49 + 0.0075 + 0.125.
        self.assertAlmostEqual(average_precision(recs, "Pho", 0.5, style="ultralytics"), 0.6225)
        with self.assertRaises(ValueError):
            average_precision(recs, "Pho", 0.5, style="other")

    def test_business_a_top1(self):
        recs = [
            _rec("ok", [Box("Pho", (0, 0, 1, 1))], [Box("Pho", (0, 0, 1, 1), 0.9)]),
            _rec("wrong", [Box("Pho", (0, 0, 1, 1))], [Box("Banh-Mi", (0, 0, 1, 1), 0.8)]),
            _rec("low", [Box("Pho", (0, 0, 1, 1))], [Box("Pho", (0, 0, 1, 1), 0.44)]),
            _rec("none", [Box("Pho", (0, 0, 1, 1))], []),
            _rec("background", [], [Box("Pho", (0, 0, 1, 1), 0.9)]),
        ]
        result = business_a_top1(recs, threshold=0.45)
        self.assertEqual((result["images"], result["correct"], result["wrong"], result["rejected"]),
                         (4, 1, 1, 2))
        self.assertAlmostEqual(result["accuracy"], 0.25)

    def test_percentile(self):
        self.assertIsNone(percentile([], 50))
        self.assertEqual(percentile([3, 1, 2], 50), 2)
        self.assertAlmostEqual(percentile([0, 10], 95), 9.5)


class TestYoloLabels(unittest.TestCase):
    def test_parse_normalized_boxes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.txt"
            path.write_text("1 0.5 0.5 0.5 0.25\n\n0 0.25 0.25 0.5 0.5\n", encoding="utf-8")
            boxes = parse_yolo_label_file(path, width=200, height=100, class_names=NAMES)
        self.assertEqual(boxes[0], Box("Pho", (50.0, 37.5, 150.0, 62.5)))
        self.assertEqual(boxes[1], Box("Banh-Mi", (0.0, 0.0, 100.0, 50.0)))

    def test_missing_file_means_background(self):
        self.assertEqual(parse_yolo_label_file(Path("/nonexistent/x.txt"), 10, 10, NAMES), [])

    def test_invalid_lines_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.txt"
            path.write_text("7 0.5 0.5 0.1 0.1\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                parse_yolo_label_file(path, 10, 10, NAMES)
            path.write_text("0 0.5 0.5\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                parse_yolo_label_file(path, 10, 10, NAMES)


class _FakeDetections:
    def __init__(self, xyxy, confidence, class_id):
        self.xyxy = xyxy
        self.confidence = confidence
        self.class_id = class_id


class TestRfDetrAdapter(unittest.TestCase):
    def test_missing_package_reports_unavailable(self):
        def importer(name):
            raise ImportError(name)

        adapter = RfDetrAdapter("w.pth", NAMES, importer=importer)
        with self.assertRaises(AdapterUnavailable):
            adapter.load()

    def test_unknown_variant_reports_unavailable(self):
        adapter = RfDetrAdapter("w.pth", NAMES, variant="Nope",
                                importer=lambda name: types.SimpleNamespace())
        with self.assertRaises(AdapterUnavailable):
            adapter.load()

    def test_predict_maps_ids_with_offset_and_drops_out_of_range(self):
        captured = {}

        class FakeModel:
            def __init__(self, pretrain_weights):
                captured["weights"] = pretrain_weights

            def predict(self, image, threshold):
                captured["threshold"] = threshold
                return _FakeDetections(
                    xyxy=[[1, 2, 3, 4], [5, 6, 7, 8], [0, 0, 1, 1]],
                    confidence=[0.9, 0.4, 0.3],
                    class_id=[2, 1, 0],
                )

        module = types.SimpleNamespace(RFDETRBase=FakeModel)
        adapter = RfDetrAdapter("w.pth", NAMES, class_id_offset=1, threshold=0.01,
                                importer=lambda name: module)
        adapter.load()
        boxes = adapter.predict(Image.new("RGB", (8, 8)))
        self.assertEqual(captured, {"weights": "w.pth", "threshold": 0.01})
        self.assertEqual(boxes, [Box("Pho", (1.0, 2.0, 3.0, 4.0), 0.9),
                                 Box("Banh-Mi", (5.0, 6.0, 7.0, 8.0), 0.4)])

    def test_predict_before_load_fails(self):
        with self.assertRaises(RuntimeError):
            RfDetrAdapter("w.pth", NAMES).predict(Image.new("RGB", (8, 8)))


class _EchoAdapter(DetectorAdapter):
    """Predicts exactly the ground truth read from a side table."""

    name = "echo"

    def __init__(self, answers):
        self.answers = answers
        self.loaded = False
        self.calls = 0

    def load(self):
        self.loaded = True

    def predict(self, image):
        self.calls += 1
        return self.answers[(image.width, image.height)]


class TestRunBenchmark(unittest.TestCase):
    def test_end_to_end_on_tiny_dataset(self):
        with tempfile.TemporaryDirectory() as tmp:
            images = Path(tmp) / "test" / "images"
            labels = Path(tmp) / "test" / "labels"
            images.mkdir(parents=True)
            labels.mkdir(parents=True)
            Image.new("RGB", (100, 100)).save(images / "a.jpg")
            Image.new("RGB", (200, 100)).save(images / "b.png")
            (labels / "a.txt").write_text("1 0.5 0.5 0.2 0.2\n", encoding="utf-8")
            (labels / "b.txt").write_text("0 0.5 0.5 0.5 0.5\n", encoding="utf-8")
            adapter = _EchoAdapter({
                (100, 100): [Box("Pho", (40, 40, 60, 60), 0.9)],
                (200, 100): [Box("Banh-Mi", (50, 25, 150, 75), 0.7)],
            })
            report = run_benchmark(adapter, images, labels, NAMES, warmup=1)
            before = sorted(p.name for p in Path(tmp).rglob("*"))
        self.assertTrue(adapter.loaded)
        self.assertEqual(adapter.calls, 3)  # 1 warmup + 2 measured
        self.assertEqual(report["images"], 2)
        self.assertAlmostEqual(report["map50"], 1.0)
        self.assertAlmostEqual(report["map50_95"], 1.0)
        self.assertEqual(report["business_a_top1"]["correct"], 2)
        self.assertIsNotNone(report["latency_ms"]["p50"])
        self.assertGreater(report["peak_rss_mb"]["after_run"], 0)
        self.assertNotIn("labels.cache", " ".join(before))


if __name__ == "__main__":
    unittest.main()
