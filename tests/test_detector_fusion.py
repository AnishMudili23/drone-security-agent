"""Stage 4: detector second opinion, appearance re-ID, and how they change alerts and incidents.

Logic tests use hand-made detector outputs (no model needed); one live test runs real YOLOv8n."""
from pathlib import Path

import pytest

from drone_agent.drone_api import DroneControlAPI
from drone_agent.multi_agent import IncidentResponder
from drone_agent.perception.fusion import fuse
from drone_agent.models import Detection

ROOT = Path(__file__).resolve().parent.parent


def visual(*objs):
    counts = {}
    for o in objs:
        counts[o["cls"]] = counts.get(o["cls"], 0) + 1
    return {"detector": "fake", "objects": list(objs), "counts": counts}


def obj(cls, conf=0.9, app=None):
    o = {"cls": cls, "raw": cls, "conf": conf, "box": [0, 0, 10, 10], "hist": [1.0]}
    if app is not None:
        o["both"] = app
    return o


def vlm_frame(frame_factory, fid, hhmm, desc, zone, vis):
    f = frame_factory(fid, hhmm, desc, zone=zone)
    f.source, f.visual = "vlm", vis
    return f


# ---- fusion policy ------------------------------------------------------------------
def test_agreement_marks_verified():
    d = fuse([Detection("person", "person", "main_gate")], visual(obj("person")), "main_gate")[0]
    assert d.attributes["verified"] is True and d.confidence == 0.95


def test_vlm_only_is_kept_but_unverified():
    """YOLO is blind to top-down cars, so its silence must not delete what the VLM saw."""
    d = fuse([Detection("vehicle", "car", "parking_lot", attributes={"vehicle_type": "car"})], visual(), "parking_lot")
    assert len(d) == 1 and d[0].attributes["verified"] is False and d[0].confidence == 0.5


def test_detector_only_person_is_added():
    out = fuse([], visual(obj("person", 0.8)), "main_gate")
    assert len(out) == 1 and out[0].object_type == "person" and out[0].attributes["source"] == "detector"


def test_low_confidence_detector_person_is_not_added():
    assert fuse([], visual(obj("person", 0.3)), "main_gate") == []


def test_detector_only_vehicles_are_not_added():
    assert fuse([], visual(obj("vehicle"), obj("vehicle")), "parking_lot") == []


def test_no_visual_means_unchanged():
    d = [Detection("person", "person", "main_gate")]
    assert fuse(d, None, "main_gate") == d and "verified" not in d[0].attributes


# ---- rules: verified detections skip the temporal wait ------------------------------
def test_verified_night_person_alerts_on_first_frame(pipeline, frame_factory):
    r = pipeline.process(vlm_frame(frame_factory, 1, "23:40", "A person walking on the path", "main_gate",
                                   visual(obj("person"))))
    assert [a.rule_id for a in r.alerts] == ["NIGHT_PERSON"]


def test_unverified_night_person_waits_for_second_sighting(pipeline, frame_factory):
    r = pipeline.process(vlm_frame(frame_factory, 1, "23:10", "Some people walking around", "parking_lot",
                                   visual()))
    assert r.alerts == []


def test_detector_catches_person_vlm_missed(pipeline, frame_factory):
    """The real miss: a half-visible silhouette the VLM described as an empty street."""
    r = pipeline.process(vlm_frame(frame_factory, 1, "23:40", "A snowy, foggy night scene with a streetlamp",
                                   "main_gate", visual(obj("person", 0.7))))
    assert r.detections[0].object_type == "person" and [a.rule_id for a in r.alerts] == ["NIGHT_PERSON"]


