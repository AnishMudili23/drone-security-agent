"""LangGraph multi-agent incident workflow + simulated drone control API."""
import pytest

from drone_agent.drone_api import FLIGHT_COMMANDS, DroneControlAPI
from drone_agent.multi_agent import IncidentResponder


def _incident(pipeline, frame_factory, hhmm="02:30", desc="Person climbing perimeter fence",
              zone="perimeter_fence", source="simulated"):
    f = frame_factory(1, hhmm, desc, zone=zone)
    f.source = source
    r = pipeline.process(f)
    return r.alerts[0], r


# gather runs in parallel (perception, telemetry, tracking), then safety checks 3 times:
# capability -> (plan) -> plan check -> (human) -> pre-flight
FULL_PATH = ["perception", "telemetry", "tracking", "security_analyst", "safety", "response", "safety", "human",
             "safety", "executor"]


def agents_in_order(state):
    return [m["from"] for m in state["messages"] if m["from"] != "supervisor"]


def flight_calls(drone):
    return [e for e in drone.audit if e["command"] in FLIGHT_COMMANDS]


def test_full_workflow_interrupts_for_human_then_executes(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg)
    resp = IncidentResponder(pipeline, drone)  # no approver -> real LangGraph interrupt
    alert, r = _incident(pipeline, frame_factory)
    st = resp.handle(alert, r)
    pending = resp.pending(st)
    assert pending and "fly_to" in pending["actions"]
    assert flight_calls(drone) == []  # nothing flown before approval
    st = resp.resume(st["incident_id"], approved=True, by="guard-1")
    assert st["outcome"] == "executed"
    assert agents_in_order(st) == FULL_PATH
    assert drone.state.zone == "perimeter_fence" and drone.state.spotlight and drone.state.recording


def test_human_rejection_means_no_flight(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg)
    resp = IncidentResponder(pipeline, drone, approver=lambda s: {"approved": False, "by": "owner"})
    st = resp.handle(*_incident(pipeline, frame_factory))
    assert st["outcome"] == "rejected_by_human" and flight_calls(drone) == []


def test_safety_agent_vetoes_flight_on_low_battery(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg)
    drone.state.battery_pct = 24
    resp = IncidentResponder(pipeline, drone, approver=lambda s: pytest.fail("no approval needed"))
    st = resp.handle(*_incident(pipeline, frame_factory))
    assert st["safety"]["flight_allowed"] is False and "battery" in st["safety"]["blockers"][0]
    cmds = [a["command"] for a in st["plan"]["actions"]]
    assert set(cmds) == {"notify"} and "Dispatch guard" in st["plan"]["actions"][0]["params"]["message"]
    assert flight_calls(drone) == [] and st["outcome"] == "ground_response"  # no flight: not "executed"


def test_safety_agent_vetoes_when_link_down(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg)
    drone.state.link_ok = False
    st = IncidentResponder(pipeline, drone).handle(*_incident(pipeline, frame_factory))
    assert st["safety"]["blockers"] == ["no telemetry link"] and not st["plan"]["requires_approval"]


def test_transient_link_failure_is_retried(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg, fail_next=1)
    resp = IncidentResponder(pipeline, drone, approver=lambda s: {"approved": True})
    st = resp.handle(*_incident(pipeline, frame_factory))
    first = st["execution"][0]
    assert first["command"] == "fly_to" and first["ok"] and first.get("retried")
    assert st["outcome"] == "executed"


def test_persistent_failure_aborts_flight_and_falls_back_to_human(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg, fail_next=2)
    resp = IncidentResponder(pipeline, drone, approver=lambda s: {"approved": True})
    st = resp.handle(*_incident(pipeline, frame_factory))
    assert st["outcome"] == "partially_failed"
    assert [x["command"] for x in st["execution"]] == ["fly_to", "notify"]  # no hover/spotlight after failure
    assert any("Manual response required" in e["params"].get("message", "") for e in drone.audit)


