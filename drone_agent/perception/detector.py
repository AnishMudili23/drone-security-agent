"""Object detector (YOLOv8n) used as a *second opinion* on the VLM, plus appearance descriptors for re-ID.

Why a detector next to the VLM?
* The VLM can hallucinate ("people in casual clothing" in a 100 m top-down shot) and can miss partly
  visible objects (a silhouette at the frame edge). A detector is an independent, calibrated signal.
* YOLOv8n is fast (~0.04 s/frame on CPU) and gives boxes, so crops can be described for re-ID.

Measured limits (docs/EVAL_VLM.md): COCO-trained YOLO sees people and vehicles well from oblique angles,
but barely sees cars in straight-down aerial shots. So detector *silence* never deletes a VLM detection;
it only lowers confidence. Detector *agreement* confirms, and a detector-only person is added (with its
confidence), because missing a person is worse than a false alarm that a human will review.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..config import RUNTIME_DIR

COCO_TO_TYPE = {"person": "person", "car": "vehicle", "truck": "vehicle", "bus": "vehicle",
                "motorcycle": "vehicle", "bicycle": "vehicle"}
COCO_TO_VEHICLE_TYPE = {"car": "car", "truck": "truck", "bus": "bus", "motorcycle": "motorcycle",
                        "bicycle": "bicycle"}
DEFAULT_WEIGHTS = RUNTIME_DIR / "models" / "yolov8n.pt"


def cosine(a, b) -> float:
    a, b = np.asarray(a, dtype=np.float32), np.asarray(b, dtype=np.float32)
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    return float(a @ b / (na * nb)) if na and nb else 0.0


def colour_histogram(crop: np.ndarray, bins=(8, 4, 4)) -> list[float]:
    """HSV histogram (hue-heavy), L1-normalised: cheap appearance cue, robust to small pose changes."""
    import cv2

    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    h = cv2.calcHist([hsv], [0, 1, 2], None, list(bins), [0, 180, 0, 256, 0, 256]).flatten()
    s = h.sum()
    return (h / s).tolist() if s else h.tolist()


class YOLODetector:
    def __init__(self, weights: str | Path | None = None, conf: float = 0.35, device: str = "cpu"):
        from ultralytics import YOLO

        weights = Path(weights or DEFAULT_WEIGHTS)
        weights.parent.mkdir(parents=True, exist_ok=True)
        # first run downloads the official 6 MB yolov8n.pt into runtime/models/
        self.model = YOLO(str(weights) if weights.exists() else "yolov8n.pt")
        if not weights.exists() and Path("yolov8n.pt").exists():
            Path("yolov8n.pt").replace(weights)
        self.conf, self.device = conf, device
        self.name = "yolov8n"

    def _embed(self, crops: list[np.ndarray]) -> list[list[float]]:
        if not crops:
            return []
        embs = self.model.embed([c for c in crops], verbose=False, device=self.device)
        return [e.cpu().numpy().astype(np.float32).tolist() for e in embs]

    def detect(self, image_path: str | Path) -> dict:
        import cv2

        img = cv2.imread(str(image_path))
        res = self.model(img, verbose=False, conf=self.conf, device=self.device)[0]
        objs, crops = [], []
        h, w = img.shape[:2]
        for box, cls_id, conf in zip(res.boxes.xyxy.tolist(), res.boxes.cls.tolist(), res.boxes.conf.tolist()):
            raw = res.names[int(cls_id)]
            if raw not in COCO_TO_TYPE:
                continue  # ignore 'tie', 'umbrella', ... (seen as noise in aerial shots)
            x1, y1, x2, y2 = (max(0, int(box[0])), max(0, int(box[1])), min(w, int(box[2])), min(h, int(box[3])))
            if x2 - x1 < 4 or y2 - y1 < 4:
                continue
            crop = img[y1:y2, x1:x2]
            crops.append(crop)
            objs.append({"cls": COCO_TO_TYPE[raw], "raw": raw, "conf": round(float(conf), 3),
                         "box": [x1, y1, x2, y2], "hist": colour_histogram(crop)})
        for o, e in zip(objs, self._embed(crops)):
            o["emb"] = e
            o["both"] = [*np.asarray(e) / (np.linalg.norm(e) or 1), *np.asarray(o["hist"]) * 4]
        counts: dict[str, int] = {}
        for o in objs:
            counts[o["cls"]] = counts.get(o["cls"], 0) + 1
        return {"detector": self.name, "objects": objs, "counts": counts}
