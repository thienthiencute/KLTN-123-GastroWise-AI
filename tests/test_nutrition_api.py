"""
Tests for the N2b Nutrition API (`nutrition_main.py`, `app.nutrition.router`,
`app.nutrition.service`).

Guards the publication rules on top of the N2a engine:
- official numbers only for `recipe_derived`, which now also needs the
  server-managed recipe provenance source to be verified (Q156);
- proxy / unmapped / close-without-note / unlicensed give no numbers;
- FNDDS dish references only on explicit request, labelled as reference;
- None never becomes 0; the label `available` is never used;
- strict input validation; the client cannot send recipes, grams or licenses;
- isolation: `main.py` (business A, `/predict-food`) does not mount these
  routes and the nutrition app does not load YOLO, torch or MongoDB.

Every gram, every "verified" recipe source and every per-100 g value below that
is not in data/nutrition/ is a TEST-ONLY fixture and never reaches the dataset.
"""

import copy
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
import nutrition_main
from app.nutrition.dataset import DEFAULT_DATA_DIR, NutritionDataset, load_dataset
from app.nutrition.router import get_nutrition_dataset
from app.nutrition.service import (
    RECIPE_SOURCE_ID,
    REFERENCE_NOTICE,
    publishable_dish,
    recipe_provenance_blockers,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_AI_KEY = "test_nutrition_api_internal_key_32c"
HEADERS = {"X-Internal-AI-Key": TEST_AI_KEY}
NUTRIENTS = ("energy_kcal", "protein_g", "carbs_g", "fat_g")
PROVENANCE_BLOCKER = "recipe provenance: source team_weighed_recipes"


def _raw():
    return tuple(
        json.loads((DEFAULT_DATA_DIR / n).read_text(encoding="utf-8"))
        for n in ("sources.json", "ingredients.json", "dishes.json")
    )


def _values(kcal, p, c, f):
    return {"energy_kcal": kcal, "protein_g": p, "carbs_g": c, "fat_g": f}


class _ApiCase(unittest.TestCase):
    """TestClient on the separate nutrition app with a swappable dataset."""

    def setUp(self):
        self.src, self.ing, self.dishes = (copy.deepcopy(x) for x in _raw())
        self.client = TestClient(nutrition_main.app, raise_server_exceptions=True)
        env = patch.dict(os.environ, {"INTERNAL_AI_KEY": TEST_AI_KEY})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(nutrition_main.app.dependency_overrides.clear)
        self.use(load_dataset())

    # ---- fixture helpers (test-only data)

    def use(self, dataset: NutritionDataset):
        self.dataset = dataset
        nutrition_main.app.dependency_overrides[get_nutrition_dataset] = lambda: dataset

    def build(self) -> NutritionDataset:
        return NutritionDataset(
            schema_version=1,
            sources=self.src["sources"],
            ingredients=self.ing["ingredients"],
            dishes=self.dishes["dishes"],
        )

    def ingredient(self, iid):
        return next(i for i in self.ing["ingredients"] if i["ingredient_id"] == iid)

    def verify_recipe_source(self):
        src = next(s for s in self.src["sources"] if s["source_id"] == RECIPE_SOURCE_ID)
        src.update(verification="verified", usable_for_values=True)

    def weigh(self, key, lines, serving=300):
        dish = next(d for d in self.dishes["dishes"] if d["dish_key"] == key)
        dish["team_recipe"]["lines"] = [{"ingredient_id": i, "grams": g} for i, g in lines.items()]
        dish["team_recipe"].update(
            status="weighed", serving_grams=serving, measured_by="test", measured_on="2026-12-20"
        )

    def synthetic_bot_chien(self, verified=True):
        """100 g rice flour (400 kcal) + 50 g egg (75 kcal) + 50 g water = 475 kcal / 200 g."""
        self.ingredient("rice_flour")["per_100g"] = _values(400, 10, 80, 2)
        self.ingredient("egg_raw")["per_100g"] = _values(150, 12, 1, 10)
        self.ingredient("water")["per_100g"] = _values(0, 0, 0, 0)
        self.weigh("bot_chien", {"rice_flour": 100, "egg_raw": 50, "water": 50})
        if verified:
            self.verify_recipe_source()
        self.use(self.build())

    # ---- request helpers

    def get(self, path, **kw):
        return self.client.get(path, headers=HEADERS, **kw)

    def post(self, path, **kw):
        return self.client.post(path, headers=HEADERS, **kw)

    def assertNoOfficialNumbers(self, nutrition):
        self.assertNotEqual(nutrition["data_quality"], "recipe_derived")
        self.assertTrue(nutrition["blockers"])
        for field in ("per_100g", "per_serving", "recipe_grams", "serving_grams"):
            self.assertIsNone(nutrition[field], field)
        self.assertEqual(nutrition["contributions"], [])

    def assertNutrients(self, values, expected):
        for field, exp in zip(NUTRIENTS, expected):
            with self.subTest(field=field):
                if exp is None:
                    self.assertIsNone(values[field])
                else:
                    self.assertAlmostEqual(values[field], exp, places=6)


class IngredientApiTest(_ApiCase):
    def test_exact_ingredient_has_numbers_source_and_fdc_id(self):
        r = self.get("/nutrition/ingredients/onion_raw")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["official"])
        ing = body["ingredient"]
        self.assertEqual(ing["match_quality"], "exact")
        self.assertTrue(ing["eligible_for_recipe"])
        self.assertEqual(ing["source"]["food_id"], "170000")
        self.assertEqual(ing["source"]["license"], "CC0-1.0")
        expected = self.dataset.ingredient("onion_raw").per_100g
        self.assertNutrients(ing["per_100g"], [getattr(expected, f) for f in NUTRIENTS])

    def test_unknown_ingredient_is_404(self):
        r = self.get("/nutrition/ingredients/dragon_fruit_from_mars")
        self.assertEqual(r.status_code, 404)
        self.assertIn("not in dataset", r.json()["detail"])

    def test_malformed_ingredient_id_is_422(self):
        for bad in ("Onion-Raw", "onion%20raw", "x" * 65):
            with self.subTest(bad=bad):
                self.assertEqual(self.get(f"/nutrition/ingredients/{bad}").status_code, 422)

    def test_proxy_ingredient_has_no_numbers(self):
        # Licensed (CC0) but a different food: license is not similarity.
        body = self.get("/nutrition/ingredients/cooking_oil").json()
        self.assertFalse(body["official"])
        ing = body["ingredient"]
        self.assertEqual(ing["match_quality"], "proxy")
        self.assertTrue(ing["match_note"])
        self.assertEqual(ing["source"]["food_id"], self.dataset.ingredient("cooking_oil").source_ref.food_id)
        self.assertNutrients(ing["per_100g"], [None] * 4)
        self.assertTrue(any("proxy match" in b for b in ing["blockers"]))

    def test_unmapped_ingredient_has_no_source_and_no_numbers(self):
        ing = self.get("/nutrition/ingredients/perilla_raw").json()["ingredient"]
        self.assertEqual(ing["match_quality"], "unmapped")
        self.assertIsNone(ing["source"])
        self.assertNutrients(ing["per_100g"], [None] * 4)

    def test_close_without_note_has_no_numbers(self):
        body = self.get("/nutrition/ingredients/chili_red_raw").json()
        self.assertFalse(body["official"])
        self.assertNutrients(body["ingredient"]["per_100g"], [None] * 4)
        self.assertIn("ingredient chili_red_raw: close match without match_note", body["ingredient"]["blockers"])

    def test_unlicensed_source_hides_numbers(self):
        ds = self.dataset
        sid = ds.ingredient("onion_raw").source_ref.source_id
        sources = [s.model_copy(update={"usable_for_values": False}) if s.source_id == sid else s for s in ds.sources]
        self.use(ds.model_copy(update={"sources": sources}))
        body = self.get("/nutrition/ingredients/onion_raw").json()
        self.assertFalse(body["official"])
        self.assertNutrients(body["ingredient"]["per_100g"], [None] * 4)
        self.assertTrue(any("not licensed" in b for b in body["ingredient"]["blockers"]))


