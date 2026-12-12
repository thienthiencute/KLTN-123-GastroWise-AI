"""
Tests for the N2a nutrition engine (`app.nutrition.engine`).

Guards the N2a rules: official numbers only for recipe-derived dishes (weighed
team recipe, every ingredient licensed and exact/close-with-note); proxy,
unmapped, unlicensed or unweighed recipes give no numbers; a dish-level FNDDS
reference stays `reference_proxy`; unknown is None, never 0.

Every gram and every per-100 g value below that is not in data/nutrition/ is a
TEST-ONLY fixture and never reaches the dataset.
"""

import ast
import copy
import json
import unittest
from pathlib import Path

from pydantic import ValidationError

from app.nutrition.catalog import EMPTY_CATALOG
from app.nutrition.dataset import DEFAULT_DATA_DIR, DataQuality, MatchQuality, NutritionDataset, load_dataset
from app.nutrition.engine import (
    ASSUMPTION_NO_YIELD,
    DishNutrition,
    analyze_all,
    analyze_dish,
    lookup_ingredient,
    per_100g_of,
    portion_nutrients,
    scale,
    sum_nutrients,
)
from app.nutrition.schemas import NutrientValues
from app.nutrition.sources import PortionSize, PortionSource, PortionUnit

REPO_ROOT = Path(__file__).resolve().parents[1]
CC0 = "CC0-1.0"


def _raw():
    read = lambda n: json.loads((DEFAULT_DATA_DIR / n).read_text(encoding="utf-8"))  # noqa: E731
    return read("sources.json"), read("ingredients.json"), read("dishes.json")


def _build(src, ing, dishes):
    return NutritionDataset(
        schema_version=1, sources=src["sources"], ingredients=ing["ingredients"], dishes=dishes["dishes"]
    )


def _values(kcal, p, c, f):
    return {"energy_kcal": kcal, "protein_g": p, "carbs_g": c, "fat_g": f}


# Test-only weighing metadata (never in data/nutrition/).
_FAKE_WEIGHING = dict(status="weighed", serving_grams=300, measured_by="test", measured_on="2026-12-20")


def _unlicense(ds, source_id):
    sources = [s.model_copy(update={"usable_for_values": False}) if s.source_id == source_id else s for s in ds.sources]
    return ds.model_copy(update={"sources": sources})


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.src, self.ing, self.dishes = (copy.deepcopy(x) for x in _raw())

    def _ingredient(self, iid):
        return next(i for i in self.ing["ingredients"] if i["ingredient_id"] == iid)

    def _dish(self, key):
        return next(d for d in self.dishes["dishes"] if d["dish_key"] == key)

    def _weigh(self, key, lines, serving=300):
        """Replace a team recipe with test-only weighed lines {ingredient: grams}."""
        recipe = self._dish(key)["team_recipe"]
        recipe["lines"] = [{"ingredient_id": iid, "grams": g} for iid, g in lines.items()]
        recipe.update(_FAKE_WEIGHING, serving_grams=serving)
        return _build(self.src, self.ing, self.dishes)

    def _synthetic_bot_chien(self):
        # Round test-only values so the expected numbers can be checked by hand.
        self._ingredient("rice_flour")["per_100g"] = _values(400, 10, 80, 2)
        self._ingredient("egg_raw")["per_100g"] = _values(150, 12, 1, 10)
        self._ingredient("water")["per_100g"] = _values(0, 0, 0, 0)
        return self._weigh("bot_chien", {"rice_flour": 100, "egg_raw": 50, "water": 50})

    def assertNutrients(self, values, kcal, p, c, f):
        for field, expected in zip(("energy_kcal", "protein_g", "carbs_g", "fat_g"), (kcal, p, c, f)):
            with self.subTest(field=field):
                actual = getattr(values, field)
                if expected is None:
                    self.assertIsNone(actual)
                else:
                    self.assertAlmostEqual(actual, expected, places=6)

    def assertNoOfficialNumbers(self, result):
        self.assertNotEqual(result.data_quality, DataQuality.RECIPE_DERIVED)
        self.assertTrue(result.blockers)
        self.assertIsNone(result.per_100g)
        self.assertIsNone(result.per_serving)
        self.assertIsNone(result.recipe_grams)
        self.assertIsNone(result.serving_grams)
        self.assertEqual(result.contributions, [])


