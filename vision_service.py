from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel


ROOT = Path(__file__).resolve().parent
DEFAULT_ROOT = ROOT / "image"
RESULT_DIR_NAME = "result"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}
MODEL_PATH = ROOT / "models" / "yolov8l.pt"
_YOLO_MODEL = None
_YOLO_LOCK = threading.Lock()

DEFAULT_ROOT.mkdir(parents=True, exist_ok=True)
(DEFAULT_ROOT / RESULT_DIR_NAME).mkdir(parents=True, exist_ok=True)


class VisionRunRequest(BaseModel):
    root: str | None = None
    input_dir: str | None = None
    stitch_options: dict = {}


def safe_root(root: str | None) -> Path:
    path = Path(root or DEFAULT_ROOT).expanduser()
    if not path.is_absolute():
        path = (ROOT / path).resolve()
    return path.resolve()


def list_images(root: Path) -> List[Path]:
    if not root.exists() or not root.is_dir():
        return []
    result_dir = (root / RESULT_DIR_NAME).resolve()
    images = []
    for item in sorted(root.iterdir(), key=lambda p: p.name):
        if item.is_file() and item.suffix.lower() in IMAGE_EXTS:
            if result_dir not in item.resolve().parents:
                images.append(item)
    return images


def read_image(path: Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"cannot_read_image:{path.name}")
    return image


def write_image(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(path.suffix or ".jpg", image)
    if not ok:
        raise ValueError(f"cannot_encode_image:{path.name}")
    encoded.tofile(str(path))


def crop_black_border(image: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    _, mask = cv2.threshold(gray, 1, 255, cv2.THRESH_BINARY)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return image
    x, y, w, h = cv2.boundingRect(max(contours, key=cv2.contourArea))
    return image[y:y + h, x:x + w] if w > 0 and h > 0 else image


def stitch_with_opencv(images: List[np.ndarray]) -> np.ndarray:
    stitcher = cv2.Stitcher_create(cv2.Stitcher_PANORAMA)
    status, pano = stitcher.stitch(images)
    if status != cv2.Stitcher_OK or pano is None:
        raise ValueError(f"opencv_stitch_failed:{status}")
    return crop_black_border(pano)


def stitch_fallback(images: List[np.ndarray]) -> np.ndarray:
    min_h = min(img.shape[0] for img in images)
    resized = []
    for img in images:
        scale = min_h / img.shape[0]
        resized.append(cv2.resize(img, (int(img.shape[1] * scale), min_h), interpolation=cv2.INTER_AREA))
    return cv2.hconcat(resized)


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def color_for(cls_id: int) -> Tuple[int, int, int]:
    rng = np.random.default_rng(cls_id)
    return tuple(int(x) for x in rng.integers(0, 255, size=3))


def load_yolo_model():
    global _YOLO_MODEL
    with _YOLO_LOCK:
        if _YOLO_MODEL is None:
            if not MODEL_PATH.exists():
                raise RuntimeError(f"YOLO模型不存在: {MODEL_PATH}")
            from ultralytics import YOLO

            _YOLO_MODEL = YOLO(str(MODEL_PATH))
    return _YOLO_MODEL


def class_name_for(model, cls_id: int) -> str:
    names = getattr(model, "names", {})
    if isinstance(names, dict):
        return str(names.get(cls_id, cls_id))
    if isinstance(names, list) and 0 <= cls_id < len(names):
        return str(names[cls_id])
    return str(cls_id)


def build_detection_summary(detections: List[dict], status: str = "success", error: Optional[str] = None) -> dict:
    class_counts: Dict[str, int] = {}
    for item in detections:
        class_name = item["class"]
        class_counts[class_name] = class_counts.get(class_name, 0) + 1
    return {"status": status, "count": len(detections), "classes": class_counts, "error": error}


def detect_with_yolo(image: np.ndarray) -> Tuple[np.ndarray, List[dict], Optional[str]]:
    output = image.copy()
    detections: List[dict] = []
    try:
        model = load_yolo_model()
        result = model(image, verbose=False)[0]
    except Exception as exc:
        return output, detections, str(exc)

    timestamp = now_text()
    for box, cls_tensor, conf_tensor in zip(result.boxes.xyxy, result.boxes.cls, result.boxes.conf):
        x1, y1, x2, y2 = [int(v) for v in box.tolist()]
        cls_id = int(cls_tensor)
        confidence = float(conf_tensor)
        class_name = class_name_for(model, cls_id)
        color = color_for(cls_id)
        cv2.rectangle(output, (x1, y1), (x2, y2), color, 2)
        cv2.putText(output, f"{class_name} {confidence:.2f}", (x1, max(24, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        detections.append({
            "class": class_name,
            "confidence": round(confidence, 4),
            "bbox": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
            "source_uav": "uav1",
            "source_image": "stitch.jpg",
            "timestamp": timestamp,
        })
    return output, detections, None


def run_pipeline(root: Path) -> dict:
    image_paths = list_images(root)
    if len(image_paths) < 2:
        raise ValueError("need_at_least_two_images")
    result_dir = root / RESULT_DIR_NAME
    result_dir.mkdir(parents=True, exist_ok=True)
    images = [read_image(path) for path in image_paths]

    try:
        stitch = stitch_with_opencv(images)
        method = "opencv-stitcher"
    except Exception:
        stitch = stitch_fallback(images)
        method = "fallback-horizontal"

    stitch_path = result_dir / "stitch.jpg"
    detect_path = result_dir / "detect.jpg"
    detections_path = result_dir / "detections.json"
    write_image(stitch_path, stitch)
    detect_image, detections, detect_error = detect_with_yolo(stitch)
    write_image(detect_path, detect_image)
    detection_summary = build_detection_summary(detections, status="success" if detect_error is None else "failed", error=detect_error)
    detections_path.write_text(
        json.dumps({"generated_at": now_text(), "summary": detection_summary, "detections": detections}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "ok": True,
        "method": method,
        "root": str(root),
        "count": len(image_paths),
        "inputs": [p.name for p in image_paths],
        "final_stitch": {"url": "/result/stitch.jpg", "width": int(stitch.shape[1]), "height": int(stitch.shape[0])},
        "final_detect": {"url": "/result/detect.jpg", "width": int(detect_image.shape[1]), "height": int(detect_image.shape[0])},
        "detections_json": {"url": "/result/detections.json"},
        "detections": detections,
        "detection_summary": detection_summary,
        "task_status": "completed" if detect_error is None else "completed_with_warnings",
    }


def create_vision_app() -> FastAPI:
    app = FastAPI(title="uav-more vision service")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/")
    def root() -> dict:
        return {"service": "uav-more-vision", "default_root": str(DEFAULT_ROOT), "model": str(MODEL_PATH)}

    @app.post("/vision/run")
    def vision_run(payload: VisionRunRequest) -> dict:
        result = run_pipeline(safe_root(payload.root or payload.input_dir))
        return {"task_id": f"uav_vision_{datetime.now().strftime('%Y%m%d_%H%M%S')}", "task_dir_url": "/result", "result": result}

    @app.get("/files/{name}")
    def file(name: str):
        return FileResponse(DEFAULT_ROOT / name)

    app.mount("/result", StaticFiles(directory=str(DEFAULT_ROOT / RESULT_DIR_NAME)), name="result")
    return app
