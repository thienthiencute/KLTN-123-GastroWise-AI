"""Server-side publication policy for the Nutrition API (AI Nutrition milestone N2b).

The N2a engine (`app.nutrition.engine`) computes; this module decides what the
API may publish. It adds no formula of its own: every number comes from
`analyze_dish()`, `lookup_ingredient()` or `portion_nutrients()`.

Rules added on top of the engine:

1. Recipe provenance gate (decision Q156). `dish_readiness()` checks the
   license of the nutrient source and the match quality of each ingredient,
   but not where the recipe grams come from. A dish is published as
   `recipe_derived` only if the server-managed source `team_weighed_recipes`
   in `data/nutrition/sources.json` is `verified` and `usable_for_values`.
   Until then a dish the engine rates `recipe_derived` is downgraded to
   `reference_proxy` (if it has a dish-level reference) or `no_data`, with no
   official numbers and an explicit blocker. The flag lives only in the
   server dataset: the API accepts no recipe, gram or license input from the
   client.
2. Ingredient numbers are published only when the ingredient is eligible for a
   recipe (licensed source AND `exact` or `close` with a note). `proxy`,
   `unmapped` and `close` without a note carry no numbers in the API, even
   though the engine lookup keeps the licensed proxy values internally.
3. Dish-level references (FNDDS, US recipes) carry numbers only when the caller
   asks (`include_reference_values=True`), always next to a notice that they
   are reference data, never in the official fields.
4. The label `available` is never used. Unknown stays `None`, never 0.
"""

from functools import lru_cache
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.nutrition.dataset import DataQuality, NutritionDataset, load_dataset
from app.nutrition.engine import (
    DishNutrition,
    IngredientLookup,
    PortionResult,
    analyze_dish,
    lookup_ingredient,
    portion_nutrients,
)
from app.nutrition.schemas import NutrientValues
from app.nutrition.sources import PortionSize, PortionUnit, VerificationStatus

RECIPE_SOURCE_ID = "team_weighed_recipes"
"""Source record that governs the provenance and license of team recipe grams."""

MAX_PORTION_GRAMS = 5000.0
MAX_PORTION_COUNT = 50

REFERENCE_NOTICE = (
    "Reference data only, not official nutrition for this dish: values describe a "
    "dish-level reference record (e.g. USDA FNDDS, a US recipe), which is a proxy "
    "for the Vietnamese dish. Show them labelled as reference, never as the dish's "
    "nutrition."
)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


@lru_cache(maxsize=1)
def cached_dataset() -> NutritionDataset:
    """The validated `data/nutrition/` dataset, loaded once per process."""
    return load_dataset()


def recipe_provenance_blockers(dataset: NutritionDataset) -> List[str]:
    """Why team recipe grams may not be published (Q156). Empty = allowed.

    Fails closed: a missing source record blocks too.
    """
    src = next((s for s in dataset.sources if s.source_id == RECIPE_SOURCE_ID), None)
    if src is None:
        return [f"recipe provenance: source {RECIPE_SOURCE_ID} is not in the dataset"]
    if src.verification is not VerificationStatus.VERIFIED or not src.usable_for_values:
        return [
            (
                f"recipe provenance: source {RECIPE_SOURCE_ID} (team recipe grams) has no "
                "verified origin and license yet (Q151/Q156)"
            )
        ]
    return []


def publishable_dish(
    dataset: NutritionDataset, dish_key: str, include_reference_values: bool = False
) -> DishNutrition:
    """`analyze_dish()` with the recipe provenance gate applied."""
    result = analyze_dish(dataset, dish_key, include_reference_values)
    if not result.found:
        return result
    gate = recipe_provenance_blockers(dataset)
    if not gate:
        return result
    blockers = list(dict.fromkeys(list(result.blockers) + gate))
    if result.data_quality is not DataQuality.RECIPE_DERIVED:
        return DishNutrition.model_validate({**result.model_dump(), "blockers": blockers})
    # Engine-ready but the grams are not publishable: drop every official number.
    return DishNutrition(
        dish_key=result.dish_key,
        found=True,
        data_quality=DataQuality.REFERENCE_PROXY if result.references else DataQuality.NO_DATA,
        blockers=blockers,
        match_notes=result.match_notes,
        references=result.references,
        recipe=result.recipe,
    )


# ---------------------------------------------------------------- responses