class DishApiShippedDataTest(_ApiCase):
    """The real data/nutrition/: nothing is official today."""

    def test_list_has_five_dishes_none_official(self):
        body = self.get("/nutrition/dishes").json()
        self.assertEqual(len(body["dishes"]), 5)
        self.assertEqual({d["model_class"] for d in body["dishes"]}, {"Pho", "Banh-Mi", "Bun", "Goi-Cuon", "Bot Chien"})
        self.assertTrue(all(not d["official"] for d in body["dishes"]))
        self.assertTrue(all(d["data_quality"] != "recipe_derived" for d in body["dishes"]))
        self.assertTrue(body["recipe_provenance_blockers"][0].startswith(PROVENANCE_BLOCKER))
        labels = {d["dish_key"]: d["data_quality"] for d in body["dishes"]}
        self.assertEqual(labels["pho_bo"], "reference_proxy")
        self.assertEqual(labels["goi_cuon"], "reference_proxy")
        self.assertEqual(labels["bot_chien"], "no_data")

    def test_missing_grams_gives_no_numbers(self):
        for key in ("pho_bo", "banh_mi_thit", "bun_thit_nuong", "goi_cuon", "bot_chien"):
            with self.subTest(dish=key):
                body = self.get(f"/nutrition/dishes/{key}").json()
                self.assertFalse(body["official"])
                self.assertIn("team recipe not weighed", body["nutrition"]["blockers"])
                self.assertNoOfficialNumbers(body["nutrition"])

    def test_unknown_dish_is_404_and_bad_key_is_422(self):
        self.assertEqual(self.get("/nutrition/dishes/pizza_hawaii").status_code, 404)
        self.assertEqual(self.get("/nutrition/dishes/Pho%20Bo").status_code, 422)
        self.assertEqual(self.post("/nutrition/dishes/pizza_hawaii/portion", json={"unit": "grams", "amount": 1}).status_code, 404)

    def test_fndds_reference_hidden_by_default(self):
        body = self.get("/nutrition/dishes/pho_bo").json()
        self.assertFalse(body["reference_values_included"])
        self.assertIsNone(body["reference_notice"])
        refs = body["nutrition"]["references"]
        self.assertTrue(refs)
        for ref in refs:
            self.assertEqual(ref["match_quality"], "proxy")
            self.assertIsNone(ref["per_100g"])
            self.assertEqual(ref["portions"], {})

    def test_fndds_reference_only_on_request_and_kept_apart(self):
        body = self.get("/nutrition/dishes/pho_bo", params={"include_reference_values": "true"}).json()
        self.assertTrue(body["reference_values_included"])
        self.assertEqual(body["reference_notice"], REFERENCE_NOTICE)
        self.assertFalse(body["official"])
        self.assertEqual(body["nutrition"]["data_quality"], "reference_proxy")
        self.assertNoOfficialNumbers(body["nutrition"])
        ref = body["nutrition"]["references"][0]
        self.assertEqual(ref["source"]["source_id"], "usda_fdc_fndds_2021_2023")
        self.assertIsNotNone(ref["per_100g"]["energy_kcal"])

    def test_dish_without_reference_has_no_reference_values_even_on_request(self):
        body = self.get("/nutrition/dishes/bot_chien", params={"include_reference_values": "true"}).json()
        self.assertFalse(body["reference_values_included"])
        self.assertIsNone(body["reference_notice"])
        self.assertEqual(body["nutrition"]["data_quality"], "no_data")

    def test_portion_of_unofficial_dish_has_no_numbers(self):
        r = self.post("/nutrition/dishes/pho_bo/portion", json={"unit": "grams", "amount": 350})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertFalse(body["official"])
        self.assertIsNone(body["portion"]["nutrients"])
        self.assertIsNone(body["portion"]["grams"])
        self.assertIn("no official numbers", body["portion"]["reason"])

    def test_label_available_is_never_used(self):
        texts = [self.get("/nutrition/dishes").text]
        for key in ("pho_bo", "goi_cuon", "bot_chien"):
            texts.append(self.get(f"/nutrition/dishes/{key}", params={"include_reference_values": "true"}).text)
        texts.append(self.get("/nutrition/ingredients/onion_raw").text)
        for text in texts:
            self.assertNotIn('"available"', text)


