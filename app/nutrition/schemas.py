"""Validated data models for AI Nutrition (not exposed over HTTP in N0)."""

from typing import List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.nutrition.sources import (
    NutritionSource,
    NutritionStatus,
    RecognitionSource,
    VerificationStatus,
)


class DataSourceRef(BaseModel):
    """Reference to the dataset or measurement a value comes from."""

    model_config = ConfigDict(frozen=True)

    source_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    license: str = Field(min_length=1)
    url: Optional[str] = None
    citation: Optional[str] = None
    verification: VerificationStatus


class NutrientValues(BaseModel):
    """Nutrient amounts. `None` means unknown, never zero."""

    model_config = ConfigDict(frozen=True)

    energy_kcal: Optional[float] = Field(default=None, ge=0)
    protein_g: Optional[float] = Field(default=None, ge=0)
    carbs_g: Optional[float] = Field(default=None, ge=0)
    fat_g: Optional[float] = Field(default=None, ge=0)

    def is_empty(self) -> bool:
        return all(
            v is None for v in (self.energy_kcal, self.protein_g, self.carbs_g, self.fat_g)
        )


class NutritionLookupResult(BaseModel):
    """Result of looking up one dish.

    Invariants:
    - `no_data`: every value is None, source is `unknown`, no references.
    - `available`: at least one value, a known source and at least one
      VERIFIED reference. Unverified data can never become `available`.
    """

    model_config = ConfigDict(frozen=True)

    dish_key: str = Field(min_length=1)
    status: NutritionStatus
    values: NutrientValues = Field(default_factory=NutrientValues)
    source: NutritionSource = NutritionSource.UNKNOWN
    references: List[DataSourceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_invariants(self) -> "NutritionLookupResult":
        if self.status is NutritionStatus.NO_DATA:
            if not self.values.is_empty():
                raise ValueError("no_data result must not carry nutrient values")
            if self.source is not NutritionSource.UNKNOWN:
                raise ValueError("no_data result must have source 'unknown'")
            if self.references:
                raise ValueError("no_data result must not carry references")
        else:
            if self.values.is_empty():
                raise ValueError("available result needs at least one nutrient value")
            if self.source is NutritionSource.UNKNOWN:
                raise ValueError("available result needs a known source")
            if not any(r.verification is VerificationStatus.VERIFIED for r in self.references):
                raise ValueError("available result needs at least one verified reference")
        return self

    @classmethod
    def no_data(cls, dish_key: str) -> "NutritionLookupResult":
        return cls(dish_key=dish_key, status=NutritionStatus.NO_DATA)


class DetectedItem(BaseModel):
    """One recognized food item in one image."""

    model_config = ConfigDict(frozen=True)

    class_name: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    bbox: Tuple[float, float, float, float]
    image_index: int = Field(default=0, ge=0)
    recognition_source: RecognitionSource = RecognitionSource.MODEL

    @model_validator(mode="after")
    def _check_bbox(self) -> "DetectedItem":
        x1, y1, x2, y2 = self.bbox
        if x2 < x1 or y2 < y1:
            raise ValueError("bbox must be (x1, y1, x2, y2) with x2 >= x1 and y2 >= y1")
        return self