class IngredientLookupTest(_Fixture):
    def setUp(self):
        super().setUp()
        self.ds = load_dataset()

    def test_exact_ingredient(self):
        r = lookup_ingredient(self.ds, "onion_raw")
        self.assertTrue(r.found)
        self.assertIs(r.match_quality, MatchQuality.EXACT)
        self.assertTrue(r.eligible_for_recipe)
        self.assertEqual(r.blockers, [])
        self.assertEqual(r.per_100g, self.ds.ingredient("onion_raw").per_100g)
        self.assertEqual(r.source.license, CC0)
        self.assertEqual(r.source.food_id, "170000")
        self.assertEqual(r.source.description, "Onions, raw")

    def test_close_ingredient_keeps_its_note(self):
        r = lookup_ingredient(self.ds, "carrot_raw")
        self.assertIs(r.match_quality, MatchQuality.CLOSE)
        self.assertTrue(r.eligible_for_recipe)
        self.assertEqual(r.match_note, self.ds.ingredient("carrot_raw").match_note)

    def test_close_without_note_has_values_but_is_not_eligible(self):
        r = lookup_ingredient(self.ds, "soy_sauce")
        self.assertFalse(r.per_100g.is_empty())
        self.assertFalse(r.eligible_for_recipe)
        self.assertEqual(r.blockers, ["ingredient soy_sauce: close match without match_note"])

    def test_proxy_is_licensed_but_not_eligible(self):
        # License says the numbers may be used, not that they describe the food.
        r = lookup_ingredient(self.ds, "cooking_oil")
        self.assertIs(r.match_quality, MatchQuality.PROXY)
        self.assertTrue(r.source.usable_for_values)
        self.assertFalse(r.per_100g.is_empty())
        self.assertFalse(r.eligible_for_recipe)
        self.assertIn("proxy match", r.blockers[0])

    def test_unmapped_ingredient_has_no_values_or_source(self):
        r = lookup_ingredient(self.ds, "cha_lua")
        self.assertTrue(r.found)
        self.assertIsNone(r.source)
        self.assertTrue(r.per_100g.is_empty())
        self.assertFalse(r.eligible_for_recipe)

    def test_unknown_ingredient(self):
        r = lookup_ingredient(self.ds, "dragon_fruit_xyz")
        self.assertFalse(r.found)
        self.assertTrue(r.per_100g.is_empty())
        self.assertFalse(r.eligible_for_recipe)
        self.assertEqual(r.blockers, ["ingredient dragon_fruit_xyz: not in dataset"])

    def test_lookup_is_exact_id_only(self):
        self.assertFalse(lookup_ingredient(self.ds, "Onion_Raw").found)
        self.assertFalse(lookup_ingredient(self.ds, "onion").found)

    def test_unlicensed_source_hides_values(self):
        sid = self.ds.ingredient("onion_raw").source_ref.source_id
        r = lookup_ingredient(_unlicense(self.ds, sid), "onion_raw")
        self.assertTrue(r.per_100g.is_empty())
        self.assertFalse(r.eligible_for_recipe)
        self.assertIn(f"source {sid} is not licensed for values", r.blockers[0])