class RecipeDerivedApiTest(_ApiCase):
    """Test-only weighed recipes to exercise the official path and every blocker."""

    def test_verified_recipe_with_eligible_ingredients_is_official(self):
        self.synthetic_bot_chien()
        body = self.get("/nutrition/dishes/bot_chien").json()
        self.assertTrue(body["official"])
        n = body["nutrition"]
        self.assertEqual(n["data_quality"], "recipe_derived")
        self.assertEqual(n["blockers"], [])
        self.assertEqual(n["recipe_grams"], 200)
        self.assertEqual(n["serving_grams"], 300)
        # (400 + 75 + 0) kcal / 200 g -> 237.5 / 100 g; 300 g serving -> 712.5
        self.assertNutrients(n["per_100g"], [237.5, 8.0, 40.25, 3.5])
        self.assertNutrients(n["per_serving"], [712.5, 24.0, 120.75, 10.5])
        self.assertEqual([c["ingredient_id"] for c in n["contributions"]], ["rice_flour", "egg_raw", "water"])
        for c in n["contributions"]:
            self.assertEqual(c["source"]["license"], "CC0-1.0")
            self.assertTrue(c["source"]["food_id"])
        self.assertTrue(n["assumptions"])
        listed = {d["dish_key"]: d for d in self.get("/nutrition/dishes").json()["dishes"]}
        self.assertTrue(listed["bot_chien"]["official"])
        self.assertEqual(self.get("/nutrition/dishes").json()["recipe_provenance_blockers"], [])

    def test_unverified_recipe_provenance_blocks_recipe_derived(self):
        # Weighed, every ingredient eligible, but team grams have no verified license (Q156).
        self.synthetic_bot_chien(verified=False)
        body = self.get("/nutrition/dishes/bot_chien").json()
        self.assertFalse(body["official"])
        self.assertEqual(body["nutrition"]["data_quality"], "no_data")
        self.assertNoOfficialNumbers(body["nutrition"])
        self.assertTrue(any(b.startswith(PROVENANCE_BLOCKER) for b in body["nutrition"]["blockers"]))
        portion = self.post("/nutrition/dishes/bot_chien/portion", json={"unit": "grams", "amount": 100}).json()
        self.assertIsNone(portion["portion"]["nutrients"])

    def test_unverified_provenance_with_reference_downgrades_to_reference_proxy(self):
        self.weigh("pho_bo", {"onion_raw": 100})
        self.use(self.build())
        n = self.get("/nutrition/dishes/pho_bo").json()["nutrition"]
        self.assertEqual(n["data_quality"], "reference_proxy")
        self.assertNoOfficialNumbers(n)

    def test_missing_recipe_source_fails_closed(self):
        self.synthetic_bot_chien()
        sources = [s for s in self.dataset.sources if s.source_id != RECIPE_SOURCE_ID]
        ds = self.dataset.model_copy(update={"sources": sources})
        self.assertTrue(recipe_provenance_blockers(ds))
        self.assertEqual(publishable_dish(ds, "bot_chien").data_quality.value, "no_data")

    def test_client_cannot_claim_a_license_or_send_a_recipe(self):
        self.synthetic_bot_chien(verified=False)
        r = self.get("/nutrition/dishes/bot_chien", params={"recipe_verified": "true", "license": "verified"})
        self.assertFalse(r.json()["official"])
        for extra in ({"recipe_verified": True}, {"grams": {"rice_flour": 100}}, {"license": "CC0-1.0"}):
            with self.subTest(extra=extra):
                r = self.post("/nutrition/dishes/bot_chien/portion", json={"unit": "grams", "amount": 100, **extra})
                self.assertEqual(r.status_code, 422)

    def test_weighed_recipe_with_proxy_is_blocked(self):
        self.verify_recipe_source()
        self.weigh("bot_chien", {"rice_flour": 100, "cooking_oil": 10})
        self.use(self.build())
        n = self.get("/nutrition/dishes/bot_chien").json()["nutrition"]
        self.assertNoOfficialNumbers(n)
        self.assertIn(
            "ingredient cooking_oil: proxy match (a different food), not eligible for recipe_derived", n["blockers"]
        )

    def test_weighed_recipe_with_unmapped_is_blocked(self):
        self.verify_recipe_source()
        self.weigh("goi_cuon", {"rice_flour": 100, "perilla_raw": 5})
        self.use(self.build())
        n = self.get("/nutrition/dishes/goi_cuon").json()["nutrition"]
        self.assertNoOfficialNumbers(n)
        self.assertIn("ingredient perilla_raw: unmapped (no matching food record)", n["blockers"])

    def test_weighed_recipe_with_close_without_note_is_blocked(self):
        self.verify_recipe_source()
        self.weigh("bot_chien", {"rice_flour": 100, "soy_sauce": 10})
        self.use(self.build())
        n = self.get("/nutrition/dishes/bot_chien").json()["nutrition"]
        self.assertNoOfficialNumbers(n)
        self.assertIn("ingredient soy_sauce: close match without match_note", n["blockers"])

    def test_unlicensed_nutrient_source_is_blocked(self):
        self.synthetic_bot_chien()
        sid = self.dataset.ingredient("rice_flour").source_ref.source_id
        sources = [
            s.model_copy(update={"usable_for_values": False}) if s.source_id == sid else s for s in self.dataset.sources
        ]
        self.use(self.dataset.model_copy(update={"sources": sources}))
        n = self.get("/nutrition/dishes/bot_chien").json()["nutrition"]
        self.assertNoOfficialNumbers(n)
        self.assertTrue(any("not licensed for values" in b for b in n["blockers"]))

    def test_missing_nutrient_stays_null_never_zero(self):
        self.ingredient("rice_flour")["per_100g"] = _values(400, 10, 80, 2)
        self.ingredient("egg_raw")["per_100g"] = _values(150, 12, 1, None)  # fat unknown
        self.ingredient("water")["per_100g"] = _values(0, 0, 0, 0)
        self.weigh("bot_chien", {"rice_flour": 100, "egg_raw": 50, "water": 50})
        self.verify_recipe_source()
        self.use(self.build())
        r = self.get("/nutrition/dishes/bot_chien")
        n = r.json()["nutrition"]
        self.assertEqual(n["data_quality"], "recipe_derived")
        self.assertIsNone(n["per_100g"]["fat_g"])
        self.assertIsNone(n["per_serving"]["fat_g"])
        self.assertIn('"fat_g":null', r.text.replace(" ", ""))
        self.assertAlmostEqual(n["per_100g"]["energy_kcal"], 237.5)
        portion = self.post("/nutrition/dishes/bot_chien/portion", json={"unit": "grams", "amount": 100}).json()
        self.assertIsNone(portion["portion"]["nutrients"]["fat_g"])

    def test_portion_grams_size_m_and_unsupported_portions(self):
        self.synthetic_bot_chien()
        url = "/nutrition/dishes/bot_chien/portion"
        grams = self.post(url, json={"unit": "grams", "amount": 150}).json()
        self.assertTrue(grams["official"])
        self.assertEqual(grams["portion"]["portion_source"], "user_confirmed")
        self.assertAlmostEqual(grams["portion"]["nutrients"]["energy_kcal"], 356.25)
        m = self.post(url, json={"unit": "size", "size": "M"}).json()
        self.assertEqual(m["portion"]["grams"], 300)
        self.assertEqual(m["portion"]["portion_source"], "default_portion")
        self.assertAlmostEqual(m["portion"]["nutrients"]["energy_kcal"], 712.5)
        for body in ({"unit": "size", "size": "S"}, {"unit": "size", "size": "L"}, {"unit": "count", "amount": 2}):
            with self.subTest(body=body):
                p = self.post(url, json=body).json()["portion"]
                self.assertIsNone(p["nutrients"])
                self.assertIsNone(p["grams"])
                self.assertTrue(p["reason"])


