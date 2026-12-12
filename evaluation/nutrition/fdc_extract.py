"""Fill or check `data/nutrition/*.json` values from official USDA FDC dumps.

Every nutrient number in the N1 dataset is copied by this script from the
public FoodData Central downloads (CC0 1.0), never typed by hand:

- SR Legacy CSV (04/2018): FoodData_Central_sr_legacy_food_csv_2018-04.zip
- FNDDS 2021-2023 JSON (10/2024): FoodData_Central_survey_food_json_2024-10-31.zip

Download both from https://fdc.nal.usda.gov/download-datasets and unzip them
OUTSIDE the repository, then:

    python -m evaluation.nutrition.fdc_extract --check \
        --sr-legacy-dir /path/FoodData_Central_sr_legacy_food_csv_2018-04 \
        --fndds-json /path/surveyDownload.json

`--fill` rewrites the values in place (only `per_100g`, descriptions, food
codes, portions and reference recipes; mapping decisions are never changed).
No network access and no API key are needed.
"""

import argparse
import copy
import csv
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

SR_LEGACY_SOURCE = "usda_fdc_sr_legacy_2018_04"
FNDDS_SOURCE = "usda_fdc_fndds_2021_2023"

# FDC nutrient ids (SR Legacy CSV) and nutrient numbers (FNDDS JSON).
SR_NUTRIENT_IDS = {"1008": "energy_kcal", "1003": "protein_g", "1005": "carbs_g", "1004": "fat_g"}
FNDDS_NUTRIENT_NUMBERS = {"208": "energy_kcal", "203": "protein_g", "205": "carbs_g", "204": "fat_g"}
NUTRIENT_KEYS = ("energy_kcal", "protein_g", "carbs_g", "fat_g")


def _empty_values() -> Dict[str, Optional[float]]:
    return {k: None for k in NUTRIENT_KEYS}


