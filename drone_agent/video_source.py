"""Real-footage mode: video file / image folder -> VLM captions -> Frames.

* Video is sampled every `every_s` seconds with OpenCV (a drone does not need
  30 fps semantics; 0.5-1 fps keeps VLM cost bounded - see report).
* Each sampled frame is captioned by the local VLM (`perception/vlm.py`).
* Real footage has no telemetry stream, so telemetry is synthesised along the
  patrol route unless a CSV (time,lat,lon,altitude_m,battery_pct,zone) is given.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

from .config import PropertyConfig
from .models import Frame, Telemetry
from .perception import CaptionParser, VLMCaptioner, VLMError

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def extract_video_frames(video_path: str | Path, out_dir: str | Path, every_s: float = 2.0,
                         max_frames: int = 200) -> list[tuple[float, Path]]:
    import cv2

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise FileNotFoundError(f"Cannot open video {video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    step = max(1, int(round(fps * every_s)))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved, i = [], 0
    while len(saved) < max_frames:
        ok, img = cap.read()
        if not ok:
            break
        if i % step == 0:
            h, w = img.shape[:2]
            if w > 960:  # keep VLM fast on a 6 GB GPU
                img = cv2.resize(img, (960, int(h * 960 / w)))
            p = out_dir / f"frame_{len(saved) + 1:05d}.jpg"
            cv2.imwrite(str(p), img)
            saved.append((i / fps, p))
        i += 1
    cap.release()
    return saved


def list_images(folder: str | Path) -> list[tuple[float, Path]]:
    files = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in IMAGE_EXT)
    return [(float(i), p) for i, p in enumerate(files)]


def _load_telemetry_csv(path: str | Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def vlm_frames(cfg: PropertyConfig, samples: list[tuple[float, Path]], start: datetime,
               captioner: VLMCaptioner | None = None, telemetry_csv: str | None = None,
               zone_cycle: list[str] | None = None, on_caption=None, detector=None) -> Iterator[Frame]:
    captioner = captioner or VLMCaptioner()
    parser = CaptionParser(cfg)
    tel_rows = _load_telemetry_csv(telemetry_csv) if telemetry_csv else None
    route = zone_cycle or cfg.patrol_route
    for n, (offset_s, img) in enumerate(samples, start=1):
        ts = start + timedelta(seconds=offset_s)
        try:
            data = captioner.describe(img, context=f"Property zones: {', '.join(cfg.zone_display(z) for z in route)}")
            caption = data["caption_for_parser"]
        except VLMError as e:
            data, caption = {"error": str(e)}, "Frame unreadable (VLM error)"
        if tel_rows:
            row = tel_rows[min(n - 1, len(tel_rows) - 1)]
            zone = row.get("zone") or route[0]
            tel = Telemetry(ts, float(row["lat"]), float(row["lon"]), float(row["altitude_m"]),
                            float(row["battery_pct"]), float(row.get("heading_deg", 0)), zone)
        else:
            zone = parser.find_zone(caption.lower()) or route[(n - 1) % len(route)]
            lat, lon = cfg.zone_coords(zone)
            tel = Telemetry(ts, lat, lon, 50.0, max(20.0, 100 - n * 0.2), 0.0, zone)
        frame = Frame(n, ts, f"Frame {n}: {caption}", tel, image_path=str(img), source="vlm")
        if detector is not None:  # independent second opinion (YOLO) on the same pixels
            try:
                frame.visual = detector.detect(img)
            except Exception as e:  # detector failure must not stop the pipeline
                frame.visual = None
                data["detector_error"] = str(e)
        if on_caption:
            on_caption(frame, data)
        yield frame
