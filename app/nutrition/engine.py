"""Nutrition engine (AI Nutrition milestone N2a).

Pure computation over the N1 dataset (`app.nutrition.dataset`). No route, no
model, no I/O except what the caller passes in. Not used by the runtime
catalog (`catalog.EMPTY_CATALOG`) or by `/predict-food`.

What it does:
- `lookup_ingredient()`: one ingredient with its source, match quality, note
  and per-100 g values (values only from a licensed source).
- `analyze_dish()`: nutrients of a dish, labelled `recipe_derived`,
  `reference_proxy` or `no_data`.
- `portion_nutrients()`: scale a recipe-derived dish to grams or size M.

Rules:
- Numbers are computed ONLY for `recipe_derived` dishes, i.e. when
  `dish_readiness()` is empty: the team recipe is weighed and every ingredient
  is licensed and an `exact` match or a `close` match with a note. A `proxy`
  or `unmapped` ingredient blocks the whole dish.
- A dish-level reference (FNDDS, a US recipe) never yields official numbers.
  The dish stays `reference_proxy`; the reference values are only attached
  when the caller explicitly asks (`include_reference_values=True`, decision
  Q146 still open) and are kept apart from the official fields.
- No grams, ingredients or nutrient values are invented. Unknown is `None`,
  never zero: if one ingredient lacks a nutrient, that nutrient's total is
  `None`.
- No cooking yield or retention factor is applied (decision Q149 open): the
  recipe weight is the sum of the weighed line grams, in the state each
  ingredient entry declares.
"""

from typing import Dict, Iterable, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.nutrition.dataset import (
    DataQuality,
    DishEntry,
    FoodState,
    MatchQuality,
    NutritionDataset,
    RecipeStatus,
    SourceFoodRef,
    data_quality,
    dish_readiness,
    ingredient_blockers,
    recipe_match_notes,
)
from app.nutrition.schemas import NutrientValues
from app.nutrition.sources import PortionSize, PortionSource, PortionUnit, VerificationStatus

NUTRIENT_FIELDS: Tuple[str, ...] = ("energy_kcal", "protein_g", "carbs_g", "fat_g")

ASSUMPTION_NO_YIELD = (
    "no cooking yield or retention factor applied (Q149 open): recipe weight is "
    "the sum of the weighed ingredient grams, each in the state its entry declares"
)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceCitation(_Frozen):
    """Where a number comes from: the dataset and the record inside it."""

    source_id: str
    name: str
    license: str
    url: Optional[str] = None
    citation: Optional[str] = None
    verification: VerificationStatus
    usable_for_values: bool
    food_id: str
    food_code: Optional[str] = None
    description: str


class IngredientLookup(_Frozen):
    """One ingredient as the dataset knows it.

    `per_100g` is filled only when the ingredient is mapped to a licensed
    source. `eligible_for_recipe` says whether it may be part of a
    recipe-derived dish; a proxy can have licensed values and still be
    ineligible (license is not similarity).
    """

    ingredient_id: str
    found: bool
    name_vi: Optional[str] = None
    name_en: Optional[str] = None
    state: Optional[FoodState] = None
    match_quality: Optional[MatchQuality] = None
    match_note: Optional[str] = None
    source: Optional[SourceCitation] = None
    per_100g: NutrientValues = Field(default_factory=NutrientValues)
    eligible_for_recipe: bool = False
    blockers: List[str] = Field(default_factory=list)


class IngredientContribution(_Frozen):
    """Nutrients one weighed recipe line adds to a recipe-derived dish."""

    ingredient_id: str
    grams: float = Field(gt=0)
    match_quality: MatchQuality
    match_note: Optional[str] = None
    source: SourceCitation
    nutrients: NutrientValues


class DishReferenceInfo(_Frozen):
    """A dish-level reference (e.g. FNDDS). Never official numbers.

    `per_100g` and `portions` stay empty unless the caller opted in.
    """

    source: SourceCitation
    match_quality: MatchQuality
    match_note: str
    per_100g: Optional[NutrientValues] = None
    portions: Dict[str, float] = Field(default_factory=dict)


class RecipeProvenance(_Frozen):
    status: RecipeStatus
    measured_by: Optional[str] = None
    measured_on: Optional[str] = None