def load_sr_legacy(csv_dir: Path, wanted: Optional[set] = None) -> Dict[str, dict]:
    """fdc_id -> {description, food_code (NDB number), per_100g}."""
    csv_dir = Path(csv_dir)
    out: Dict[str, dict] = {}
    with open(csv_dir / "food.csv", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["data_type"] != "sr_legacy_food":
                continue
            if wanted is not None and row["fdc_id"] not in wanted:
                continue
            out[row["fdc_id"]] = {
                "description": row["description"],
                "food_code": None,
                "per_100g": _empty_values(),
            }
    with open(csv_dir / "sr_legacy_food.csv", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["fdc_id"] in out:
                out[row["fdc_id"]]["food_code"] = row["NDB_number"]
    with open(csv_dir / "food_nutrient.csv", newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            key = SR_NUTRIENT_IDS.get(row["nutrient_id"])
            if key and row["fdc_id"] in out:
                out[row["fdc_id"]]["per_100g"][key] = float(row["amount"])
    return out


def load_fndds(json_path: Path, wanted: Optional[set] = None) -> Dict[str, dict]:
    """fdc_id -> {description, food_code, per_100g, portions, recipe}."""
    with open(json_path, encoding="utf-8") as fh:
        foods = json.load(fh)["SurveyFoods"]
    out: Dict[str, dict] = {}
    for food in foods:
        fdc_id = str(food["fdcId"])
        if wanted is not None and fdc_id not in wanted:
            continue
        values = _empty_values()
        for n in food.get("foodNutrients", []):
            key = FNDDS_NUTRIENT_NUMBERS.get(str(n["nutrient"]["number"]))
            if key and n.get("amount") is not None:
                values[key] = float(n["amount"])
        portions = {
            p["portionDescription"]: float(p["gramWeight"])
            for p in food.get("foodPortions", [])
            if p.get("gramWeight") and p["portionDescription"] != "Quantity not specified"
        }
        recipe = [
            {
                "source_food_code": str(i["ingredientCode"]),
                "description": i["ingredientDescription"],
                "grams": float(i["ingredientWeight"]),
            }
            for i in sorted(food.get("inputFoods", []), key=lambda i: i.get("sequenceNumber", 0))
        ]
        out[fdc_id] = {
            "description": food["description"],
            "food_code": str(food["foodCode"]),
            "per_100g": values,
            "portions": portions,
            "recipe": recipe,
        }
    return out


def _wanted_ids(ingredients: dict, dishes: dict) -> Dict[str, set]:
    wanted: Dict[str, set] = {}
    refs = [i["source_ref"] for i in ingredients["ingredients"] if i.get("source_ref")]
    refs += [r["source_ref"] for d in dishes["dishes"] for r in d.get("references", [])]
    for ref in refs:
        wanted.setdefault(ref["source_id"], set()).add(str(ref["food_id"]))
    return wanted


def sync(ingredients: dict, dishes: dict, records: Dict[str, Dict[str, dict]]) -> List[str]:
    """Copy source values into the dataset dicts (in place); return the diffs."""
    diffs: List[str] = []

    def lookup(ref: dict, where: str) -> Optional[dict]:
        rec = records.get(ref["source_id"], {}).get(str(ref["food_id"]))
        if rec is None:
            diffs.append(f"{where}: {ref['source_id']} food {ref['food_id']} not found in dump")
        return rec

    def put(obj: dict, key: str, value, where: str) -> None:
        if obj.get(key) != value:
            diffs.append(f"{where}.{key}: {obj.get(key)!r} -> {value!r}")
            # deep copy: the dataset must never alias the loaded source records
            obj[key] = copy.deepcopy(value)

    for ing in ingredients["ingredients"]:
        ref = ing.get("source_ref")
        if not ref:
            continue
        where = f"ingredient {ing['ingredient_id']}"
        rec = lookup(ref, where)
        if rec is None:
            continue
        put(ref, "description", rec["description"], where)
        put(ref, "food_code", rec["food_code"], where)
        put(ing, "per_100g", rec["per_100g"], where)

    for dish in dishes["dishes"]:
        for n, dref in enumerate(dish.get("references", [])):
            where = f"dish {dish['dish_key']} reference {n}"
            rec = lookup(dref["source_ref"], where)
            if rec is None:
                continue
            put(dref["source_ref"], "description", rec["description"], where)
            put(dref["source_ref"], "food_code", rec["food_code"], where)
            put(dref, "per_100g", rec["per_100g"], where)
            put(dref, "portions", rec.get("portions", {}), where)
            links = {ln["source_food_code"]: ln.get("ingredient_id") for ln in dref.get("recipe", [])}
            recipe = []
            for line in rec.get("recipe", []):
                line = dict(line)
                line["ingredient_id"] = links.get(line["source_food_code"])
                recipe.append(line)
            put(dref, "recipe", recipe, where)
    return diffs


def _write(path: Path, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="report differences, exit 1 if any")
    mode.add_argument("--fill", action="store_true", help="rewrite values from the dumps")
    parser.add_argument("--data-dir", type=Path, default=Path("data/nutrition"))
    parser.add_argument("--sr-legacy-dir", type=Path, required=True)
    parser.add_argument("--fndds-json", type=Path, required=True)
    args = parser.parse_args(argv)

    ing_path, dish_path = args.data_dir / "ingredients.json", args.data_dir / "dishes.json"
    ingredients = json.loads(ing_path.read_text(encoding="utf-8"))
    dishes = json.loads(dish_path.read_text(encoding="utf-8"))
    wanted = _wanted_ids(ingredients, dishes)
    records = {
        SR_LEGACY_SOURCE: load_sr_legacy(args.sr_legacy_dir, wanted.get(SR_LEGACY_SOURCE, set())),
        FNDDS_SOURCE: load_fndds(args.fndds_json, wanted.get(FNDDS_SOURCE, set())),
    }
    unknown = set(wanted) - set(records)
    if unknown:
        print(f"unsupported sources: {sorted(unknown)}", file=sys.stderr)
        return 2
    diffs = sync(ingredients, dishes, records)
    for d in diffs:
        print(d)
    if args.fill:
        _write(ing_path, ingredients)
        _write(dish_path, dishes)
        print(f"filled {len(diffs)} field(s)")
        return 0
    print("OK: dataset matches the FDC dumps" if not diffs else f"{len(diffs)} difference(s)")
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