# ---- appearance re-ID ----------------------------------------------------------------
def test_same_label_different_look_becomes_two_vehicles(pipeline, frame_factory):
    a = pipeline.process(vlm_frame(frame_factory, 1, "10:00", "A blue Ford F150 parked at the garage", "garage",
                                   visual(obj("vehicle", app=[1.0, 0.0, 0.0])))).detections[0]
    b = pipeline.process(vlm_frame(frame_factory, 2, "15:00", "A blue Ford F150 entering through main gate",
                                   "main_gate", visual(obj("vehicle", app=[0.0, 1.0, 0.0])))).detections[0]
    assert a.label == b.label == "blue ford f150" and a.entity_id != b.entity_id


def test_same_label_similar_look_stays_one_vehicle(pipeline, frame_factory):
    a = pipeline.process(vlm_frame(frame_factory, 1, "10:00", "A blue Ford F150 parked at the garage", "garage",
                                   visual(obj("vehicle", app=[1.0, 0.1, 0.0])))).detections[0]
    b = pipeline.process(vlm_frame(frame_factory, 2, "15:00", "A blue Ford F150 entering through main gate",
                                   "main_gate", visual(obj("vehicle", app=[1.0, 0.12, 0.0])))).detections[0]
    assert a.entity_id == b.entity_id


def test_people_are_never_split_by_appearance(pipeline, frame_factory):
    a = pipeline.process(vlm_frame(frame_factory, 1, "23:40", "A person walking", "main_gate",
                                   visual(obj("person", app=[1.0, 0.0])))).detections[0]
    b = pipeline.process(vlm_frame(frame_factory, 2, "23:41", "A person walking", "main_gate",
                                   visual(obj("person", app=[0.0, 1.0])))).detections[0]
    assert a.entity_id == b.entity_id


def test_appearance_vector_not_written_to_index(pipeline, frame_factory):
    r = pipeline.process(vlm_frame(frame_factory, 1, "10:00", "A white van parked at the garage", "garage",
                                   visual(obj("vehicle", app=[0.5, 0.5]))))
    assert "appearance" not in r.detections[0].attributes


# ---- incident team uses the second opinion -------------------------------------------
def test_perception_agent_high_confidence_when_detector_agrees(pipeline, frame_factory, cfg):
    r = pipeline.process(vlm_frame(frame_factory, 1, "00:01", "A person loitering near the main gate",
                                   "main_gate", visual(obj("person"))))
    st = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": False}) \
        .handle(r.alerts[0], r)
    assert st["perception"]["confidence"] == "high" and "detector agree" in st["perception"]["evidence"]
    assert st["assessment"]["threat_level"] == "high"  # not de-escalated


def test_perception_agent_low_confidence_when_detector_disagrees(pipeline, frame_factory, cfg):
    r = pipeline.process(vlm_frame(frame_factory, 1, "00:01", "A person loitering near the main gate",
                                   "main_gate", visual()))
    assert r.alerts == []  # rule layer: one unverified frame is not enough (audit B2)
    from drone_agent.models import Alert, Severity
    forced = Alert("ALR-T1", "LOITERING", Severity.HIGH, "Person loitering at main gate", r.frame.timestamp,
                   r.frame.frame_id, "main_gate", r.detections[0].entity_id)
    st = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: pytest.fail("no approval")) \
        .handle(forced, r)
    assert st["perception"]["confidence"] == "low" and st["outcome"] == "logged_only"


# ---- live detector -------------------------------------------------------------------
def test_live_yolo_on_real_frames():
    pytest.importorskip("ultralytics")
    if not (ROOT / "runtime" / "models" / "yolov8n.pt").exists():
        pytest.skip("yolov8n weights not downloaded")
    from drone_agent.perception.detector import YOLODetector

    det = YOLODetector()
    walker = det.detect(ROOT / "data/eval/frames/person_walking_night_01.jpg")  # the frame the VLM missed
    trucks = det.detect(ROOT / "data/eval/frames/truck_parking_lot_01.jpg")
    assert walker["counts"].get("person") == 1
    assert trucks["counts"].get("vehicle", 0) >= 5
    assert all(len(o["both"]) > 10 for o in trucks["objects"])