class DishNutrition(_Frozen):
    """Result of `analyze_dish()`.

    Invariants:
    - `recipe_derived`: no blockers, `per_100g` set, one contribution per
      recipe line, `recipe_grams` > 0.
    - `reference_proxy` / `no_data`: at least one blocker and NO official
      numbers (`per_100g`, `per_serving`, `contributions`, grams all empty).
    """

    dish_key: str
    found: bool
    data_quality: DataQuality
    blockers: List[str] = Field(default_factory=list)
    per_100g: Optional[NutrientValues] = None
    recipe_grams: Optional[float] = None
    serving_grams: Optional[float] = None
    per_serving: Optional[NutrientValues] = None
    contributions: List[IngredientContribution] = Field(default_factory=list)
    match_notes: Dict[str, str] = Field(default_factory=dict)
    references: List[DishReferenceInfo] = Field(default_factory=list)
    recipe: Optional[RecipeProvenance] = None
    assumptions: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> "DishNutrition":
        official = (self.per_100g, self.per_serving, self.recipe_grams, self.serving_grams)
        if self.data_quality is DataQuality.RECIPE_DERIVED:
            if self.blockers:
                raise ValueError("recipe_derived result must not have blockers")
            if self.per_100g is None or not self.contributions or not self.recipe_grams:
                raise ValueError("recipe_derived result needs per_100g, contributions and recipe_grams")
        else:
            if not self.blockers:
                raise ValueError(f"{self.data_quality.value} result needs at least one blocker")
            if any(v is not None for v in official) or self.contributions:
                raise ValueError(f"{self.data_quality.value} result must not carry official numbers")
        return self


class PortionResult(_Frozen):
    """Nutrients for one portion, or `None` with the reason it cannot be given."""

    dish_key: str
    unit: PortionUnit
    amount: Optional[float] = None
    size: Optional[PortionSize] = None
    grams: Optional[float] = None
    portion_source: Optional[PortionSource] = None
    nutrients: Optional[NutrientValues] = None
    reason: Optional[str] = None


def _citation(dataset: NutritionDataset, ref: SourceFoodRef) -> SourceCitation:
    src = dataset.source(ref.source_id)
    return SourceCitation(
        source_id=src.source_id,
        name=src.name,
        license=src.license,
        url=src.url,
        citation=src.citation,
        verification=src.verification,
        usable_for_values=src.usable_for_values,
        food_id=ref.food_id,
        food_code=ref.food_code,
        description=ref.description,
    )


def scale(per_100g: NutrientValues, grams: float) -> NutrientValues:
    """Nutrients in `grams` of a food. `None` stays `None`."""
    if grams is None or grams <= 0:
        raise ValueError("grams must be > 0")
    factor = grams / 100.0
    return NutrientValues(
        **{f: (None if getattr(per_100g, f) is None else getattr(per_100g, f) * factor) for f in NUTRIENT_FIELDS}
    )


def per_100g_of(total: NutrientValues, total_grams: float) -> NutrientValues:
    """Normalize nutrients of `total_grams` of food to 100 g. `None` stays `None`."""
    if total_grams is None or total_grams <= 0:
        raise ValueError("total_grams must be > 0")
    return NutrientValues(
        **{f: (None if getattr(total, f) is None else getattr(total, f) * 100.0 / total_grams) for f in NUTRIENT_FIELDS}
    )


def sum_nutrients(items: Iterable[NutrientValues]) -> NutrientValues:
    """Field-wise sum. A field is `None` if any item lacks it (never 0)."""
    items = list(items)
    if not items:
        raise ValueError("nothing to sum")
    totals: Dict[str, Optional[float]] = {}
    for f in NUTRIENT_FIELDS:
        values = [getattr(v, f) for v in items]
        totals[f] = None if any(v is None for v in values) else sum(values)
    return NutrientValues(**totals)


def lookup_ingredient(dataset: NutritionDataset, ingredient_id: str) -> IngredientLookup:
    """Exact-id lookup of one ingredient. Unknown ids return `found=False`."""
    ing = next((i for i in dataset.ingredients if i.ingredient_id == ingredient_id), None)
    if ing is None:
        return IngredientLookup(
            ingredient_id=ingredient_id,
            found=False,
            blockers=[f"ingredient {ingredient_id}: not in dataset"],
        )
    citation = _citation(dataset, ing.source_ref) if ing.source_ref is not None else None
    licensed = citation is not None and citation.usable_for_values
    blockers = ingredient_blockers(dataset, ingredient_id)
    return IngredientLookup(
        ingredient_id=ing.ingredient_id,
        found=True,
        name_vi=ing.name_vi,
        name_en=ing.name_en,
        state=ing.state,
        match_quality=ing.match_quality,
        match_note=ing.match_note,
        source=citation,
        per_100g=ing.per_100g if licensed else NutrientValues(),
        eligible_for_recipe=not blockers,
        blockers=blockers,
    )


