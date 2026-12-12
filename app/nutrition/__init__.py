"""
AI Nutrition foundation (business B), milestone N0.

This package is deliberately isolated from business A (image-based food
recommendation, `POST /predict-food`):

- It is NOT mounted by the production app (`main.py`, Modal app `gastrowise-ai`).
  Since N2b its routes are served only by the separate app `nutrition_main.py`
  (Modal app `gastrowise-ai-nutrition`, `modal_nutrition_app.py`).
- It must NOT import `app.core.nutrition_data` (hand-written, unverified
  values) or `app.core.vision_service` (the business A pipeline), and must
  not import `app.api`. Enforced by `tests/test_nutrition_foundation.py`.
- Missing nutrition data is represented as `status="no_data"` with every
  value `None`. There is no default calorie value anywhere in this package.

Modules:
- `sources`: enums for recognition, portion and nutrition provenance.
- `schemas`: validated data models (nutrient values, source references,
  lookup results, detected items).
- `detections`: pure post-processing of detector output (per-class
  thresholds, cross-class duplicate suppression, countable grouping).
- `image_io`: safe image decoding for the future multi-image API.
- `catalog`: nutrition lookup that returns `no_data` when a dish has no
  verified, sourced entry.
- `dataset` (N1): schema and validator for the source-tracked data in
  `data/nutrition/`. Not used by the catalog or any route yet.
- `engine` (N2a): pure nutrition computation over the dataset (ingredient
  lookup, recipe-derived per 100 g / per serving, portions) with an explicit
  `recipe_derived` / `reference_proxy` / `no_data` label. No route, not used
  by the catalog.
- `service` (N2b): what the API may publish: recipe provenance gate (Q156),
  no numbers for ineligible ingredients, reference values only on request.
- `router` (N2b): HTTP routes `/nutrition/*` (internal key required).
"""
