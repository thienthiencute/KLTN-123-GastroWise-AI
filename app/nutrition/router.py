"""HTTP routes of the Nutrition API (AI Nutrition milestone N2b).

Mounted only by the separate app `nutrition_main.py` (Modal app
`gastrowise-ai-nutrition`, see `modal_nutrition_app.py`), never by `main.py`:
`/predict-food` and the rest of the production AI service do not change.

Every route needs the internal service key (`X-Internal-AI-Key`), like the
other AI routes; callers are server-side (Core BE proxy in N3), not browsers.
The routes only shape HTTP input and output: all rules live in
`app.nutrition.service` and all numbers in `app.nutrition.engine`.
"""

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.core.auth import verify_internal_ai_key
from app.nutrition.dataset import NutritionDataset
from app.nutrition.service import (
    DishListResponse,
    DishResponse,
    IngredientResponse,
    PortionRequest,
    PortionResponse,
    cached_dataset,
    dish_list,
    dish_view,
    ingredient_view,
    portion_view,
)

ID_PATTERN = r"^[a-z0-9_]{1,64}$"

router = APIRouter(
    prefix="/nutrition",
    tags=["AI Nutrition"],
    dependencies=[Depends(verify_internal_ai_key)],
)


def get_nutrition_dataset() -> NutritionDataset:
    """Dependency so tests can swap the dataset; production reads data/nutrition/."""
    return cached_dataset()


def _known_dish(dataset: NutritionDataset, dish_key: str) -> None:
    if not any(d.dish_key == dish_key for d in dataset.dishes):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"dish {dish_key}: not in dataset")


@router.get("/dishes", response_model=DishListResponse)
def list_dishes(dataset: NutritionDataset = Depends(get_nutrition_dataset)) -> DishListResponse:
    return dish_list(dataset)


@router.get("/dishes/{dish_key}", response_model=DishResponse)
def get_dish(
    dish_key: str = Path(..., pattern=ID_PATTERN),
    include_reference_values: bool = Query(
        False, description="Attach dish-level reference (FNDDS proxy) values, labelled as reference."
    ),
    dataset: NutritionDataset = Depends(get_nutrition_dataset),
) -> DishResponse:
    _known_dish(dataset, dish_key)
    return dish_view(dataset, dish_key, include_reference_values)


@router.post("/dishes/{dish_key}/portion", response_model=PortionResponse)
def get_portion(
    request: PortionRequest,
    dish_key: str = Path(..., pattern=ID_PATTERN),
    dataset: NutritionDataset = Depends(get_nutrition_dataset),
) -> PortionResponse:
    _known_dish(dataset, dish_key)
    return portion_view(dataset, dish_key, request)


@router.get("/ingredients/{ingredient_id}", response_model=IngredientResponse)
def get_ingredient(
    ingredient_id: str = Path(..., pattern=ID_PATTERN),
    dataset: NutritionDataset = Depends(get_nutrition_dataset),
) -> IngredientResponse:
    if not any(i.ingredient_id == ingredient_id for i in dataset.ingredients):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"ingredient {ingredient_id}: not in dataset"
        )
    return ingredient_view(dataset, ingredient_id)