def _references(
    dataset: NutritionDataset, dish: DishEntry, include_values: bool
) -> List[DishReferenceInfo]:
    out = []
    for ref in dish.references:
        citation = _citation(dataset, ref.source_ref)
        show = include_values and citation.usable_for_values
        out.append(
            DishReferenceInfo(
                source=citation,
                match_quality=ref.match_quality,
                match_note=ref.match_note,
                per_100g=ref.per_100g if show else None,
                portions=dict(ref.portions) if show else {},
            )
        )
    return out


def analyze_dish(
    dataset: NutritionDataset, dish_key: str, include_reference_values: bool = False
) -> DishNutrition:
    """Nutrients of one dish with an explicit quality label.

    Official numbers (`per_100g`, `per_serving`) exist only for
    `recipe_derived`. Anything else returns the blocking reasons instead.
    """
    dish = next((d for d in dataset.dishes if d.dish_key == dish_key), None)
    if dish is None:
        return DishNutrition(
            dish_key=dish_key,
            found=False,
            data_quality=DataQuality.NO_DATA,
            blockers=[f"dish {dish_key}: not in dataset"],
        )

    recipe = dish.team_recipe
    common = dict(
        dish_key=dish.dish_key,
        found=True,
        match_notes=recipe_match_notes(dataset, dish.dish_key),
        references=_references(dataset, dish, include_reference_values),
        recipe=RecipeProvenance(
            status=recipe.status, measured_by=recipe.measured_by, measured_on=recipe.measured_on
        ),
    )
    blockers = dish_readiness(dataset, dish.dish_key)
    quality = data_quality(dataset, dish.dish_key)
    if blockers:
        return DishNutrition(data_quality=quality, blockers=blockers, **common)

    # Ready: weighed recipe, every ingredient licensed and exact/close+note.
    contributions = []
    for line in recipe.lines:
        ing = dataset.ingredient(line.ingredient_id)
        contributions.append(
            IngredientContribution(
                ingredient_id=ing.ingredient_id,
                grams=line.grams,
                match_quality=ing.match_quality,
                match_note=ing.match_note,
                source=_citation(dataset, ing.source_ref),
                nutrients=scale(ing.per_100g, line.grams),
            )
        )
    recipe_grams = sum(c.grams for c in contributions)
    total = sum_nutrients(c.nutrients for c in contributions)
    per_100g = per_100g_of(total, recipe_grams)
    return DishNutrition(
        data_quality=quality,
        per_100g=per_100g,
        recipe_grams=recipe_grams,
        serving_grams=recipe.serving_grams,
        per_serving=scale(per_100g, recipe.serving_grams),
        contributions=contributions,
        assumptions=[ASSUMPTION_NO_YIELD],
        **common,
    )


def portion_nutrients(
    result: DishNutrition,
    unit: PortionUnit,
    amount: Optional[float] = None,
    size: Optional[PortionSize] = None,
) -> PortionResult:
    """Nutrients for a user portion of a recipe-derived dish.

    - grams: `amount` grams (user confirmed).
    - size: only M, equal to the weighed `serving_grams`; S and L need weighed
      sizes the dataset does not have yet.
    - count: needs a weighed unit weight (e.g. one roll) the dataset does not
      have yet.
    Never guesses a weight: unsupported portions return `nutrients=None` and a
    reason.
    """
    base = dict(dish_key=result.dish_key, unit=unit, amount=amount, size=size)
    if result.data_quality is not DataQuality.RECIPE_DERIVED or result.per_100g is None:
        return PortionResult(reason=f"dish is {result.data_quality.value}: no official numbers", **base)

    if unit is PortionUnit.GRAMS:
        if amount is None or amount <= 0:
            raise ValueError("grams portion needs amount > 0")
        return PortionResult(
            grams=amount,
            portion_source=PortionSource.USER_CONFIRMED,
            nutrients=scale(result.per_100g, amount),
            **base,
        )
    if unit is PortionUnit.SIZE:
        if size is None:
            raise ValueError("size portion needs size")
        if size is PortionSize.M and result.serving_grams:
            return PortionResult(
                grams=result.serving_grams,
                portion_source=PortionSource.DEFAULT_PORTION,
                nutrients=scale(result.per_100g, result.serving_grams),
                **base,
            )
        return PortionResult(reason=f"no weighed weight for size {size.value}", **base)
    if unit is PortionUnit.COUNT:
        if amount is None or amount <= 0:
            raise ValueError("count portion needs amount > 0")
        return PortionResult(reason="no weighed unit weight for this dish", **base)
    raise ValueError(f"unsupported portion unit {unit!r}")


def analyze_all(dataset: NutritionDataset, include_reference_values: bool = False) -> List[DishNutrition]:
    """`analyze_dish()` for every dish in dataset order."""
    return [analyze_dish(dataset, d.dish_key, include_reference_values) for d in dataset.dishes]