class IngredientResponse(_Frozen):
    """`ingredient.per_100g` is filled only when `official` is true."""

    ingredient: IngredientLookup
    official: bool


class DishResponse(_Frozen):
    nutrition: DishNutrition
    official: bool
    reference_values_included: bool
    reference_notice: Optional[str] = None

    @model_validator(mode="after")
    def _check(self) -> "DishResponse":
        if self.official is not (self.nutrition.data_quality is DataQuality.RECIPE_DERIVED):
            raise ValueError("official must be true exactly for recipe_derived results")
        if self.reference_values_included and not self.reference_notice:
            raise ValueError("reference values need the reference notice")
        return self


class DishSummary(_Frozen):
    dish_key: str
    model_class: Optional[str] = None
    name_vi: str
    name_en: str
    data_quality: DataQuality
    official: bool
    blockers: List[str] = Field(default_factory=list)


class DishListResponse(_Frozen):
    dishes: List[DishSummary]
    recipe_provenance_blockers: List[str] = Field(default_factory=list)


class PortionRequest(_Frozen):
    """A user portion. Only grams (user confirmed) and size M are computable today."""

    unit: PortionUnit
    amount: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)
    size: Optional[PortionSize] = None

    @model_validator(mode="after")
    def _check(self) -> "PortionRequest":
        if self.unit is PortionUnit.GRAMS:
            if self.amount is None or self.size is not None:
                raise ValueError("unit 'grams' needs amount (grams) and no size")
            if self.amount > MAX_PORTION_GRAMS:
                raise ValueError(f"amount must be <= {MAX_PORTION_GRAMS:g} grams")
        elif self.unit is PortionUnit.SIZE:
            if self.size is None or self.amount is not None:
                raise ValueError("unit 'size' needs size (S, M or L) and no amount")
        elif self.unit is PortionUnit.COUNT:
            if self.amount is None or self.size is not None:
                raise ValueError("unit 'count' needs amount (number of units) and no size")
            if self.amount != int(self.amount) or self.amount > MAX_PORTION_COUNT:
                raise ValueError(f"count must be a whole number between 1 and {MAX_PORTION_COUNT}")
        return self


class PortionResponse(_Frozen):
    dish_key: str
    data_quality: DataQuality
    official: bool
    portion: PortionResult
    blockers: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------- use cases


def ingredient_view(dataset: NutritionDataset, ingredient_id: str) -> IngredientResponse:
    lookup = lookup_ingredient(dataset, ingredient_id)
    official = lookup.found and lookup.eligible_for_recipe
    if not official:
        lookup = IngredientLookup.model_validate({**lookup.model_dump(), "per_100g": NutrientValues()})
    return IngredientResponse(ingredient=lookup, official=official)


def dish_view(
    dataset: NutritionDataset, dish_key: str, include_reference_values: bool = False
) -> DishResponse:
    result = publishable_dish(dataset, dish_key, include_reference_values)
    included = include_reference_values and any(r.per_100g is not None for r in result.references)
    return DishResponse(
        nutrition=result,
        official=result.data_quality is DataQuality.RECIPE_DERIVED,
        reference_values_included=included,
        reference_notice=REFERENCE_NOTICE if included else None,
    )


def dish_list(dataset: NutritionDataset) -> DishListResponse:
    summaries = []
    for dish in dataset.dishes:
        result = publishable_dish(dataset, dish.dish_key)
        summaries.append(
            DishSummary(
                dish_key=dish.dish_key,
                model_class=dish.model_class,
                name_vi=dish.name_vi,
                name_en=dish.name_en,
                data_quality=result.data_quality,
                official=result.data_quality is DataQuality.RECIPE_DERIVED,
                blockers=result.blockers,
            )
        )
    return DishListResponse(dishes=summaries, recipe_provenance_blockers=recipe_provenance_blockers(dataset))


def portion_view(dataset: NutritionDataset, dish_key: str, request: PortionRequest) -> PortionResponse:
    result = publishable_dish(dataset, dish_key)
    portion = portion_nutrients(result, request.unit, amount=request.amount, size=request.size)
    return PortionResponse(
        dish_key=result.dish_key,
        data_quality=result.data_quality,
        official=result.data_quality is DataQuality.RECIPE_DERIVED,
        portion=portion,
        blockers=result.blockers,
    )
