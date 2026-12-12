"""Nutrition dataset preparation (AI Nutrition milestone N1).

Schema, loader and validation for the source-tracked nutrition data kept in
`data/nutrition/` (sources, ingredient mapping, dishes and recipes).

This module does NOT feed the runtime catalog: `catalog.EMPTY_CATALOG` stays
empty and no route reads these files. A dish only becomes a catalog candidate
when `dish_readiness()` returns no blocking reason, i.e. the team has weighed
the recipe (decision Q120) and every ingredient comes from a verified, licensed
source AND is an `exact` match or a `close` match with a note (never `proxy` or
`unmapped`). A license only says numbers may be used, not that they describe
the food. Nothing in N1 meets that bar.

Rules enforced here:
- every nutrient number is per 100 g edible portion and points at a source
  record (`source_id` + identifier in that source);
- only sources with a verified license (`usable_for_values=True`) may carry
  numbers; the Vietnamese food composition table 2007 is listed but not usable
  until its license is confirmed;
- unknown is `None`, never zero, and there is no default value.
"""

import json
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.nutrition.schemas import NutrientValues
from app.nutrition.sources import VerificationStatus

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "nutrition"
SCHEMA_VERSION = 1


class EntryKind(str, Enum):
    """Raw/single ingredient versus a prepared, multi-ingredient dish."""

    INGREDIENT = "ingredient"
    PREPARED_DISH = "prepared_dish"


class FoodState(str, Enum):
    RAW = "raw"
    COOKED = "cooked"
    PROCESSED = "processed"


class MatchQuality(str, Enum):
    """How well a source record represents the Vietnamese food.

    - exact: same food and state.
    - close: same food, minor difference (cut, grade, variety).
    - proxy: a different but nutritionally similar food (e.g. US recipe of a
      Vietnamese dish, Western pate for Vietnamese pate).
    - unmapped: no suitable record; values stay None.
    """

    EXACT = "exact"
    CLOSE = "close"
    PROXY = "proxy"
    UNMAPPED = "unmapped"


class RecipeStatus(str, Enum):
    PENDING_WEIGHING = "pending_weighing"
    WEIGHED = "weighed"


class DataQuality(str, Enum):
    """Overall quality label shown with a dish (lowest to highest)."""

    NO_DATA = "no_data"
    REFERENCE_PROXY = "reference_proxy"
    RECIPE_DERIVED = "recipe_derived"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceRecord(_Frozen):
    source_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    publisher: str = Field(min_length=1)
    release: Optional[str] = None
    license: str = Field(min_length=1)
    license_url: Optional[str] = None
    license_evidence: str = Field(min_length=1)
    url: Optional[str] = None
    download_url: Optional[str] = None
    download_sha256: Optional[str] = None
    citation: Optional[str] = None
    verification: VerificationStatus
    usable_for_values: bool
    checked_on: str = Field(min_length=10)
    notes: Optional[str] = None

    @model_validator(mode="after")
    def _usable_needs_verified(self) -> "SourceRecord":
        if self.usable_for_values and self.verification is not VerificationStatus.VERIFIED:
            raise ValueError(f"source {self.source_id!r}: only verified sources may carry values")
        return self


class SourceFoodRef(_Frozen):
    """Pointer to one food record inside a source dataset."""

    source_id: str = Field(min_length=1)
    food_id: str = Field(min_length=1)
    food_code: Optional[str] = None
    description: str = Field(min_length=1)


class IngredientEntry(_Frozen):
    ingredient_id: str = Field(min_length=1, pattern=r"^[a-z0-9_]+$")
    name_vi: str = Field(min_length=1)
    name_en: str = Field(min_length=1)
    aliases_vi: List[str] = Field(default_factory=list)
    state: FoodState
    source_ref: Optional[SourceFoodRef] = None
    match_quality: MatchQuality
    match_note: Optional[str] = None
    per_100g: NutrientValues = Field(default_factory=NutrientValues)

    @model_validator(mode="after")
    def _check_mapping(self) -> "IngredientEntry":
        if self.match_quality is MatchQuality.UNMAPPED:
            if self.source_ref is not None or not self.per_100g.is_empty():
                raise ValueError(f"{self.ingredient_id}: unmapped ingredient must have no source and no values")
        else:
            if self.source_ref is None:
                raise ValueError(f"{self.ingredient_id}: mapped ingredient needs source_ref")
            if self.per_100g.is_empty():
                raise ValueError(f"{self.ingredient_id}: mapped ingredient needs per_100g values")
        if self.match_quality is MatchQuality.PROXY and not self.match_note:
            raise ValueError(f"{self.ingredient_id}: proxy match needs match_note")
        return self


