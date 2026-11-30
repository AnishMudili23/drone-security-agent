"""Record the real model outputs the hosted demo replays (drone_agent/perception/replay.py).

Runs Qwen2.5-VL (Ollama) and YOLOv8n over every clip in data/samples/videos, one frame per second, using the
same frame extraction and the same prompts as a live video job. Writes data/demo/recorded_outputs.json.

    python scripts/record_demo_outputs.py            # needs Ollama with qwen2.5vl:3b, and ultralytics
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from drone_agent.config import PropertyConfig  # noqa: E402
from drone_agent.perception import VLMCaptioner  # noqa: E402
from drone_agent.perception.detector import YOLODetector  # noqa: E402
from drone_agent.perception.replay import RECORDED  # noqa: E402
from drone_agent.video_source import extract_video_frames  # noqa: E402

MAX_FRAMES = 40  # the console offers up to 15 frames at most every 6 s; the clips are under 25 s


def main() -> None:
    cfg = PropertyConfig.load()
    route = ", ".join(cfg.zone_display(z) for z in cfg.patrol_route)
    vlm, yolo = VLMCaptioner(), YOLODetector()
    out: dict[str, list[dict]] = json.loads(RECORDED.read_text(encoding="utf-8")) if RECORDED.exists() else {}
    clips = sorted((ROOT / "data" / "samples" / "videos").glob("*.mp4"))
    t0 = time.perf_counter()
    for clip in clips:
        if clip.name in out:
            print(f"{clip.name}: already recorded ({len(out[clip.name])} frames)")
            continue
        rows = []
        with tempfile.TemporaryDirectory() as tmp:
            for offset, img in extract_video_frames(clip, tmp, every_s=1.0, max_frames=MAX_FRAMES):
                visual = yolo.detect(img)
                for attempt in range(3):  # Ollama can time out while it swaps models; retry before giving up
                    try:
                        cap = vlm.describe(img, context=f"Property zones: {route}")
                        break
                    except Exception:
                        if attempt == 2:
                            raise
                        time.sleep(5)
                rows.append({"offset_s": round(offset, 3), "caption": cap["caption"],
                             "caption_for_parser": cap["caption_for_parser"],
                             "visual": json.loads(json.dumps(visual)) if visual else None})
                print(f"  {clip.name} {offset:5.1f}s  {cap['caption_for_parser'][:70]}")
        out[clip.name] = rows
        RECORDED.parent.mkdir(parents=True, exist_ok=True)
        RECORDED.write_text(json.dumps(out, indent=1), encoding="utf-8")  # saved per clip: resumable
    print(f"wrote {RECORDED} ({sum(len(v) for v in out.values())} frames, {len(out)} clips) "
          f"in {time.perf_counter() - t0:.0f} s; models: {vlm.model} + YOLOv8n")


if __name__ == "__main__":
    main()
