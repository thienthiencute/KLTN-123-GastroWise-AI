"""
Unit tests for the AI Nutrition foundation package `app.nutrition` (N0).

Also guards isolation from business A (image-based food recommendation):
the package must not import the legacy nutrition dict or the /predict-food
pipeline, and nothing in the running app may import the package yet.
"""

import ast
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from pydantic import ValidationError

from app.nutrition.catalog import EMPTY_CATALOG, NutritionCatalog, normalize_dish_key
from app.nutrition.detections import (
    filter_by_class_threshold,
    group_countable,
    iou,
    suppress_cross_class_duplicates,
)
from app.nutrition.image_io import (
    MAX_IMAGES_PER_REQUEST,
    ImageInputError,
    load_image,
    validate_batch_size,
)
from app.nutrition.schemas import (
    DataSourceRef,
    DetectedItem,
    NutrientValues,
    NutritionLookupResult,
)
from app.nutrition.sources import (
    NutritionSource,
    NutritionStatus,
    PortionSource,
    VerificationStatus,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = REPO_ROOT / "app" / "nutrition"

FORBIDDEN_IN_PACKAGE = (
    "app.core.nutrition_data",
    "app.core.vision_service",
    "app.api",
    "main",
    "ultralytics",
    "torch",
)


def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _image_bytes(fmt="PNG", size=(40, 20), mode="RGB", color=(10, 200, 30), **save_kwargs):
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


def _verified_ref():
    return DataSourceRef(
        source_id="usda-fdc-test",
        name="USDA FoodData Central (test fixture)",
        license="CC0-1.0",
        verification=VerificationStatus.VERIFIED,
    )


def _item(cls, conf, bbox=(0, 0, 10, 10), image_index=0):
    return DetectedItem(class_name=cls, confidence=conf, bbox=bbox, image_index=image_index)


class TestIsolationFromBusinessA(unittest.TestCase):
    def test_package_does_not_import_legacy_or_business_a_modules(self):
        files = sorted(PACKAGE_DIR.glob("*.py"))
        self.assertGreater(len(files), 0)
        for path in files:
            for name in _imports(path):
                for forbidden in FORBIDDEN_IN_PACKAGE:
                    with self.subTest(file=path.name, name=name, forbidden=forbidden):
                        self.assertFalse(
                            name == forbidden or name.startswith(forbidden + "."),
                            f"{path.name} imports {name}",
                        )

    def test_running_app_does_not_import_package(self):
        sources = [REPO_ROOT / "main.py", REPO_ROOT / "api.py"]
        sources += [p for p in (REPO_ROOT / "app").rglob("*.py") if PACKAGE_DIR not in p.parents]
        for path in sources:
            with self.subTest(file=str(path.relative_to(REPO_ROOT))):
                self.assertFalse(
                    any(n == "app.nutrition" or n.startswith("app.nutrition.")
                        for n in _imports(path)),
                )

    def test_no_portion_source_claims_ai_estimation(self):
        self.assertNotIn("ai_estimated", {p.value for p in PortionSource})


class TestSchemas(unittest.TestCase):
    def test_no_data_has_no_values(self):
        result = NutritionLookupResult.no_data("pho")
        self.assertEqual(result.status, NutritionStatus.NO_DATA)
        self.assertTrue(result.values.is_empty())
        self.assertEqual(result.source, NutritionSource.UNKNOWN)
        self.assertEqual(result.references, [])

    def test_no_data_with_values_is_rejected(self):
        with self.assertRaises(ValidationError):
            NutritionLookupResult(
                dish_key="pho",
                status=NutritionStatus.NO_DATA,
                values=NutrientValues(energy_kcal=450),
            )

    def test_available_requires_values_known_source_and_verified_reference(self):
        values = NutrientValues(energy_kcal=100, protein_g=5)
        with self.assertRaises(ValidationError):
            NutritionLookupResult(dish_key="x", status=NutritionStatus.AVAILABLE,
                                  values=NutrientValues(),
                                  source=NutritionSource.REFERENCED,
                                  references=[_verified_ref()])
        with self.assertRaises(ValidationError):
            NutritionLookupResult(dish_key="x", status=NutritionStatus.AVAILABLE,
                                  values=values, source=NutritionSource.UNKNOWN,
                                  references=[_verified_ref()])
        unverified = DataSourceRef(source_id="legacy", name="legacy dict", license="none",
                                   verification=VerificationStatus.UNVERIFIED)
        with self.assertRaises(ValidationError):
            NutritionLookupResult(dish_key="x", status=NutritionStatus.AVAILABLE,
                                  values=values, source=NutritionSource.REFERENCED,
                                  references=[unverified])
        ok = NutritionLookupResult(dish_key="x", status=NutritionStatus.AVAILABLE,
                                   values=values, source=NutritionSource.REFERENCED,
                                   references=[_verified_ref()])
        self.assertIsNone(ok.values.fat_g)

    def test_negative_nutrients_rejected(self):
        with self.assertRaises(ValidationError):
            NutrientValues(protein_g=-1)

    def test_detected_item_validation(self):
        with self.assertRaises(ValidationError):
            _item("Pho", 1.2)
        with self.assertRaises(ValidationError):
            _item("Pho", 0.5, bbox=(10, 10, 5, 20))
        with self.assertRaises(ValidationError):
            _item("Pho", 0.5, image_index=-1)


class TestCatalog(unittest.TestCase):
    def test_empty_catalog_returns_no_data_for_every_best_pt_class(self):
        self.assertEqual(len(EMPTY_CATALOG), 0)
        for name in ["Banh-Mi", "Bot Chien", "Bun", "Goi-Cuon", "Pho", "unknown dish"]:
            with self.subTest(name=name):
                result = EMPTY_CATALOG.lookup(name)
                self.assertEqual(result.status, NutritionStatus.NO_DATA)
                self.assertIsNone(result.values.energy_kcal)

    def test_exact_lookup_only(self):
        entry = NutritionLookupResult(
            dish_key="Bun Bo Hue", status=NutritionStatus.AVAILABLE,
            values=NutrientValues(energy_kcal=100), source=NutritionSource.RECIPE_DERIVED,
            references=[_verified_ref()],
        )
        catalog = NutritionCatalog([entry])
        self.assertEqual(catalog.lookup("bun-bo_hue").status, NutritionStatus.AVAILABLE)
        # No substring fallback (the legacy dict maps "bun bo" to "bun").
        self.assertEqual(catalog.lookup("bun").status, NutritionStatus.NO_DATA)
        self.assertEqual(catalog.lookup("bun bo").status, NutritionStatus.NO_DATA)

    def test_catalog_rejects_no_data_and_duplicates(self):
        with self.assertRaises(ValueError):
            NutritionCatalog([NutritionLookupResult.no_data("pho")])
        entry = NutritionLookupResult(
            dish_key="pho", status=NutritionStatus.AVAILABLE,
            values=NutrientValues(energy_kcal=1), source=NutritionSource.REFERENCED,
            references=[_verified_ref()],
        )
        with self.assertRaises(ValueError):
            NutritionCatalog([entry, entry])
        with self.assertRaises(ValueError):
            EMPTY_CATALOG.lookup("  ")

    def test_normalize_dish_key(self):
        self.assertEqual(normalize_dish_key("  Goi-Cuon_ "), "goi cuon")


class TestDetections(unittest.TestCase):
    def test_iou(self):
        self.assertAlmostEqual(iou((0, 0, 10, 10), (0, 0, 10, 10)), 1.0)
        self.assertAlmostEqual(iou((0, 0, 10, 10), (20, 20, 30, 30)), 0.0)
        self.assertAlmostEqual(iou((0, 0, 10, 10), (5, 0, 15, 10)), 50 / 150)
        self.assertEqual(iou((0, 0, 0, 0), (0, 0, 0, 0)), 0.0)

    def test_per_class_threshold(self):
        items = [_item("Pho", 0.40), _item("Bun", 0.40), _item("Pho", 0.60)]
        kept = filter_by_class_threshold(items, default_threshold=0.5, per_class={"Bun": 0.35})
        self.assertEqual([(d.class_name, d.confidence) for d in kept],
                         [("Pho", 0.60), ("Bun", 0.40)])
        with self.assertRaises(ValueError):
            filter_by_class_threshold(items, default_threshold=1.5)
        with self.assertRaises(ValueError):
            filter_by_class_threshold(items, 0.5, per_class={"Pho": -0.1})

    def test_cross_class_duplicates_keep_most_confident(self):
        items = [
            _item("Bun", 0.55, bbox=(0, 0, 100, 100)),
            _item("Pho", 0.80, bbox=(2, 2, 100, 100)),
            _item("Goi-Cuon", 0.70, bbox=(200, 200, 260, 240)),
        ]
        kept = suppress_cross_class_duplicates(items, iou_threshold=0.7)
        self.assertEqual([d.class_name for d in kept], ["Pho", "Goi-Cuon"])

    def test_duplicates_in_different_images_are_not_merged(self):
        items = [
            _item("Pho", 0.8, bbox=(0, 0, 100, 100), image_index=0),
            _item("Pho", 0.7, bbox=(0, 0, 100, 100), image_index=1),
        ]
        kept = suppress_cross_class_duplicates(items)
        self.assertEqual([d.image_index for d in kept], [0, 1])

    def test_group_countable_per_image(self):
        items = [
            _item("Goi-Cuon", 0.9, bbox=(0, 0, 10, 10)),
            _item("Goi-Cuon", 0.8, bbox=(20, 0, 30, 10)),
            _item("Goi-Cuon", 0.7, bbox=(0, 0, 10, 10), image_index=1),
            _item("Pho", 0.9, bbox=(50, 50, 90, 90)),
            _item("Pho", 0.6, bbox=(100, 50, 140, 90)),
        ]
        groups = group_countable(items, countable_classes={"Goi-Cuon"})
        summary = [(g["image_index"], g["class_name"], g["count"]) for g in groups]
        self.assertEqual(summary, [(0, "Goi-Cuon", 2), (0, "Pho", 1), (0, "Pho", 1),
                                   (1, "Goi-Cuon", 1)])

    def test_deterministic_order(self):
        items = [_item("B", 0.5), _item("A", 0.5), _item("C", 0.9, image_index=1)]
        first = filter_by_class_threshold(items, 0.0)
        second = filter_by_class_threshold(list(reversed(items)), 0.0)
        self.assertEqual(first, second)


class TestImageIO(unittest.TestCase):
    def test_supported_formats_decode_to_rgb(self):
        for fmt in ("PNG", "JPEG", "WEBP"):
            with self.subTest(fmt=fmt):
                image = load_image(_image_bytes(fmt))
                self.assertEqual(image.mode, "RGB")
                self.assertEqual(image.size, (40, 20))

    def test_transparent_png_flattened_on_white(self):
        image = load_image(_image_bytes("PNG", mode="RGBA", color=(0, 0, 0, 0)))
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))

    def test_grayscale_converted(self):
        self.assertEqual(load_image(_image_bytes("PNG", mode="L", color=128)).mode, "RGB")

    def test_exif_orientation_applied(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # rotate 90 degrees clockwise when displayed
        data = _image_bytes("JPEG", size=(40, 20), exif=exif.tobytes())
        self.assertEqual(load_image(data).size, (20, 40))

    def _assert_code(self, code, data, **kwargs):
        with self.assertRaises(ImageInputError) as ctx:
            load_image(data, **kwargs)
        self.assertEqual(ctx.exception.code, code)
        self.assertNotIn("PIL", str(ctx.exception))

    def test_rejections(self):
        self._assert_code("empty", b"")
        self._assert_code("too_large", b"x" * 11, max_bytes=10)
        self._assert_code("corrupt", b"not an image at all")
        self._assert_code("unsupported_format", _image_bytes("GIF", mode="P", color=1))
        self._assert_code("too_many_pixels", _image_bytes("PNG", size=(40, 20)), max_pixels=799)
        truncated = _image_bytes("JPEG", size=(64, 64))[:200]
        self._assert_code("corrupt", truncated)

    def test_does_not_use_patched_image_open(self):
        """ultralytics patches PIL.Image.open to pip-install pi-heif on unknown
        images; the loader must never go through Image.open."""
        def boom(*_args, **_kwargs):
            raise AssertionError("PIL.Image.open must not be called")

        with patch.object(Image, "open", boom):
            self.assertEqual(load_image(_image_bytes("JPEG")).mode, "RGB")
            self.assertEqual(load_image(_image_bytes("PNG")).mode, "RGB")
            self.assertEqual(load_image(_image_bytes("WEBP")).mode, "RGB")
            self._assert_code("corrupt", b"not an image at all")
            self._assert_code("corrupt", b"\xff\xd8\xff" + b"\x00" * 50)

    def test_batch_size_limits(self):
        validate_batch_size(1)
        validate_batch_size(MAX_IMAGES_PER_REQUEST)
        for count, code in ((0, "no_images"), (MAX_IMAGES_PER_REQUEST + 1, "too_many_images")):
            with self.subTest(count=count):
                with self.assertRaises(ImageInputError) as ctx:
                    validate_batch_size(count)
                self.assertEqual(ctx.exception.code, code)


if __name__ == "__main__":
    unittest.main()