class ReferenceRecipeLine(_Frozen):
    """One line of a recipe published by a source (e.g. FNDDS inputFoods)."""

    source_food_code: str = Field(min_length=1)
    description: str = Field(min_length=1)
    grams: float = Field(gt=0)
    ingredient_id: Optional[str] = None


class DishReference(_Frozen):
    """A dish-level record from a licensed source, used as a reference/proxy."""

    source_ref: SourceFoodRef
    match_quality: MatchQuality
    match_note: str = Field(min_length=1)
    per_100g: NutrientValues
    portions: Dict[str, float] = Field(default_factory=dict)
    recipe: List[ReferenceRecipeLine] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "DishReference":
        if self.match_quality is MatchQuality.UNMAPPED:
            raise ValueError("a dish reference cannot be 'unmapped'")
        if self.per_100g.is_empty():
            raise ValueError("a dish reference needs per_100g values")
        if any(g <= 0 for g in self.portions.values()):
            raise ValueError("portion weights must be > 0")
        return self


class TeamRecipeLine(_Frozen):
    ingredient_id: str = Field(min_length=1)
    grams: Optional[float] = Field(default=None, gt=0)
    note: Optional[str] = None


class TeamRecipe(_Frozen):
    """Recipe the team weighs itself (Q120). Grams stay None until weighed."""

    status: RecipeStatus
    composition_basis: str = Field(min_length=1)
    lines: List[TeamRecipeLine] = Field(min_length=1)
    serving_grams: Optional[float] = Field(default=None, gt=0)
    measured_by: Optional[str] = None
    measured_on: Optional[str] = None

    @model_validator(mode="after")
    def _check(self) -> "TeamRecipe":
        weighed = [ln.grams is not None for ln in self.lines]
        if self.status is RecipeStatus.PENDING_WEIGHING:
            if any(weighed) or self.serving_grams is not None:
                raise ValueError("a pending recipe must not carry grams (no invented quantities)")
        else:
            if not all(weighed) or self.serving_grams is None:
                raise ValueError("a weighed recipe needs grams on every line and serving_grams")
            if not self.measured_by or not self.measured_on:
                raise ValueError("a weighed recipe needs measured_by and measured_on")
        return self


class DishEntry(_Frozen):
    dish_key: str = Field(min_length=1, pattern=r"^[a-z0-9_]+$")
    model_class: Optional[str] = None
    name_vi: str = Field(min_length=1)
    name_en: str = Field(min_length=1)
    aliases_vi: List[str] = Field(default_factory=list)
    kind: EntryKind = EntryKind.PREPARED_DISH
    variant_note: Optional[str] = None
    references: List[DishReference] = Field(default_factory=list)
    team_recipe: TeamRecipe


class NutritionDataset(_Frozen):
    schema_version: int
    sources: List[SourceRecord]
    ingredients: List[IngredientEntry]
    dishes: List[DishEntry]

    @model_validator(mode="after")
    def _cross_check(self) -> "NutritionDataset":
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version {self.schema_version}")
        sources = _unique({s.source_id: s for s in self.sources}, self.sources, "source")
        ingredients = _unique(
            {i.ingredient_id: i for i in self.ingredients}, self.ingredients, "ingredient"
        )
        _unique({d.dish_key: d for d in self.dishes}, self.dishes, "dish")

        def check_ref(ref: SourceFoodRef, where: str) -> None:
            src = sources.get(ref.source_id)
            if src is None:
                raise ValueError(f"{where}: unknown source {ref.source_id!r}")
            if not src.usable_for_values:
                raise ValueError(f"{where}: source {ref.source_id!r} is not usable for values")

        for ing in self.ingredients:
            if ing.source_ref is not None:
                check_ref(ing.source_ref, f"ingredient {ing.ingredient_id}")
        for dish in self.dishes:
            for ref in dish.references:
                check_ref(ref.source_ref, f"dish {dish.dish_key}")
                for line in ref.recipe:
                    if line.ingredient_id and line.ingredient_id not in ingredients:
                        raise ValueError(f"dish {dish.dish_key}: unknown ingredient {line.ingredient_id!r}")
            for line in dish.team_recipe.lines:
                if line.ingredient_id not in ingredients:
                    raise ValueError(f"dish {dish.dish_key}: unknown ingredient {line.ingredient_id!r}")
        return self

    def source(self, source_id: str) -> SourceRecord:
        return {s.source_id: s for s in self.sources}[source_id]

    def ingredient(self, ingredient_id: str) -> IngredientEntry:
        return {i.ingredient_id: i for i in self.ingredients}[ingredient_id]