class RecipeDerivedTest(_Fixture):
    def test_hand_computed_vector(self):
        ds = self._synthetic_bot_chien()
        r = analyze_dish(ds, "bot_chien")
        self.assertIs(r.data_quality, DataQuality.RECIPE_DERIVED)
        self.assertEqual(r.blockers, [])
        # 100 g flour (400/10/80/2) + 50 g egg (150/12/1/10) + 50 g water (0)
        # total = 475 kcal, 16 P, 80.5 C, 7 F in 200 g.
        self.assertEqual(r.recipe_grams, 200)
        self.assertNutrients(sum_nutrients(c.nutrients for c in r.contributions), 475, 16, 80.5, 7)
        self.assertNutrients(r.per_100g, 237.5, 8, 40.25, 3.5)
        self.assertEqual(r.serving_grams, 300)
        self.assertNutrients(r.per_serving, 712.5, 24, 120.75, 10.5)

    def test_contributions_carry_source_quality_and_grams(self):
        r = analyze_dish(self._synthetic_bot_chien(), "bot_chien")
        self.assertEqual([c.ingredient_id for c in r.contributions], ["rice_flour", "egg_raw", "water"])
        egg = r.contributions[1]
        self.assertEqual(egg.grams, 50)
        self.assertIs(egg.match_quality, MatchQuality.EXACT)
        self.assertEqual(egg.source.license, CC0)
        self.assertNutrients(egg.nutrients, 75, 6, 0.5, 5)

    def test_close_notes_and_assumptions_are_kept(self):
        ds = self._weigh("bot_chien", {"rice_flour": 80, "carrot_raw": 20})
        r = analyze_dish(ds, "bot_chien")
        self.assertIs(r.data_quality, DataQuality.RECIPE_DERIVED)
        self.assertEqual(r.match_notes["carrot_raw"], ds.ingredient("carrot_raw").match_note)
        self.assertEqual(r.contributions[1].match_note, ds.ingredient("carrot_raw").match_note)
        self.assertEqual(r.assumptions, [ASSUMPTION_NO_YIELD])
        self.assertEqual((r.recipe.measured_by, r.recipe.measured_on), ("test", "2026-12-20"))

    def test_shipped_values_vector(self):
        # Same check on the real FDC numbers: rice flour 366/5.95/80.13/1.42,
        # egg 143/12.56/0.72/9.51, 100 g + 50 g + 50 g water.
        ds = self._weigh("bot_chien", {"rice_flour": 100, "egg_raw": 50, "water": 50})
        r = analyze_dish(ds, "bot_chien")
        self.assertNutrients(r.per_100g, (366 + 71.5) / 2, (5.95 + 6.28) / 2, (80.13 + 0.36) / 2, (1.42 + 4.755) / 2)

    def test_missing_nutrient_propagates_as_none(self):
        self._ingredient("egg_raw")["per_100g"]["fat_g"] = None
        r = analyze_dish(self._weigh("bot_chien", {"rice_flour": 100, "egg_raw": 50}), "bot_chien")
        self.assertIs(r.data_quality, DataQuality.RECIPE_DERIVED)
        self.assertIsNone(r.per_100g.fat_g)
        self.assertIsNone(r.per_serving.fat_g)
        self.assertIsNotNone(r.per_100g.energy_kcal)

    def test_values_are_never_negative(self):
        r = analyze_dish(self._synthetic_bot_chien(), "bot_chien")
        for v in (r.per_100g, r.per_serving):
            self.assertTrue(all(x >= 0 for x in v.model_dump().values() if x is not None))


class BlockedDishTest(_Fixture):
    def test_unweighed_recipe_gives_no_numbers(self):
        ds = _build(self.src, self.ing, self.dishes)
        r = analyze_dish(ds, "bot_chien")
        self.assertIs(r.data_quality, DataQuality.NO_DATA)
        self.assertIn("team recipe not weighed", r.blockers)
        self.assertNoOfficialNumbers(r)

    def test_proxy_ingredient_blocks_the_dish(self):
        ds = self._weigh("bot_chien", {"rice_flour": 100, "cooking_oil": 10})
        r = analyze_dish(ds, "bot_chien")
        self.assertIs(r.data_quality, DataQuality.NO_DATA)
        self.assertEqual(len(r.blockers), 1)
        self.assertIn("cooking_oil: proxy match", r.blockers[0])
        self.assertNoOfficialNumbers(r)

    def test_unmapped_ingredient_blocks_the_dish(self):
        ds = self._weigh("bot_chien", {"rice_flour": 100, "cha_lua": 30})
        r = analyze_dish(ds, "bot_chien")
        self.assertEqual(r.blockers, ["ingredient cha_lua: unmapped (no matching food record)"])
        self.assertNoOfficialNumbers(r)

    def test_close_without_note_blocks_the_dish(self):
        ds = self._weigh("bot_chien", {"rice_flour": 100, "soy_sauce": 5})
        r = analyze_dish(ds, "bot_chien")
        self.assertEqual(r.blockers, ["ingredient soy_sauce: close match without match_note"])
        self.assertNoOfficialNumbers(r)

    def test_unlicensed_source_blocks_the_dish(self):
        ds = self._synthetic_bot_chien()
        sid = ds.ingredient("rice_flour").source_ref.source_id
        r = analyze_dish(_unlicense(ds, sid), "bot_chien")
        self.assertIn(f"ingredient rice_flour: source {sid} is not licensed for values", r.blockers)
        self.assertNoOfficialNumbers(r)

    def test_unknown_dish(self):
        r = analyze_dish(_build(self.src, self.ing, self.dishes), "hamburger")
        self.assertFalse(r.found)
        self.assertIs(r.data_quality, DataQuality.NO_DATA)
        self.assertEqual(r.blockers, ["dish hamburger: not in dataset"])
        self.assertNoOfficialNumbers(r)


