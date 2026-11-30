"""VLM output handling (mocked) + optional live LLM/VLM integration tests.

Live tests run only when Ollama is up and the models are pulled:
    RUN_LLM_TESTS=1 pytest -m live
"""
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from drone_agent.perception import CaptionParser, VLMCaptioner
from drone_agent.perception.vlm import _extract_json, caption_from_vlm_json
from drone_agent.video_source import vlm_frames


def test_extract_json_tolerates_chatter():
    assert _extract_json('Sure! {"caption": "Car at gate", "objects": []} hope this helps')["caption"] == "Car at gate"


def test_vlm_caption_feeds_parser(cfg):
    data = {"caption": "A blue pickup truck entering", "objects": [], "zone_hint": "gate"}
    cap = caption_from_vlm_json(data)
    dets = CaptionParser(cfg).parse(cap, "driveway")
    assert dets[0].attributes["vehicle_type"] == "truck" and dets[0].zone == "main_gate"


class FakeCaptioner:
    def __init__(self, captions):
        self.captions = iter(captions)

    def describe(self, image_path, context=""):
        c = next(self.captions)
        return {"caption": c, "objects": [], "caption_for_parser": c}


def test_vlm_frames_pipeline_with_fake_vlm(cfg, pipeline, tmp_path):
    imgs = []
    for i in range(2):
        p = tmp_path / f"f{i}.jpg"
        p.write_bytes(b"x")
        imgs.append((float(i * 2), p))
    fake = FakeCaptioner(["Person climbing the fence at night", "No activity"])
    frames = list(vlm_frames(cfg, imgs, datetime(2026, 11, 25, 2, 0), fake))
    assert frames[0].source == "vlm" and frames[0].telemetry.zone == "perimeter_fence"
    results = pipeline.run(frames)
    assert results[0].alerts[0].rule_id == "INTRUSION"


live = pytest.mark.skipif(os.getenv("RUN_LLM_TESTS") != "1", reason="set RUN_LLM_TESTS=1 to run live model tests")


@live
@pytest.mark.live
def test_live_agent_answers_with_tools(day_run):
    os.environ["USE_LLM"] = "1"
    from drone_agent import config
    config.settings.use_llm = True
    from drone_agent.agent import SecurityAnalystAgent
    from drone_agent.llm import get_llm

    llm = get_llm()
    assert llm is not None, "Ollama model not available"
    p, _ = day_run
    agent = SecurityAnalystAgent(p, llm)
    ans = agent.ask("How many times did the blue Ford F150 enter today and at what times?")
    assert ans.mode == "llm" and "11:58" in ans.text and "18:30" in ans.text
    follow = agent.ask("And when did it leave the first time?")
    assert "13:10" in follow.text


@live
@pytest.mark.live
def test_live_vlm_on_sample_image():
    samples = sorted(Path("data/samples").glob("*.jpg"))
    if not samples:
        pytest.skip("no sample images in data/samples")
    out = VLMCaptioner().describe(samples[0])
    assert isinstance(out.get("caption"), str) and out["caption"]
    json.dumps(out)