class ValidationAndAuthTest(_ApiCase):
    URL = "/nutrition/dishes/pho_bo/portion"

    def test_invalid_portion_bodies_are_422(self):
        bad = [
            {},
            {"amount": 100},
            {"unit": "kg", "amount": 1},
            {"unit": "grams"},
            {"unit": "grams", "amount": 0},
            {"unit": "grams", "amount": -50},
            {"unit": "grams", "amount": 5000.5},
            {"unit": "grams", "amount": "abc"},
            {"unit": "grams", "amount": 100, "size": "M"},
            {"unit": "size"},
            {"unit": "size", "size": "XL"},
            {"unit": "size", "size": "M", "amount": 100},
            {"unit": "count"},
            {"unit": "count", "amount": 1.5},
            {"unit": "count", "amount": 51},
        ]
        for body in bad:
            with self.subTest(body=body):
                r = self.post(self.URL, json=body)
                self.assertEqual(r.status_code, 422, r.text)
                self.assertIn("detail", r.json())

    def test_non_finite_and_malformed_json_are_422(self):
        for raw in ('{"unit": "grams", "amount": NaN}', '{"unit": "grams", "amount": Infinity}', '{"unit": '):
            with self.subTest(raw=raw):
                r = self.client.post(self.URL, content=raw, headers={**HEADERS, "Content-Type": "application/json"})
                self.assertEqual(r.status_code, 422)

    def test_bad_query_flag_is_422(self):
        r = self.get("/nutrition/dishes/pho_bo", params={"include_reference_values": "maybe"})
        self.assertEqual(r.status_code, 422)

    def test_auth_required_on_every_route(self):
        routes = [
            ("get", "/nutrition/dishes", {}),
            ("get", "/nutrition/dishes/pho_bo", {}),
            ("post", self.URL, {"json": {"unit": "grams", "amount": 100}}),
            ("get", "/nutrition/ingredients/onion_raw", {}),
        ]
        for method, path, kw in routes:
            with self.subTest(path=path):
                no_key = getattr(self.client, method)(path, **kw)
                self.assertEqual(no_key.status_code, 401)
                wrong = getattr(self.client, method)(path, headers={"X-Internal-AI-Key": "wrong"}, **kw)
                self.assertEqual(wrong.status_code, 403)

    def test_startup_loads_the_real_dataset(self):
        with TestClient(nutrition_main.app) as client:  # runs the lifespan
            self.assertEqual(client.get("/").status_code, 200)

    def test_health_needs_no_key(self):
        body = self.client.get("/").json()
        self.assertEqual(body["dishes"], 5)
        self.assertFalse(body["recipe_provenance_verified"])


