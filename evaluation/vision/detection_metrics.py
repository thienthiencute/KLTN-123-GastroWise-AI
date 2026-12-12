"""Detector-agnostic detection metrics.

Implemented here instead of calling `ultralytics val` so that YOLO and
RF-DETR are scored by exactly the same code. Two styles:

- `coco`: confidence-ordered greedy matching, 101-point step interpolation
  (pycocotools convention). Stricter; primary number for comparisons.
- `ultralytics`: port of ultralytics' IoU-priority matching and trapezoidal
  AP, so results line up with `ultralytics val` (which also differs by rect
  batching, so small gaps remain).
"""

from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

BBox = Tuple[float, float, float, float]
IOU_THRESHOLDS = tuple(round(0.5 + 0.05 * i, 2) for i in range(10))


@dataclass(frozen=True)
class Box:
    class_name: str
    bbox: BBox
    confidence: float = 1.0


@dataclass
class ImageRecord:
    image_id: str
    ground_truth: List[Box] = field(default_factory=list)
    predictions: List[Box] = field(default_factory=list)


def iou(a: BBox, b: BBox) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def parse_yolo_label_file(path: Path, width: int, height: int,
                          class_names: Sequence[str]) -> List[Box]:
    """YOLO txt (class cx cy w h, normalized) -> pixel xyxy boxes."""
    boxes: List[Box] = []
    if not path.is_file():
        return boxes
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        parts = line.split()
        if not parts:
            continue
        if len(parts) != 5:
            raise ValueError(f"{path}:{line_no}: expected 5 values, got {len(parts)}")
        cls_id = int(parts[0])
        if not 0 <= cls_id < len(class_names):
            raise ValueError(f"{path}:{line_no}: class id {cls_id} out of range")
        cx, cy, w, h = (float(v) for v in parts[1:])
        boxes.append(Box(
            class_name=class_names[cls_id],
            bbox=((cx - w / 2) * width, (cy - h / 2) * height,
                  (cx + w / 2) * width, (cy + h / 2) * height),
        ))
    return boxes


METRIC_STYLES = ("coco", "ultralytics")


def _match_coco(preds: List[Tuple[float, BBox]], gts: List[BBox], t: float) -> List[bool]:
    """Confidence order; each prediction takes the best unmatched GT."""
    matched = [False] * len(gts)
    out: List[bool] = []
    for _conf, bbox in preds:
        best_iou, best_idx = 0.0, -1
        for idx, gt in enumerate(gts):
            if not matched[idx]:
                overlap = iou(bbox, gt)
                if overlap > best_iou:
                    best_iou, best_idx = overlap, idx
        hit = best_idx >= 0 and best_iou >= t - 1e-12
        if hit:
            matched[best_idx] = True
        out.append(hit)
    return out


def _match_ultralytics(preds: List[Tuple[float, BBox]], gts: List[BBox], t: float) -> List[bool]:
    """Port of ultralytics `match_predictions`: pairs sorted by IoU desc, one
    pair per prediction, then one per GT keeping the lowest prediction index
    (predictions are in confidence order)."""
    pairs = [(iou(p[1], g), gi, pi) for pi, p in enumerate(preds) for gi, g in enumerate(gts)]
    pairs = [x for x in pairs if x[0] >= t - 1e-12]
    pairs.sort(key=lambda x: -x[0])
    seen_pred, by_pred = set(), []
    for overlap, gi, pi in pairs:
        if pi not in seen_pred:
            seen_pred.add(pi)
            by_pred.append((overlap, gi, pi))
    by_pred.sort(key=lambda x: x[2])
    seen_gt, out = set(), [False] * len(preds)
    for _overlap, gi, pi in by_pred:
        if gi not in seen_gt:
            seen_gt.add(gi)
            out[pi] = True
    return out


def _interp(x: float, xp: List[float], fp: List[float]) -> float:
    """numpy.interp for non-decreasing xp."""
    j = bisect_right(xp, x) - 1
    if j < 0:
        return fp[0]
    if j >= len(xp) - 1:
        return fp[-1]
    if xp[j + 1] == xp[j]:
        return fp[j]
    return fp[j] + (fp[j + 1] - fp[j]) * (x - xp[j]) / (xp[j + 1] - xp[j])


