"""Offline detector benchmark: accuracy, latency and peak RAM on one dataset split.

Example (writes JSON outside the repository):
    python -m evaluation.vision.benchmark_detectors --detector yolo \
        --weights best.pt --data data.yaml --split test \
        --output /tmp/yolo-test.json

    python -m evaluation.vision.benchmark_detectors --detector rfdetr \
        --weights /path/rfdetr-finetuned.pth --rfdetr-variant RFDETRBase \
        --data data.yaml --split test --output /tmp/rfdetr-test.json

Read-only on the dataset: it never writes label caches. It does not call any
API, database or deployed service, and never touches the serving model.
Run each detector in its own process so peak RSS is comparable.
"""

import argparse
import json
import platform
import resource
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from PIL import Image

from evaluation.vision.detection_metrics import (
    ImageRecord,
    business_a_top1,
    evaluate,
    parse_yolo_label_file,
    percentile,
)
from evaluation.vision.detectors import DetectorAdapter, RfDetrAdapter, YoloAdapter

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def peak_rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes, Linux reports kilobytes.
    return usage / (1024 * 1024) if sys.platform == "darwin" else usage / 1024


def load_dataset_config(data_yaml: Path) -> Dict[str, object]:
    import yaml

    config = yaml.safe_load(data_yaml.read_text(encoding="utf-8"))
    names = config["names"]
    if isinstance(names, dict):
        names = [names[i] for i in sorted(names)]
    root = Path(config.get("path") or ".")
    if not root.is_absolute():
        root = (data_yaml.parent / root).resolve()
    return {"root": root, "names": list(names), "splits": config}


def split_dirs(config: Dict[str, object], split: str):
    key = {"valid": "val"}.get(split, split)
    rel = config["splits"].get(key)
    if not rel:
        raise ValueError(f"split {split!r} not found in data.yaml")
    images_dir = Path(config["root"]) / rel
    labels_dir = Path(str(images_dir).replace("/images", "/labels"))
    return images_dir, labels_dir


def clahe_preprocess(image: Image.Image) -> Image.Image:
    """Same CLAHE as business A, imported read-only (no behaviour change)."""
    from app.core.vision_service import preprocess_image_clahe

    return preprocess_image_clahe(image)


def run_benchmark(adapter: DetectorAdapter, images_dir: Path, labels_dir: Path,
                  class_names: Sequence[str], preprocess: Optional[Callable] = None,
                  warmup: int = 3, limit: Optional[int] = None) -> Dict[str, object]:
    image_paths = sorted(p for p in images_dir.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
    if limit:
        image_paths = image_paths[:limit]
    if not image_paths:
        raise ValueError(f"no images in {images_dir}")

    rss_before_load = peak_rss_mb()
    load_start = time.perf_counter()
    adapter.load()
    load_seconds = time.perf_counter() - load_start

    def prepare(path: Path) -> Image.Image:
        with Image.open(path) as img:
            image = img.convert("RGB")
        return preprocess(image) if preprocess else image

    for path in image_paths[:warmup]:
        adapter.predict(prepare(path))

    records: List[ImageRecord] = []
    latencies_ms: List[float] = []
    for path in image_paths:
        image = prepare(path)
        start = time.perf_counter()
        predictions = adapter.predict(image)
        latencies_ms.append((time.perf_counter() - start) * 1000)
        records.append(ImageRecord(
            image_id=path.name,
            ground_truth=parse_yolo_label_file(labels_dir / f"{path.stem}.txt",
                                               image.width, image.height, class_names),
            predictions=predictions,
        ))

    metrics = evaluate(records, class_names, style="coco")
    ultra = evaluate(records, class_names, style="ultralytics")
    return {
        "detector": adapter.describe(),
        "images": len(records),
        "multi_class_images": sum(
            1 for r in records if len({g.class_name for g in r.ground_truth}) > 1),
        "preprocess": "clahe" if preprocess else "none",
        "metric_style": "coco",
        "map50": metrics["map50"],
        "map50_95": metrics["map50_95"],
        "per_class": metrics["per_class"],
        "ultralytics_style": {"map50": ultra["map50"], "map50_95": ultra["map50_95"],
                              "per_class": ultra["per_class"]},
        "business_a_top1": business_a_top1(records),
        "latency_ms": {
            "p50": percentile(latencies_ms, 50),
            "p95": percentile(latencies_ms, 95),
            "mean": sum(latencies_ms) / len(latencies_ms),
            "warmup_images": min(warmup, len(image_paths)),
        },
        "model_load_seconds": load_seconds,
        "peak_rss_mb": {"before_load": rss_before_load, "after_run": peak_rss_mb()},
    }


def environment() -> Dict[str, object]:
    info: Dict[str, object] = {"python": platform.python_version(),
                               "platform": platform.platform(),
                               "machine": platform.machine()}
    for module in ("torch", "ultralytics", "rfdetr", "PIL", "cv2"):
        try:
            info[module] = getattr(__import__(module), "__version__", "unknown")
        except ImportError:
            info[module] = None
    return info


def build_adapter(args, class_names: Sequence[str]) -> DetectorAdapter:
    if args.detector == "yolo":
        return YoloAdapter(args.weights, class_names, conf=args.conf, iou=args.iou,
                           imgsz=args.imgsz)
    return RfDetrAdapter(args.weights, class_names, variant=args.rfdetr_variant,
                         threshold=args.conf, class_id_offset=args.class_id_offset)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--detector", choices=("yolo", "rfdetr"), required=True)
    parser.add_argument("--weights", required=True)
    parser.add_argument("--data", default="data.yaml")
    parser.add_argument("--split", default="test", choices=("train", "valid", "val", "test"))
    parser.add_argument("--output", required=True, help="JSON path, outside the dataset")
    parser.add_argument("--preprocess", choices=("none", "clahe"), default="none")
    parser.add_argument("--conf", type=float, default=0.001)
    parser.add_argument("--iou", type=float, default=0.7, help="YOLO NMS IoU")
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--rfdetr-variant", default="RFDETRBase")
    parser.add_argument("--class-id-offset", type=int, default=0)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--limit", type=int, default=None)
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    config = load_dataset_config(Path(args.data))
    images_dir, labels_dir = split_dirs(config, args.split)
    output = Path(args.output).resolve()
    if Path(config["root"]).resolve() in output.parents:
        raise SystemExit("refusing to write results inside the dataset directory")

    report = run_benchmark(
        build_adapter(args, config["names"]), images_dir, labels_dir, config["names"],
        preprocess=clahe_preprocess if args.preprocess == "clahe" else None,
        warmup=args.warmup, limit=args.limit,
    )
    report["dataset"] = {"data": str(Path(args.data)), "split": args.split,
                         "classes": config["names"]}
    report["environment"] = environment()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {k: report[k] for k in ("map50", "map50_95", "latency_ms", "peak_rss_mb",
                                      "business_a_top1")}
    summary["ultralytics_style"] = {k: report["ultralytics_style"][k]
                                    for k in ("map50", "map50_95")}
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