class ReferenceProxyTest(_Fixture):
    def test_fndds_dish_is_reference_proxy_without_official_numbers(self):
        r = analyze_dish(_build(self.src, self.ing, self.dishes), "pho_bo")
        self.assertIs(r.data_quality, DataQuality.REFERENCE_PROXY)
        self.assertNoOfficialNumbers(r)
        self.assertEqual(len(r.references), 1)
        ref = r.references[0]
        self.assertEqual(ref.source.source_id, "usda_fdc_fndds_2021_2023")
        self.assertIs(ref.match_quality, MatchQuality.PROXY)
        self.assertTrue(ref.match_note)
        # Default: reference numbers are not attached (Q146 open).
        self.assertIsNone(ref.per_100g)
        self.assertEqual(ref.portions, {})

    def test_reference_values_only_on_explicit_request_and_never_official(self):
        ds = _build(self.src, self.ing, self.dishes)
        r = analyze_dish(ds, "pho_bo", include_reference_values=True)
        self.assertIs(r.data_quality, DataQuality.REFERENCE_PROXY)
        self.assertNoOfficialNumbers(r)
        dish = next(d for d in ds.dishes if d.dish_key == "pho_bo")
        self.assertEqual(r.references[0].per_100g, dish.references[0].per_100g)
        self.assertEqual(r.references[0].portions, dish.references[0].portions)

    def test_reference_claimed_exact_is_still_not_recipe_derived(self):
        for ref in self._dish("goi_cuon")["references"]:
            ref["match_quality"] = "exact"
        r = analyze_dish(_build(self.src, self.ing, self.dishes), "goi_cuon")
        self.assertIs(r.data_quality, DataQuality.REFERENCE_PROXY)
        self.assertNoOfficialNumbers(r)

    def test_reference_does_not_rescue_a_weighed_recipe_with_a_proxy(self):
        lines = {ln["ingredient_id"]: 10 for ln in self._dish("pho_bo")["team_recipe"]["lines"]}
        r = analyze_dish(self._weigh("pho_bo", lines), "pho_bo")
        self.assertNotIn("team recipe not weighed", r.blockers)
        self.assertIn("beef_broth: proxy match", " ".join(r.blockers))
        self.assertIs(r.data_quality, DataQuality.REFERENCE_PROXY)
        self.assertNoOfficialNumbers(r)

    def test_result_model_rejects_numbers_on_non_recipe_dishes(self):
        nums = NutrientValues(energy_kcal=77, protein_g=5.81, carbs_g=5.6, fat_g=3.33)
        for quality in (DataQuality.REFERENCE_PROXY, DataQuality.NO_DATA):
            with self.subTest(quality=quality), self.assertRaisesRegex(ValidationError, "official numbers"):
                DishNutrition(dish_key="pho_bo", found=True, data_quality=quality, blockers=["x"], per_100g=nums)
        with self.assertRaisesRegex(ValidationError, "needs at least one blocker"):
            DishNutrition(dish_key="pho_bo", found=True, data_quality=DataQuality.REFERENCE_PROXY)
        with self.assertRaisesRegex(ValidationError, "must not have blockers"):
            DishNutrition(dish_key="x", found=True, data_quality=DataQuality.RECIPE_DERIVED, blockers=["x"])