def _ap_from_curve(precisions: List[float], recalls: List[float], style: str) -> float:
    if style == "coco":
        env = list(precisions)
        for i in range(len(env) - 2, -1, -1):
            env[i] = max(env[i], env[i + 1])
        total = 0.0
        for step in range(101):
            r = step / 100
            total += next((p for p, rc in zip(env, recalls) if rc >= r - 1e-12), 0.0)
        return total / 101
    # ultralytics compute_ap: sentinels, precision envelope, 101-point
    # linear interpolation, trapezoidal integration (a perfect detector scores 0.995).
    mrec = [0.0] + list(recalls) + [1.0]
    mpre = [1.0] + list(precisions) + [0.0]
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    xs = [i / 100 for i in range(101)]
    ys = [_interp(x, mrec, mpre) for x in xs]
    return sum((ys[i] + ys[i + 1]) / 2 * (xs[i + 1] - xs[i]) for i in range(100))


def average_precision(records: Sequence[ImageRecord], class_name: str,
                      iou_threshold: float, style: str = "coco") -> Optional[float]:
    """AP for one class at one IoU threshold; None when the class has no GT."""
    if style not in METRIC_STYLES:
        raise ValueError(f"style must be one of {METRIC_STYLES}")
    matcher = _match_coco if style == "coco" else _match_ultralytics
    n_gt = 0
    scored: List[Tuple[float, bool]] = []
    for rec in records:
        gts = [g.bbox for g in rec.ground_truth if g.class_name == class_name]
        n_gt += len(gts)
        preds = sorted(((p.confidence, p.bbox) for p in rec.predictions
                        if p.class_name == class_name), key=lambda x: -x[0])
        hits = matcher(preds, gts, iou_threshold)
        scored.extend((conf, hit) for (conf, _bbox), hit in zip(preds, hits))
    if n_gt == 0:
        return None

    scored.sort(key=lambda x: -x[0])
    tp_cum = fp_cum = 0
    precisions: List[float] = []
    recalls: List[float] = []
    for _conf, hit in scored:
        if hit:
            tp_cum += 1
        else:
            fp_cum += 1
        precisions.append(tp_cum / (tp_cum + fp_cum))
        recalls.append(tp_cum / n_gt)
    if not scored:
        return 0.0
    return _ap_from_curve(precisions, recalls, style)


def evaluate(records: Sequence[ImageRecord], class_names: Sequence[str],
             style: str = "coco") -> Dict[str, object]:
    per_class: Dict[str, Dict[str, Optional[float]]] = {}
    ap50_values: List[float] = []
    ap_values: List[float] = []
    for name in class_names:
        aps = [average_precision(records, name, t, style) for t in IOU_THRESHOLDS]
        if aps[0] is None:
            per_class[name] = {"ap50": None, "ap50_95": None, "gt_boxes": 0}
            continue
        ap50 = aps[0]
        ap50_95 = sum(aps) / len(aps)
        ap50_values.append(ap50)
        ap_values.append(ap50_95)
        per_class[name] = {
            "ap50": ap50,
            "ap50_95": ap50_95,
            "gt_boxes": sum(1 for r in records for g in r.ground_truth if g.class_name == name),
        }
    return {
        "map50": sum(ap50_values) / len(ap50_values) if ap50_values else None,
        "map50_95": sum(ap_values) / len(ap_values) if ap_values else None,
        "per_class": per_class,
    }


def business_a_top1(records: Sequence[ImageRecord], threshold: float = 0.45) -> Dict[str, object]:
    """Mimic business A's decision: top box accepted if confidence >= threshold.

    `correct`: accepted and its class is among the image's GT classes.
    `rejected`: no box reaches the threshold (A answers "not recognized").
    """
    total = correct = wrong = rejected = 0
    for rec in records:
        if not rec.ground_truth:
            continue
        total += 1
        top = max(rec.predictions, key=lambda p: p.confidence, default=None)
        if top is None or top.confidence < threshold:
            rejected += 1
        elif top.class_name in {g.class_name for g in rec.ground_truth}:
            correct += 1
        else:
            wrong += 1
    return {
        "threshold": threshold,
        "images": total,
        "correct": correct,
        "wrong": wrong,
        "rejected": rejected,
        "accuracy": correct / total if total else None,
    }


def percentile(values: Sequence[float], q: float) -> Optional[float]:
    """Linear-interpolated percentile, q in [0, 100]."""
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q / 100
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)