def _unique(index: dict, items: list, label: str) -> dict:
    if len(index) != len(items):
        raise ValueError(f"duplicate {label} id")
    return index


def load_dataset(data_dir: Optional[Path] = None) -> NutritionDataset:
    """Load and validate `sources.json`, `ingredients.json`, `dishes.json`."""
    base = Path(data_dir) if data_dir else DEFAULT_DATA_DIR

    def read(name: str) -> dict:
        with open(base / name, encoding="utf-8") as fh:
            return json.load(fh)

    src, ing, dishes = read("sources.json"), read("ingredients.json"), read("dishes.json")
    versions = {src.get("schema_version"), ing.get("schema_version"), dishes.get("schema_version")}
    if len(versions) != 1:
        raise ValueError(f"data files disagree on schema_version: {sorted(map(str, versions))}")
    return NutritionDataset(
        schema_version=versions.pop(),
        sources=src["sources"],
        ingredients=ing["ingredients"],
        dishes=dishes["dishes"],
    )


RECIPE_ELIGIBLE_MATCHES = frozenset({MatchQuality.EXACT, MatchQuality.CLOSE})
"""Match qualities an ingredient may have inside a recipe-derived dish.

`proxy` (a different food) and `unmapped` (no record) are never eligible, and a
`close` match is eligible only with a `match_note` saying what differs.
"""


def _dish(dataset: NutritionDataset, dish_key: str) -> DishEntry:
    dish = next((d for d in dataset.dishes if d.dish_key == dish_key), None)
    if dish is None:
        raise KeyError(dish_key)
    return dish


def ingredient_blockers(dataset: NutritionDataset, ingredient_id: str) -> List[str]:
    """Reasons an ingredient cannot be used in a recipe-derived dish.

    Two independent checks: a licensed source says the numbers may be used, the
    match quality says whether they describe this food. Passing one does not
    imply the other.
    """
    ing = dataset.ingredient(ingredient_id)
    reasons: List[str] = []
    if ing.source_ref is not None and not dataset.source(ing.source_ref.source_id).usable_for_values:
        reasons.append(f"ingredient {ingredient_id}: source {ing.source_ref.source_id} is not licensed for values")
    if ing.match_quality is MatchQuality.UNMAPPED:
        reasons.append(f"ingredient {ingredient_id}: unmapped (no matching food record)")
    elif ing.match_quality is MatchQuality.PROXY:
        reasons.append(f"ingredient {ingredient_id}: proxy match (a different food), not eligible for recipe_derived")
    elif ing.match_quality is MatchQuality.CLOSE and not ing.match_note:
        reasons.append(f"ingredient {ingredient_id}: close match without match_note")
    return reasons


def dish_readiness(dataset: NutritionDataset, dish_key: str) -> List[str]:
    """Reasons why a dish cannot yet become a recipe-derived catalog entry.

    Empty list = ready: the team recipe is weighed and every ingredient is
    licensed and an `exact` match, or a `close` match with a note. Only the
    team recipe counts. Dish-level references (e.g. FNDDS) and their recipe
    lines never make a dish ready; whether a reference may be shown is a
    separate decision (Q146).
    """
    recipe = _dish(dataset, dish_key).team_recipe
    reasons: List[str] = []
    if recipe.status is not RecipeStatus.WEIGHED:
        reasons.append("team recipe not weighed")
    for line in recipe.lines:
        reasons.extend(ingredient_blockers(dataset, line.ingredient_id))
    return list(dict.fromkeys(reasons))


def recipe_match_notes(dataset: NutritionDataset, dish_key: str) -> Dict[str, str]:
    """`match_note` of every team-recipe ingredient that has one, by id.

    Keeps the explanation of `close` matches next to a recipe-derived dish so
    the difference from the Vietnamese food is not lost downstream.
    """
    notes: Dict[str, str] = {}
    for line in _dish(dataset, dish_key).team_recipe.lines:
        ing = dataset.ingredient(line.ingredient_id)
        if ing.match_note:
            notes[ing.ingredient_id] = ing.match_note
    return notes


def data_quality(dataset: NutritionDataset, dish_key: str) -> DataQuality:
    """Quality label of a dish.

    `recipe_derived` only through `dish_readiness()` (team recipe). A dish-level
    reference, whatever its match quality, gives at most `reference_proxy`.
    """
    dish = _dish(dataset, dish_key)
    if not dish_readiness(dataset, dish_key):
        return DataQuality.RECIPE_DERIVED
    if dish.references:
        return DataQuality.REFERENCE_PROXY
    return DataQuality.NO_DATA
