"""
Tests for the N1 nutrition dataset (`data/nutrition/`) and its validator
(`app.nutrition.dataset`).

Guards the N1 rules: every number has a licensed, verified source; the
Vietnamese food composition table is not used for values until its license is
confirmed; no recipe grams are invented; nothing reaches the runtime catalog.
"""

import ast
import copy
import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from app.nutrition.catalog import EMPTY_CATALOG
from app.nutrition.dataset import (
    DEFAULT_DATA_DIR,
    DataQuality,
    MatchQuality,
    NutritionDataset,
    RecipeStatus,
    data_quality,
    dish_readiness,
    load_dataset,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _raw():
    read = lambda n: json.loads((DEFAULT_DATA_DIR / n).read_text(encoding="utf-8"))  # noqa: E731
    return read("sources.json"), read("ingredients.json"), read("dishes.json")


def _build(src, ing, dishes):
    return NutritionDataset(
        schema_version=1,
        sources=src["sources"],
        ingredients=ing["ingredients"],
        dishes=dishes["dishes"],
    )


class ShippedDatasetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ds = load_dataset()

    def test_loads_and_has_five_dishes(self):
        self.assertEqual(len(self.ds.dishes), 5)
        self.assertGreater(len(self.ds.ingredients), 0)

    def test_dishes_cover_the_detector_classes_exactly(self):
        line = next(
            ln for ln in (REPO_ROOT / "data.yaml").read_text(encoding="utf-8").splitlines()
            if ln.startswith("names:")
        )
        names = ast.literal_eval(line.split(":", 1)[1].strip())
        self.assertEqual(sorted(d.model_class for d in self.ds.dishes), sorted(names))

    def test_every_number_comes_from_a_verified_usable_source(self):
        for ing in self.ds.ingredients:
            if ing.source_ref is None:
                continue
            src = self.ds.source(ing.source_ref.source_id)
            with self.subTest(ingredient=ing.ingredient_id):
                self.assertTrue(src.usable_for_values)
                self.assertEqual(src.verification.value, "verified")
                self.assertEqual(src.license, "CC0-1.0")
        for dish in self.ds.dishes:
            for ref in dish.references:
                with self.subTest(dish=dish.dish_key):
                    self.assertTrue(self.ds.source(ref.source_ref.source_id).usable_for_values)

    def test_vietnamese_table_is_listed_but_not_usable(self):
        for sid in ("vn_fct_2007", "nin_nutrition_portal"):
            src = self.ds.source(sid)
            self.assertFalse(src.usable_for_values, sid)
            self.assertEqual(src.verification.value, "unverified")

    def test_no_invented_recipe_quantities(self):
        for dish in self.ds.dishes:
            with self.subTest(dish=dish.dish_key):
                self.assertIs(dish.team_recipe.status, RecipeStatus.PENDING_WEIGHING)
                self.assertIsNone(dish.team_recipe.serving_grams)
                self.assertTrue(all(ln.grams is None for ln in dish.team_recipe.lines))

    def test_no_dish_is_ready_for_the_catalog(self):
        for dish in self.ds.dishes:
            with self.subTest(dish=dish.dish_key):
                self.assertIn("team recipe not weighed", dish_readiness(self.ds, dish.dish_key))
                self.assertNotEqual(data_quality(self.ds, dish.dish_key), DataQuality.RECIPE_DERIVED)

    def test_quality_labels(self):
        expected = {
            "pho_bo": DataQuality.REFERENCE_PROXY,
            "goi_cuon": DataQuality.REFERENCE_PROXY,
            "banh_mi_thit": DataQuality.NO_DATA,
            "bun_thit_nuong": DataQuality.NO_DATA,
            "bot_chien": DataQuality.NO_DATA,
        }
        for key, quality in expected.items():
            self.assertEqual(data_quality(self.ds, key), quality, key)

    def test_dish_references_are_proxies_with_a_note(self):
        for dish in self.ds.dishes:
            for ref in dish.references:
                self.assertIs(ref.match_quality, MatchQuality.PROXY)
                self.assertTrue(ref.match_note)

    def test_runtime_catalog_stays_empty(self):
        self.assertEqual(len(EMPTY_CATALOG), 0)

    def test_atwater_sanity_for_energy_dense_ingredients(self):
        # Transcription guard: kcal must be close to 4P + 4C + 9F. Low-energy
        # items (acids, water, herbs) and FDC specific factors can diverge.
        for ing in self.ds.ingredients:
            v = ing.per_100g
            if ing.source_ref is None or (v.energy_kcal or 0) < 100:
                continue
            atwater = 4 * v.protein_g + 4 * v.carbs_g + 9 * v.fat_g
            with self.subTest(ingredient=ing.ingredient_id):
                self.assertLess(abs(atwater - v.energy_kcal) / v.energy_kcal, 0.12)

    def test_runtime_app_does_not_read_data_dir(self):
        # Business A / running app code (outside the isolated package).
        package = REPO_ROOT / "app" / "nutrition"
        runtime = [REPO_ROOT / "main.py", REPO_ROOT / "api.py"]
        runtime += [p for p in (REPO_ROOT / "app").rglob("*.py") if package not in p.parents]
        for path in runtime:
            with self.subTest(file=str(path.relative_to(REPO_ROOT))):
                self.assertNotIn("data/nutrition", path.read_text(encoding="utf-8"))

    def test_catalog_does_not_use_the_dataset_yet(self):
        # N1 prepares data only; wiring the dataset into lookups is N2.
        for path in sorted((REPO_ROOT / "app" / "nutrition").glob("*.py")):
            if path.name == "dataset.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
                    imported.update(f"{node.module}.{a.name}" for a in node.names)
                elif isinstance(node, ast.Import):
                    imported.update(a.name for a in node.names)
            with self.subTest(file=path.name):
                self.assertNotIn("app.nutrition.dataset", imported)


class ValidatorRulesTest(unittest.TestCase):
    def setUp(self):
        self.src, self.ing, self.dishes = (copy.deepcopy(x) for x in _raw())

    def _ingredient(self, iid):
        return next(i for i in self.ing["ingredients"] if i["ingredient_id"] == iid)

    def test_baseline_builds(self):
        _build(self.src, self.ing, self.dishes)

    def test_values_from_unusable_source_are_rejected(self):
        self._ingredient("onion_raw")["source_ref"]["source_id"] = "vn_fct_2007"
        with self.assertRaisesRegex(ValidationError, "not usable"):
            _build(self.src, self.ing, self.dishes)

    def test_unknown_source_is_rejected(self):
        self._ingredient("onion_raw")["source_ref"]["source_id"] = "made_up"
        with self.assertRaisesRegex(ValidationError, "unknown source"):
            _build(self.src, self.ing, self.dishes)

    def test_unverified_source_cannot_be_marked_usable(self):
        vn = next(s for s in self.src["sources"] if s["source_id"] == "vn_fct_2007")
        vn["usable_for_values"] = True
        with self.assertRaisesRegex(ValidationError, "only verified"):
            _build(self.src, self.ing, self.dishes)

    def test_unmapped_ingredient_cannot_carry_values(self):
        self._ingredient("cha_lua")["per_100g"]["energy_kcal"] = 200
        with self.assertRaisesRegex(ValidationError, "unmapped"):
            _build(self.src, self.ing, self.dishes)

    def test_mapped_ingredient_needs_values(self):
        ing = self._ingredient("onion_raw")
        ing["per_100g"] = {k: None for k in ing["per_100g"]}
        with self.assertRaisesRegex(ValidationError, "needs per_100g"):
            _build(self.src, self.ing, self.dishes)

    def test_proxy_needs_a_note(self):
        self._ingredient("liver_pate")["match_note"] = None
        with self.assertRaisesRegex(ValidationError, "match_note"):
            _build(self.src, self.ing, self.dishes)

    def test_pending_recipe_cannot_carry_grams(self):
        self.dishes["dishes"][0]["team_recipe"]["lines"][0]["grams"] = 150
        with self.assertRaisesRegex(ValidationError, "must not carry grams"):
            _build(self.src, self.ing, self.dishes)

    def test_weighed_recipe_needs_every_gram_and_who_measured(self):
        recipe = self.dishes["dishes"][4]["team_recipe"]
        recipe["status"] = "weighed"
        recipe["serving_grams"] = 300
        for line in recipe["lines"]:
            line["grams"] = 10
        with self.assertRaisesRegex(ValidationError, "measured_by"):
            _build(self.src, self.ing, self.dishes)
        recipe["lines"][0]["grams"] = None
        recipe["measured_by"], recipe["measured_on"] = "team", "2026-12-20"
        with self.assertRaisesRegex(ValidationError, "grams on every line"):
            _build(self.src, self.ing, self.dishes)

    def test_weighed_recipe_with_mapped_ingredients_becomes_ready(self):
        dish = self.dishes["dishes"][4]  # bot_chien: every ingredient mapped
        self.assertEqual(dish["dish_key"], "bot_chien")
        recipe = dish["team_recipe"]
        recipe.update(status="weighed", serving_grams=300, measured_by="team", measured_on="2026-12-20")
        for line in recipe["lines"]:
            line["grams"] = 10
        ds = _build(self.src, self.ing, self.dishes)
        self.assertEqual(dish_readiness(ds, "bot_chien"), [])
        self.assertEqual(data_quality(ds, "bot_chien"), DataQuality.RECIPE_DERIVED)

    def test_unknown_ingredient_in_recipe_is_rejected(self):
        self.dishes["dishes"][0]["team_recipe"]["lines"].append({"ingredient_id": "nope"})
        with self.assertRaisesRegex(ValidationError, "unknown ingredient"):
            _build(self.src, self.ing, self.dishes)

    def test_duplicate_ids_are_rejected(self):
        self.ing["ingredients"].append(copy.deepcopy(self._ingredient("onion_raw")))
        with self.assertRaisesRegex(ValidationError, "duplicate ingredient"):
            _build(self.src, self.ing, self.dishes)

    def test_negative_values_are_rejected(self):
        self._ingredient("onion_raw")["per_100g"]["fat_g"] = -1
        with self.assertRaises(ValidationError):
            _build(self.src, self.ing, self.dishes)

    def test_loader_rejects_mismatched_schema_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in (("sources.json", self.src), ("ingredients.json", self.ing), ("dishes.json", self.dishes)):
                Path(tmp, name).write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(len(load_dataset(Path(tmp)).dishes), 5)
            self.dishes["schema_version"] = 2
            Path(tmp, "dishes.json").write_text(json.dumps(self.dishes), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "disagree"):
                load_dataset(Path(tmp))


if __name__ == "__main__":
    unittest.main()
