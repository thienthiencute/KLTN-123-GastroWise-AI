"""Pure post-processing of detector output for AI Nutrition.

Independent from `app.core.vision_service` (business A keeps its own logic:
conf=0.25, single 0.45 threshold on the top box). Nothing here runs a model.

Decision Q138: items are never merged across images; the user deselects
duplicates. Grouping below only happens inside one image.
"""

from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.nutrition.schemas import DetectedItem

BBox = Tuple[float, float, float, float]


def iou(a: BBox, b: BBox) -> float:
    """Intersection over union of two (x1, y1, x2, y2) boxes."""
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _sorted(items: Iterable[DetectedItem]) -> List[DetectedItem]:
    # Deterministic order: image, then confidence desc, then class, then position.
    return sorted(items, key=lambda d: (d.image_index, -d.confidence, d.class_name, d.bbox))


def filter_by_class_threshold(
    items: Iterable[DetectedItem],
    default_threshold: float,
    per_class: Optional[Mapping[str, float]] = None,
) -> List[DetectedItem]:
    """Keep each box whose confidence reaches its own class threshold."""
    if not 0 <= default_threshold <= 1:
        raise ValueError("default_threshold must be within [0, 1]")
    per_class = per_class or {}
    for name, value in per_class.items():
        if not 0 <= value <= 1:
            raise ValueError(f"threshold for {name!r} must be within [0, 1]")
    return _sorted(
        d for d in items if d.confidence >= per_class.get(d.class_name, default_threshold)
    )


def suppress_cross_class_duplicates(
    items: Iterable[DetectedItem], iou_threshold: float = 0.7
) -> List[DetectedItem]:
    """Drop a box that overlaps a more confident box of ANY class in the same image.

    YOLO NMS is per class, so one dish can come back as two classes. Boxes in
    different images are never compared.
    """
    if not 0 < iou_threshold <= 1:
        raise ValueError("iou_threshold must be within (0, 1]")
    kept: List[DetectedItem] = []
    for item in _sorted(items):
        if all(
            k.image_index != item.image_index or iou(k.bbox, item.bbox) < iou_threshold
            for k in kept
        ):
            kept.append(item)
    return kept


def group_countable(
    items: Sequence[DetectedItem], countable_classes: Iterable[str]
) -> List[Dict[str, object]]:
    """Group items per image: countable classes (e.g. spring rolls) become one
    entry with a count, other classes stay one entry per box."""
    countable = set(countable_classes)
    groups: List[Dict[str, object]] = []
    index: Dict[Tuple[int, str], Dict[str, object]] = {}
    for item in _sorted(items):
        if item.class_name in countable:
            key = (item.image_index, item.class_name)
            group = index.get(key)
            if group is None:
                group = {
                    "image_index": item.image_index,
                    "class_name": item.class_name,
                    "count": 0,
                    "items": [],
                }
                index[key] = group
                groups.append(group)
            group["count"] += 1
            group["items"].append(item)
        else:
            groups.append({
                "image_index": item.image_index,
                "class_name": item.class_name,
                "count": 1,
                "items": [item],
            })
    return groups
