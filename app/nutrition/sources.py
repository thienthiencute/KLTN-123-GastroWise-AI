"""Provenance enums for AI Nutrition: every number must say where it came from."""

from enum import Enum


class RecognitionSource(str, Enum):
    """Who decided which dish an item is."""

    MODEL = "model"
    USER_SELECTED = "user_selected"


class PortionUnit(str, Enum):
    """How the user expresses a portion (decision Q137: S/M/L, grams, unit count)."""

    SIZE = "size"
    GRAMS = "grams"
    COUNT = "count"


class PortionSize(str, Enum):
    S = "S"
    M = "M"
    L = "L"


class PortionSource(str, Enum):
    """Where a portion amount came from.

    There is intentionally no `ai_estimated` value: portion estimation from
    images is out of scope until a weighed segmentation benchmark exists.
    """

    DEFAULT_PORTION = "default_portion"
    COUNT_BASED = "count_based"
    USER_CONFIRMED = "user_confirmed"


class NutritionSource(str, Enum):
    """How nutrient values were obtained."""

    RECIPE_DERIVED = "recipe_derived"
    REFERENCED = "referenced"
    UNKNOWN = "unknown"


class VerificationStatus(str, Enum):
    """Whether a data source has a verified origin and license."""

    VERIFIED = "verified"
    UNVERIFIED = "unverified"


class NutritionStatus(str, Enum):
    AVAILABLE = "available"
    NO_DATA = "no_data"