class UnitsAndPortionsTest(_Fixture):
    def test_scale_and_normalize(self):
        v = NutrientValues(energy_kcal=200, protein_g=10, carbs_g=None, fat_g=4)
        self.assertNutrients(scale(v, 250), 500, 25, None, 10)
        self.assertNutrients(per_100g_of(NutrientValues(**_values(500, 25, 50, 10)), 250), 200, 10, 20, 4)
        for bad in (0, -5, None):
            with self.subTest(grams=bad), self.assertRaises(ValueError):
                scale(v, bad)
        with self.assertRaises(ValueError):
            per_100g_of(v, 0)
        with self.assertRaises(ValueError):
            sum_nutrients([])

    def test_portion_in_grams(self):
        r = analyze_dish(self._synthetic_bot_chien(), "bot_chien")
        p = portion_nutrients(r, PortionUnit.GRAMS, amount=150)
        self.assertEqual(p.grams, 150)
        self.assertIs(p.portion_source, PortionSource.USER_CONFIRMED)
        self.assertNutrients(p.nutrients, 356.25, 12, 60.375, 5.25)
        with self.assertRaises(ValueError):
            portion_nutrients(r, PortionUnit.GRAMS, amount=0)

    def test_size_m_is_the_weighed_serving_and_s_l_are_not_guessed(self):
        r = analyze_dish(self._synthetic_bot_chien(), "bot_chien")
        m = portion_nutrients(r, PortionUnit.SIZE, size=PortionSize.M)
        self.assertEqual(m.grams, 300)
        self.assertIs(m.portion_source, PortionSource.DEFAULT_PORTION)
        self.assertEqual(m.nutrients, r.per_serving)
        for size in (PortionSize.S, PortionSize.L):
            p = portion_nutrients(r, PortionUnit.SIZE, size=size)
            self.assertIsNone(p.nutrients)
            self.assertIsNone(p.grams)
            self.assertIn(f"size {size.value}", p.reason)

    def test_count_needs_a_weighed_unit_weight(self):
        r = analyze_dish(self._synthetic_bot_chien(), "bot_chien")
        p = portion_nutrients(r, PortionUnit.COUNT, amount=2)
        self.assertIsNone(p.nutrients)
        self.assertIn("unit weight", p.reason)

    def test_no_portion_numbers_for_blocked_dishes(self):
        r = analyze_dish(_build(self.src, self.ing, self.dishes), "pho_bo", include_reference_values=True)
        p = portion_nutrients(r, PortionUnit.GRAMS, amount=500)
        self.assertIsNone(p.nutrients)
        self.assertIn("reference_proxy", p.reason)


class ShippedDatasetEngineTest(unittest.TestCase):
    def test_no_shipped_dish_gets_official_numbers(self):
        expected = {
            "pho_bo": DataQuality.REFERENCE_PROXY,
            "goi_cuon": DataQuality.REFERENCE_PROXY,
            "banh_mi_thit": DataQuality.NO_DATA,
            "bun_thit_nuong": DataQuality.NO_DATA,
            "bot_chien": DataQuality.NO_DATA,
        }
        results = analyze_all(load_dataset(), include_reference_values=True)
        self.assertEqual({r.dish_key: r.data_quality for r in results}, expected)
        for r in results:
            with self.subTest(dish=r.dish_key):
                self.assertIn("team recipe not weighed", r.blockers)
                self.assertTrue(any("proxy match" in b or "unmapped" in b for b in r.blockers))
                self.assertIsNone(r.per_100g)
                self.assertIsNone(r.per_serving)

    def test_runtime_catalog_is_unchanged(self):
        self.assertEqual(len(EMPTY_CATALOG), 0)
        tree = ast.parse((REPO_ROOT / "app" / "nutrition" / "catalog.py").read_text(encoding="utf-8"))
        modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertNotIn("app.nutrition.engine", modules)
        self.assertNotIn("app.nutrition.dataset", modules)


if __name__ == "__main__":
    unittest.main()