def test_repeat_entity_escalates_threat(pipeline, frame_factory, cfg):
    resp = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": False})
    pipeline.process(frame_factory(1, "22:40", "Black SUV with no visible plates idling at main gate"))
    r = pipeline.process(frame_factory(2, "22:44", "Black SUV still idling at main gate"))
    alert = next(a for a in r.alerts if a.rule_id == "VEHICLE_LOITERING")  # HIGH
    st = resp.handle(alert, r)
    assert st["assessment"]["threat_level"] == "critical"
    assert any("repeat" in x for x in st["assessment"]["reasons"])


def _forced_alert(r, rule="LOITERING", sev="high"):
    """An alert built by hand for a frame the rules would not alert on (tests the incident team on its own)."""
    from drone_agent.models import Alert, Severity
    d = r.detections[0]
    return Alert("ALR-T1", rule, Severity(sev), f"Person loitering at {d.zone}", r.frame.timestamp,
                 r.frame.frame_id, d.zone, d.entity_id)


def test_single_vlm_frame_saying_loitering_raises_no_alert(pipeline, frame_factory):
    """Audit B2: one unverified VLM frame used to raise LOITERING (high) at once."""
    f = frame_factory(1, "00:01", "Person loitering near main gate")
    f.source = "vlm"
    assert pipeline.process(f).alerts == []
    f2 = frame_factory(2, "00:02", "Person loitering near main gate")
    f2.source = "vlm"
    assert [a.rule_id for a in pipeline.process(f2).alerts] == ["LOITERING"]  # confirmed by a 2nd sighting


def test_low_confidence_vlm_detection_is_deescalated_to_log_only(pipeline, frame_factory, cfg):
    """Defence in depth: if a HIGH alert ever comes from a single VLM frame, the team treats it with suspicion."""
    resp = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: pytest.fail("should not reach"))
    f = frame_factory(1, "00:01", "Person loitering near main gate")
    f.source = "vlm"
    r = pipeline.process(f)
    alert = _forced_alert(r)
    st = resp.handle(alert, r)
    assert st["perception"]["confidence"] == "low"
    assert st["assessment"]["threat_level"] == "medium" and st["outcome"] == "logged_only"


def test_critical_is_never_deescalated(pipeline, frame_factory, cfg):
    resp = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": False})
    alert, r = _incident(pipeline, frame_factory, source="vlm")
    st = resp.handle(alert, r)
    assert st["assessment"]["threat_level"] == "critical" and st["assessment"]["needs_response"]


def test_drone_api_preconditions(cfg):
    d = DroneControlAPI(cfg)
    assert d.execute("fly_to", {"zone": "moon"})["error"].startswith("zone 'moon' outside geofence")
    assert d.execute("hover", {"altitude_m": 500})["altitude_m"] == cfg.max_altitude_m
    d.state.battery_pct = 26
    assert "too low" in d.execute("orbit")["error"]
    assert d.execute("return_to_dock")["ok"] and d.state.zone == "dock"
    assert len(d.audit) == 4


def test_paused_incident_resumes_from_durable_checkpoint_after_restart(pipeline, frame_factory, cfg, tmp_path):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    from drone_agent.multi_agent import sqlite_checkpointer

    db = tmp_path / "incidents.db"
    first = DroneControlAPI(cfg)
    st = IncidentResponder(pipeline, first, checkpointer=sqlite_checkpointer(db)).handle(
        *_incident(pipeline, frame_factory))
    assert st.get("__interrupt__") and flight_calls(first) == []
    # restart: new responder, new drone client, new DB connection; only the file is shared
    drone = DroneControlAPI(cfg)
    resumed = IncidentResponder(pipeline, drone, checkpointer=sqlite_checkpointer(db))
    st = resumed.resume(st["incident_id"], approved=True, by="guard-1")
    assert st["outcome"] == "executed"
    assert agents_in_order(st) == FULL_PATH  # safety + human still in the path; nothing skipped
    assert drone.state.spotlight
