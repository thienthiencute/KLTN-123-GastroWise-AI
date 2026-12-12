"""Nutrition lookup for AI Nutrition.

N0 ships an EMPTY catalog: no dish has verified, sourced data yet (decision
Q119: Vietnamese food composition table 2007 + USDA FDC, license verified and
cited, prepared in N1). Every lookup therefore returns `no_data`.

The legacy dict `app.core.nutrition_data` (and its 450 kcal default) is
unverified and is never used here.
"""

from typing import Dict, Iterable, Optional

from app.nutrition.schemas import NutritionLookupResult
from app.nutrition.sources import NutritionStatus


def normalize_dish_key(value: str) -> str:
    return " ".join(value.strip().lower().replace("_", " ").replace("-", " ").split())


class NutritionCatalog:
    """Exact-key lookup. No fuzzy or substring matching: a wrong dish is worse
    than `no_data`."""

    def __init__(self, entries: Optional[Iterable[NutritionLookupResult]] = None):
        self._entries: Dict[str, NutritionLookupResult] = {}
        for entry in entries or ():
            if entry.status is not NutritionStatus.AVAILABLE:
                raise ValueError("catalog entries must be 'available'")
            key = normalize_dish_key(entry.dish_key)
            if key in self._entries:
                raise ValueError(f"duplicate catalog entry {key!r}")
            self._entries[key] = entry

    def __len__(self) -> int:
        return len(self._entries)

    def lookup(self, dish_key: str) -> NutritionLookupResult:
        key = normalize_dish_key(dish_key or "")
        if not key:
            raise ValueError("dish_key must not be empty")
        return self._entries.get(key) or NutritionLookupResult.no_data(key)


EMPTY_CATALOG = NutritionCatalog()
