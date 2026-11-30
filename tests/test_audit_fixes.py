"""Regression tests for the bugs found in the Phase 1 audit (docs/AUDIT.md). Each test reproduces the
probe that exposed the bug; the comment names the audit id."""
from datetime import datetime

import pytest

from drone_agent.agent import SecurityAnalystAgent, make_tools, match_vehicles
from drone_agent.drone_api import DroneControlAPI
from drone_agent.models import Detection
from drone_agent.perception.fusion import fuse
from drone_agent.tracker import EntityTracker


def test_b6_appearance_vector_not_copied_into_track_attributes(cfg):
    t = EntityTracker(cfg).update(Detection("vehicle", "white van", "main_gate", "parked",
                                            {"appearance": [0.1] * 10}), datetime(2026, 11, 25, 9), 1)
    assert "appearance" not in t.attributes and t.appearance == [0.1] * 10


def test_b7_appearance_only_when_pairing_is_unambiguous():
    two_boxes = {"objects": [{"cls": "vehicle", "conf": 0.9, "both": [1, 0]},
                             {"cls": "vehicle", "conf": 0.8, "both": [0, 1]}]}
    d = fuse([Detection("vehicle", "white van", "main_gate")], two_boxes, "main_gate")[0]
    assert "appearance" not in d.attributes and d.attributes["verified"] is True
    one_box = {"objects": [{"cls": "vehicle", "conf": 0.9, "both": [1, 0]}]}
    d = fuse([Detection("vehicle", "white van", "main_gate")], one_box, "main_gate")[0]
    assert d.attributes["appearance"] == [1, 0]
    two_vlm = [Detection("vehicle", "white van", "main_gate"), Detection("vehicle", "red car", "main_gate")]
    assert all("appearance" not in x.attributes for x in fuse(two_vlm, one_box, "main_gate"))


def test_b8_open_hour_summary_is_never_frozen(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "10:01", "White van parked in parking lot", zone="parking_lot"))
    pipeline.context.build()
    pipeline.process(frame_factory(2, "10:20", "Red Honda Civic entering through main gate"))
    assert "red honda civic" in pipeline.context.all_segments()[-1].summary


def test_b5_time_window_across_midnight(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "23:50", "Person in dark hoodie loitering near main gate"))
    pipeline.process(frame_factory(2, "00:20", "Grey sedan entering through main gate"))  # same calendar day
    assert len(pipeline.index.query_detections(start="23:00", end="23:59")) == 1
    # 23:00-01:00 now ends on the next day instead of being an empty window
    assert len(pipeline.index.query_detections(start="23:00", end="01:00")) == 1
    assert len(pipeline.index.alerts(None, "23:00", "01:00")) == 1


def test_b4_vehicle_question_matches_type_not_just_colour(pipeline, frame_factory):
    pipeline.process(frame_factory(1, "09:00", "Blue Toyota Camry entering through main gate"))
    pipeline.process(frame_factory(2, "10:00", "Blue Ford F150 pickup truck entering through main gate"))
    pipeline.process(frame_factory(3, "12:00", "Blue Ford F150 pickup truck entering through main gate"))
    ans = SecurityAnalystAgent(pipeline)._fallback("How many times did the blue truck enter?")
    assert "F150" in ans and "2 time(s)" in ans and "Camry" not in ans
    assert [t.label for t in match_vehicles(pipeline.tracker, "the blue car")] == ["blue toyota camry"]
    assert match_vehicles(pipeline.tracker, "the red truck") == []
    assert len(match_vehicles(pipeline.tracker, "blue vehicles")) == 2  # tie -> both, no arbitrary pick


def test_b3_tool_errors_are_returned_to_the_model(day_run):
    p, _ = day_run
    tools = {t.name: t for t in make_tools(p)}
    out = tools["get_alerts"].invoke({"min_severity": "urgent"})
    assert out.startswith("Tool error (ValueError")
    assert "No matching" in tools["search_detections"].invoke({"term": "helicopter"})


def test_b3_scripted_llm_recovers_after_tool_error(day_run):
    pytest.importorskip("langchain")
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    class Scripted(BaseChatModel):
        script: list = []
        i: int = 0

        @property
        def _llm_type(self):
            return "scripted"

        def bind_tools(self, tools, **kw):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kw):
            msg = self.script[min(self.i, len(self.script) - 1)]
            object.__setattr__(self, "i", self.i + 1)
            return ChatResult(generations=[ChatGeneration(message=msg)])

    llm = Scripted(script=[
        AIMessage("", tool_calls=[{"name": "get_alerts", "args": {"min_severity": "urgent"}, "id": "c1"}]),
        AIMessage("", tool_calls=[{"name": "get_alerts", "args": {"min_severity": "high"}, "id": "c2"}]),
        AIMessage("Two serious alerts: loitering 00:01 and intrusion 02:30."),
    ])
    ans = SecurityAnalystAgent(day_run[0], llm).ask("any urgent alerts?")
    assert ans.mode == "llm" and len(ans.tool_calls) == 2  # it retried instead of aborting to the fallback


def test_b11_drone_status_tool_reports_live_drone(cfg, pipeline):
    drone = DroneControlAPI(cfg)
    drone.execute("fly_to", {"zone": "backyard"})
    status = {t.name: t for t in make_tools(pipeline, drone)}["get_drone_status"].invoke({})
    assert '"zone": "backyard"' in status and '"status": "investigating"' in status


def test_b10_bad_severity_is_422_not_500(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import drone_agent.api as api
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    api.S = api.State(use_llm=False, incident_db=tmp_path / "i.db")
    c = TestClient(api.app)
    assert c.get("/alerts", params={"min_severity": "urgent"}).status_code == 422
    assert c.get("/alerts", params={"min_severity": "high"}).status_code == 200
