"""
Unit tests for `evaluation.nutrition.fdc_extract` (N1).

Uses tiny synthetic FDC files with the real column/field layout. No network,
no real FDC dump needed.
"""

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from evaluation.nutrition.fdc_extract import (
    FNDDS_SOURCE,
    SR_LEGACY_SOURCE,
    load_fndds,
    load_sr_legacy,
    main,
    sync,
)


def _csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_ALL)
        w.writerow(header)
        w.writerows(rows)


def _make_sr(d: Path):
    _csv(d / "food.csv", ["fdc_id", "data_type", "description", "food_category_id", "publication_date"], [
        ["170000", "sr_legacy_food", "Onions, raw", "11", "2019-04-01"],
        ["999", "sr_legacy_food", "Other", "11", "2019-04-01"],
    ])
    _csv(d / "sr_legacy_food.csv", ["fdc_id", "NDB_number"], [["170000", "11282"], ["999", "1"]])
    _csv(d / "food_nutrient.csv", ["id", "fdc_id", "nutrient_id", "amount"], [
        ["1", "170000", "1008", "40.0"],
        ["2", "170000", "1003", "1.1"],
        ["3", "170000", "1005", "9.34"],
        ["4", "170000", "1004", "0.1"],
        ["5", "170000", "1079", "1.7"],  # fiber: ignored
        ["6", "999", "1008", "1"],
    ])


def _make_fndds(path: Path):
    def n(num, amount):
        return {"nutrient": {"number": num}, "amount": amount}

    food = {
        "fdcId": 2707124,
        "foodCode": 28310330,
        "description": "Soup, pho, with meat",
        "foodNutrients": [n("208", 77.0), n("203", 5.81), n("205", 5.6), n("204", 3.33), n("291", 0.4)],
        "foodPortions": [
            {"portionDescription": "1 cup", "gramWeight": 245},
            {"portionDescription": "Quantity not specified", "gramWeight": 245},
            {"portionDescription": "broken", "gramWeight": 0},
        ],
        "inputFoods": [
            {"sequenceNumber": 2, "ingredientCode": 20134, "ingredientDescription": "Rice noodles, cooked", "ingredientWeight": 20},
            {"sequenceNumber": 1, "ingredientCode": 14411, "ingredientDescription": "Water", "ingredientWeight": 50},
        ],
    }
    path.write_text(json.dumps({"SurveyFoods": [food]}), encoding="utf-8")


def _dataset():
    ingredients = {"schema_version": 1, "ingredients": [
        {"ingredient_id": "onion_raw", "source_ref": {"source_id": SR_LEGACY_SOURCE, "food_id": "170000",
                                                      "food_code": None, "description": "x"},
         "per_100g": {"energy_kcal": None, "protein_g": None, "carbs_g": None, "fat_g": None}},
        {"ingredient_id": "cha_lua", "source_ref": None,
         "per_100g": {"energy_kcal": None, "protein_g": None, "carbs_g": None, "fat_g": None}},
    ]}
    dishes = {"schema_version": 1, "dishes": [{"dish_key": "pho_bo", "references": [{
        "source_ref": {"source_id": FNDDS_SOURCE, "food_id": "2707124", "food_code": None, "description": "x"},
        "per_100g": {}, "portions": {},
        "recipe": [{"source_food_code": "20134", "description": "x", "grams": 1, "ingredient_id": "banh_pho"}],
    }]}]}
    return ingredients, dishes


class LoadersTest(unittest.TestCase):
    def test_sr_legacy_reads_four_macros_and_ndb(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_sr(Path(tmp))
            rec = load_sr_legacy(Path(tmp), {"170000"})
        self.assertEqual(list(rec), ["170000"])
        self.assertEqual(rec["170000"]["food_code"], "11282")
        self.assertEqual(rec["170000"]["per_100g"],
                         {"energy_kcal": 40.0, "protein_g": 1.1, "carbs_g": 9.34, "fat_g": 0.1})

    def test_fndds_reads_macros_portions_and_ordered_recipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "survey.json")
            _make_fndds(p)
            rec = load_fndds(p)["2707124"]
        self.assertEqual(rec["food_code"], "28310330")
        self.assertEqual(rec["per_100g"]["energy_kcal"], 77.0)
        self.assertEqual(rec["portions"], {"1 cup": 245.0})
        self.assertEqual([r["source_food_code"] for r in rec["recipe"]], ["14411", "20134"])

    def test_missing_nutrient_stays_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            _make_sr(Path(tmp))
            _csv(Path(tmp, "food_nutrient.csv"), ["id", "fdc_id", "nutrient_id", "amount"],
                 [["1", "170000", "1008", "40.0"]])
            rec = load_sr_legacy(Path(tmp), {"170000"})
        self.assertIsNone(rec["170000"]["per_100g"]["fat_g"])


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        (base / "sr").mkdir()
        _make_sr(base / "sr")
        _make_fndds(base / "survey.json")
        self.records = {
            SR_LEGACY_SOURCE: load_sr_legacy(base / "sr"),
            FNDDS_SOURCE: load_fndds(base / "survey.json"),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_fill_copies_values_and_keeps_mapping_decisions(self):
        ing, dishes = _dataset()
        diffs = sync(ing, dishes, self.records)
        self.assertTrue(diffs)
        onion = ing["ingredients"][0]
        self.assertEqual(onion["per_100g"]["energy_kcal"], 40.0)
        self.assertEqual(onion["source_ref"]["description"], "Onions, raw")
        self.assertIsNone(ing["ingredients"][1]["source_ref"])  # unmapped untouched
        ref = dishes["dishes"][0]["references"][0]
        self.assertEqual(ref["per_100g"]["fat_g"], 3.33)
        links = {r["source_food_code"]: r["ingredient_id"] for r in ref["recipe"]}
        self.assertEqual(links, {"14411": None, "20134": "banh_pho"})
        self.assertEqual(sync(ing, dishes, self.records), [])  # idempotent

    def test_check_reports_a_tampered_value(self):
        ing, dishes = _dataset()
        sync(ing, dishes, self.records)
        ing["ingredients"][0]["per_100g"]["energy_kcal"] = 41.0
        diffs = sync(ing, dishes, self.records)
        self.assertEqual(len(diffs), 1)
        self.assertIn("onion_raw", diffs[0])

    def test_missing_food_is_reported(self):
        ing, dishes = _dataset()
        ing["ingredients"][0]["source_ref"]["food_id"] = "123"
        diffs = sync(ing, dishes, self.records)
        self.assertTrue(any("not found" in d for d in diffs))

    def test_cli_check_and_fill(self):
        base = Path(self.tmp.name)
        data = base / "data"
        data.mkdir()
        ing, dishes = _dataset()
        (data / "ingredients.json").write_text(json.dumps(ing), encoding="utf-8")
        (data / "dishes.json").write_text(json.dumps(dishes), encoding="utf-8")
        args = ["--data-dir", str(data), "--sr-legacy-dir", str(base / "sr"), "--fndds-json", str(base / "survey.json")]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--check"] + args), 1)
            self.assertEqual(main(["--fill"] + args), 0)
            self.assertEqual(main(["--check"] + args), 0)


if __name__ == "__main__":
    unittest.main()
