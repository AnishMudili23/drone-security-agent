"""Replayed model outputs, for the hosted demo (no GPU, no Ollama).

`scripts/record_demo_outputs.py` runs the real Qwen2.5-VL and YOLOv8n over every sample clip once per second and
stores what they returned. With DEMO_REPLAY=1, a video job uses these instead of the live models: the frames
still go through the real parser, fusion, tracker, rules, index and incident team. Only the two model calls are
replayed. Frames are sampled at multiples of the interval, so a 1 s recording covers the console's 1/2/4/6 s
choices. A clip or moment that was never recorded fails like a VLM outage would: the frame is logged as
unreadable and the job says why.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import ROOT
from .vlm import VLMError

RECORDED = ROOT / "data" / "demo" / "recorded_outputs.json"


class RecordedOutputs:
    def __init__(self, path: Path = RECORDED):
        self.path = Path(path)
        self.clips: dict[str, list[dict]] = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def lookup(self, clip: str, offset: float, tol: float = 0.35) -> dict | None:
        rows = self.clips.get(clip) or []
        best = min(rows, key=lambda r: abs(r["offset_s"] - offset), default=None)
        return best if best is not None and abs(best["offset_s"] - offset) <= tol else None


class _Bound:
    """VideoJobs calls bind(clip, offset) before each frame's model calls."""

    def __init__(self, rec: RecordedOutputs):
        self.rec = rec
        self.clip, self.offset = "", 0.0

    def bind(self, clip: str, offset: float) -> None:
        self.clip, self.offset = clip, offset

    def _row(self) -> dict | None:
        return self.rec.lookup(self.clip, self.offset)


class ReplayCaptioner(_Bound):
    def describe(self, image_path, context: str = "") -> dict:
        row = self._row()
        if row is None:
            raise VLMError(f"hosted demo: no recorded VLM output for {self.clip} at {self.offset:.1f} s "
                           "(live models run locally)")
        return {"caption": row["caption"], "caption_for_parser": row["caption_for_parser"], "mode": "replay"}


class ReplayDetector(_Bound):
    def detect(self, image_path):
        row = self._row()
        return row["visual"] if row else None
