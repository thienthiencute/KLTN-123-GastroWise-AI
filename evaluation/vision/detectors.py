"""Detector adapters for the offline benchmark.

Each adapter loads lazily and returns `Box` predictions in pixel xyxy with the
dataset's class names, so every model is scored by the same metric code.

- `YoloAdapter`: ultralytics (already a dependency of this service).
- `RfDetrAdapter`: optional. The `rfdetr` package (Apache-2.0) is NOT a
  dependency of this repository and is not installed by CI. The adapter only
  imports it when used; without it, `load()` raises `AdapterUnavailable`.
  It has not been run against a real RF-DETR checkpoint yet (see
  docs/ai/AI_NUTRITION_N0.md before using it).
"""

import importlib
from typing import Callable, List, Optional, Sequence

from PIL import Image

from evaluation.vision.detection_metrics import Box


class AdapterUnavailable(RuntimeError):
    """The detector's optional package or weights are missing."""


class DetectorAdapter:
    name = "base"

    def load(self) -> None:
        raise NotImplementedError

    def predict(self, image: Image.Image) -> List[Box]:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"name": self.name}


class YoloAdapter(DetectorAdapter):
    name = "yolo"

    def __init__(self, weights: str, class_names: Sequence[str], conf: float = 0.001,
                 iou: float = 0.7, imgsz: int = 640):
        self.weights = weights
        self.class_names = list(class_names)
        self.conf = conf
        self.iou = iou
        self.imgsz = imgsz
        self._model = None

    def load(self) -> None:
        try:
            ultralytics = importlib.import_module("ultralytics")
        except ImportError as exc:
            raise AdapterUnavailable("ultralytics is not installed") from exc
        self._model = ultralytics.YOLO(self.weights)
        model_names = getattr(self._model, "names", None)
        if isinstance(model_names, dict) and model_names:
            ordered = [model_names[i] for i in sorted(model_names)]
            if ordered != self.class_names:
                raise ValueError(
                    f"model classes {ordered} do not match dataset classes {self.class_names}"
                )

    def predict(self, image: Image.Image) -> List[Box]:
        if self._model is None:
            raise RuntimeError("call load() first")
        results = self._model(image, conf=self.conf, iou=self.iou, imgsz=self.imgsz,
                              verbose=False)
        boxes: List[Box] = []
        for result in results or []:
            for box in result.boxes or []:
                coords = box.xyxy[0].tolist()
                boxes.append(Box(
                    class_name=self.class_names[int(box.cls)],
                    bbox=(coords[0], coords[1], coords[2], coords[3]),
                    confidence=float(box.conf),
                ))
        return boxes

    def describe(self) -> dict:
        return {"name": self.name, "weights": self.weights, "conf": self.conf,
                "iou": self.iou, "imgsz": self.imgsz}


class RfDetrAdapter(DetectorAdapter):
    """RF-DETR via the optional `rfdetr` package.

    `class_names` maps the checkpoint's class ids to dataset names, in id
    order. RF-DETR checkpoints fine-tuned from COCO-format data may use an id
    offset; pass `class_id_offset` so that `class_id - offset` indexes
    `class_names`. Verify both on a few images before trusting a run.
    """

    name = "rfdetr"

    def __init__(self, weights: str, class_names: Sequence[str], variant: str = "RFDETRBase",
                 threshold: float = 0.001, class_id_offset: int = 0,
                 importer: Optional[Callable[[str], object]] = None):
        self.weights = weights
        self.class_names = list(class_names)
        self.variant = variant
        self.threshold = threshold
        self.class_id_offset = class_id_offset
        self._importer = importer or importlib.import_module
        self._model = None

    def load(self) -> None:
        try:
            module = self._importer("rfdetr")
        except ImportError as exc:
            raise AdapterUnavailable(
                "rfdetr is not installed; it is intentionally not a dependency of this "
                "repository (install it only in a separate benchmark environment)"
            ) from exc
        model_cls = getattr(module, self.variant, None)
        if model_cls is None:
            raise AdapterUnavailable(f"rfdetr has no model class {self.variant!r}")
        self._model = model_cls(pretrain_weights=self.weights)

    def predict(self, image: Image.Image) -> List[Box]:
        if self._model is None:
            raise RuntimeError("call load() first")
        detections = self._model.predict(image, threshold=self.threshold)
        boxes: List[Box] = []
        for coords, conf, cls_id in zip(detections.xyxy, detections.confidence,
                                        detections.class_id):
            idx = int(cls_id) - self.class_id_offset
            if not 0 <= idx < len(self.class_names):
                continue
            boxes.append(Box(
                class_name=self.class_names[idx],
                bbox=(float(coords[0]), float(coords[1]), float(coords[2]), float(coords[3])),
                confidence=float(conf),
            ))
        return boxes

    def describe(self) -> dict:
        return {"name": self.name, "weights": self.weights, "variant": self.variant,
                "threshold": self.threshold, "class_id_offset": self.class_id_offset}