class IsolationTest(unittest.TestCase):
    def test_main_app_does_not_mount_nutrition_routes(self):
        paths = {getattr(r, "path", "") for r in main.app.routes}
        self.assertIn("/predict-food", paths)
        self.assertFalse(any(p.startswith("/nutrition") for p in paths))

    def test_nutrition_app_has_only_health_and_nutrition_routes(self):
        paths = {getattr(r, "path", "") for r in nutrition_main.app.routes}
        app_paths = {p for p in paths if not p.startswith(("/docs", "/redoc", "/openapi"))}
        self.assertEqual(
            app_paths,
            {
                "/",
                "/nutrition/dishes",
                "/nutrition/dishes/{dish_key}",
                "/nutrition/dishes/{dish_key}/portion",
                "/nutrition/ingredients/{ingredient_id}",
            },
        )

    def test_nutrition_app_does_not_load_business_a_or_heavy_modules(self):
        code = (
            "import sys, nutrition_main\n"
            "bad = ('main', 'torch', 'ultralytics', 'pymongo', 'pandas', 'cv2', "
            "'app.core.vision_service', 'app.core.nutrition_data', 'app.db.mongo')\n"
            "print([m for m in bad if m in sys.modules])\n"
        )
        out = subprocess.run(
            [sys.executable, "-c", code], cwd=REPO_ROOT, capture_output=True, text=True, timeout=120, check=True
        )
        self.assertEqual(out.stdout.strip().splitlines()[-1], "[]")

    def test_nutrition_requirements_are_a_subset_with_the_same_pins(self):
        def pins(name):
            lines = (REPO_ROOT / name).read_text(encoding="utf-8").splitlines()
            return dict(
                ln.split("==", 1) for ln in (x.strip() for x in lines) if ln and not ln.startswith(("#", "-r"))
            )

        main_pins, nutrition_pins = pins("requirements.txt"), pins("requirements-nutrition.txt")
        self.assertTrue(nutrition_pins)
        for pkg, version in nutrition_pins.items():
            with self.subTest(pkg=pkg):
                self.assertEqual(main_pins.get(pkg), version)

    def test_modal_apps_are_separate(self):
        nutrition = (REPO_ROOT / "modal_nutrition_app.py").read_text(encoding="utf-8")
        production = (REPO_ROOT / "modal_app.py").read_text(encoding="utf-8")
        self.assertIn('modal.App("gastrowise-ai-nutrition")', nutrition)
        self.assertIn('modal.App("gastrowise-ai")', production)
        self.assertNotIn("nutrition", production)
        self.assertNotIn("from main import", nutrition)
        self.assertNotIn("gastrowise-ai-secrets", nutrition)
        # Ships only app/, data/nutrition/ and nutrition_main.py, never the repo root (best.pt, yolo11m.pt).
        self.assertNotIn('add_local_dir("."', nutrition)
        self.assertIsNone(re.search(r"add_local_\w+\(\s*\"[^\"]*\.pt\"", nutrition))


if __name__ == "__main__":
    unittest.main()
