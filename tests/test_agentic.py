"""Phase 3: parallel gather, telemetry correlation, three safety checkpoints, alert evidence,
explanations and incident memory."""
import sqlite3

import pytest

import drone_agent.multi_agent as ma
from drone_agent.agent import SecurityAnalystAgent, make_tools, resolve_alert
from drone_agent.drone_api import FLIGHT_COMMANDS, DroneControlAPI
from drone_agent.explain import explain_alert
from drone_agent.index import FrameIndex
from drone_agent.multi_agent import IncidentResponder


def _intrusion(pipeline, frame_factory, battery=80.0):
    r = pipeline.process(frame_factory(1, "02:30", "Person climbing perimeter fence", zone="perimeter_fence",
                                       battery=battery))
    return r.alerts[0], r


def _flights(drone):
    return [e for e in drone.audit if e["command"] in FLIGHT_COMMANDS]


# ---- graph structure ---------------------------------------------------------------------------
def test_gather_agents_run_in_one_parallel_step(pipeline, frame_factory, cfg):
    a, r = _intrusion(pipeline, frame_factory)
    st = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": False}).handle(a, r)
    first = st["messages"][0]
    assert first["from"] == "supervisor" and "in parallel" in first["content"]
    assert {"perception", "history", "telemetry"} <= set(st)
    # the analyst runs once, after all three have reported
    order = [m["from"] for m in st["messages"]]
    assert order.index("security_analyst") > max(order.index(x) for x in ("perception", "tracking", "telemetry"))


def test_telemetry_agent_correlates_capture_and_current_position(pipeline, frame_factory, cfg):
    a, r = _intrusion(pipeline, frame_factory)
    st = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": False}).handle(a, r)
    tel = st["telemetry"]
    assert tel["captured_from"] == "perimeter_fence" and tel["direct_view"] is True
    assert tel["drone_zone_now"] == "dock" and tel["distance_m"] > 0 and tel["eta_s"] > 0


def test_indirect_view_is_noted_by_the_analyst(pipeline, frame_factory, cfg):
    f = frame_factory(1, "02:30", "Person climbing the fence near the backyard", zone="dock")
    r = pipeline.process(f)
    a = [x for x in r.alerts if x.rule_id == "INTRUSION"][0]
    st = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": False}).handle(a, r)
    if not st["telemetry"]["direct_view"]:
        assert any("not looking" in x for x in st["assessment"]["reasons"])


# ---- safety checkpoints --------------------------------------------------------------------------
def test_plan_check_vetoes_plan_that_would_breach_battery_reserve(pipeline, frame_factory, cfg):
    """31% passes the 30% capability check, but the intrusion plan (+return) needs ~7.5% -> below reserve."""
    drone = DroneControlAPI(cfg)
    drone.state.battery_pct = 31
    a, r = _intrusion(pipeline, frame_factory)
    st = IncidentResponder(pipeline, drone, approver=lambda s: pytest.fail("human must not be asked")).handle(a, r)
    assert st["safety"]["flight_allowed"] is True and st["plan_check"]["ok"] is False
    assert st["plan"]["replanned"] and not st["plan"]["requires_approval"]
    assert "Dispatch guard" in st["plan"]["actions"][0]["params"]["message"]
    assert _flights(drone) == [] and st["outcome"] == "ground_response"  # no flight: not "executed"


def test_plan_check_enforces_altitude_ceiling(pipeline, frame_factory, cfg, monkeypatch):
    monkeypatch.setitem(ma.PLAYBOOK, "INTRUSION", [("fly_to", {}), ("hover", {"altitude_m": 500})])
    drone = DroneControlAPI(cfg)
    a, r = _intrusion(pipeline, frame_factory)
    st = IncidentResponder(pipeline, drone, approver=lambda s: pytest.fail("human must not be asked")).handle(a, r)
    assert any("ceiling" in p for p in st["plan_check"]["problems"]) and _flights(drone) == []


def test_b1_preflight_recheck_after_late_approval_battery(pipeline, frame_factory, cfg):
    """Audit B1: battery fell while the incident waited for a human. Before: the executor tried fly_to and only
    the drone API refused it. Now Safety re-checks and the plan becomes a ground response; no flight call."""
    drone = DroneControlAPI(cfg)
    resp = IncidentResponder(pipeline, drone)  # real interrupt
    a, r = _intrusion(pipeline, frame_factory)
    st = resp.handle(a, r)
    assert resp.pending(st)
    drone.state.battery_pct = 26
    out = resp.resume(st["incident_id"], approved=True, by="guard-1")
    assert out["preflight"]["ok"] is False and out["plan"]["replanned"]
    assert _flights(drone) == []
    assert [x["command"] for x in out["execution"]] == ["notify", "notify"]
    assert "VETO at pre-flight" in " ".join(m["content"] for m in out["messages"])


def test_b1_preflight_recheck_after_link_loss(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg)
    resp = IncidentResponder(pipeline, drone)
    a, r = _intrusion(pipeline, frame_factory)
    st = resp.handle(a, r)
    drone.state.link_ok = False
    out = resp.resume(st["incident_id"], approved=True)
    assert "no telemetry link" in out["preflight"]["problems"] and _flights(drone) == []


def test_preflight_pass_still_executes(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg)
    resp = IncidentResponder(pipeline, drone)
    a, r = _intrusion(pipeline, frame_factory)
    out = resp.resume(resp.handle(a, r)["incident_id"], approved=True)
    assert out["preflight"]["ok"] and out["outcome"] == "executed" and drone.state.spotlight


# ---- evidence and explanations -------------------------------------------------------------------
def test_alerts_carry_rule_inputs_as_evidence(day_run):
    p, _ = day_run
    by_rule = {r["rule_id"]: r["evidence"] for r in p.index.alerts()}
    assert by_rule["LOITERING"]["trigger"] == "described as loitering"
    assert by_rule["LOITERING"]["superseded"] == ["NIGHT_PERSON"]
    assert by_rule["INTRUSION"]["trigger"] == "climbing" and by_rule["INTRUSION"]["night"] is True
    assert by_rule["UNKNOWN_VEHICLE_NIGHT"]["flags"] == ["no visible plates", "headlights off"]
    assert by_rule["BATTERY_LOW"]["threshold_pct"] == 20
    assert by_rule["ALTITUDE_LIMIT"]["altitude_m"] > by_rule["ALTITUDE_LIMIT"]["ceiling_m"]
    assert all("caption" in e for e in by_rule.values())


def test_explanation_separates_history_at_alert_time_from_later(day_run, cfg):
    p, _ = day_run
    text = explain_alert("ALR-0001", p.index, p.tracker, cfg)
    assert "RULE INPUTS: trigger = described as loitering" in text
    assert "HISTORY AT ALERT TIME: P001 seen 1x" in text and "SEEN AFTERWARDS: 00:03" in text
    assert 'frame 1 at 00:01' in text
    assert "No alert ALR-9999" in explain_alert("ALR-9999", p.index, p.tracker, cfg)


def test_resolve_alert_from_natural_language(day_run):
    p, _ = day_run
    rule = {r["alert_id"]: r["rule_id"] for r in p.index.alerts()}
    assert rule[resolve_alert(p.index, "why was the 02:30 event suspicious?")] == "INTRUSION"
    assert rule[resolve_alert(p.index, "why was the black SUV flagged")] == "UNKNOWN_VEHICLE_NIGHT"
    assert resolve_alert(p.index, "alr-3") == "ALR-0003"
    assert resolve_alert(p.index, "why is the sky blue") is None


def test_incidents_are_stored_and_explainable(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg)
    resp = IncidentResponder(pipeline, drone)
    a, r = _intrusion(pipeline, frame_factory)
    st = resp.handle(a, r)
    assert pipeline.index.incidents()[0]["status"] == "awaiting_approval"
    resp.resume(st["incident_id"], approved=True, by="guard-1")
    inc = pipeline.index.incidents(a.alert_id)[0]
    assert inc["status"] == "executed" and inc["approval"]["by"] == "guard-1"
    text = explain_alert(a.alert_id, pipeline.index, pipeline.tracker, cfg)
    assert "RESPONSE: incident" in text and "approved by guard-1" in text
    tools = {t.name: t for t in make_tools(pipeline, drone)}
    assert "executed" in tools["get_incidents"].invoke({}) and "approved by guard-1" in tools["get_incidents"].invoke({})
    assert "WHY: rule INTRUSION" in tools["explain_alert"].invoke({"alert": "02:30 intrusion"})


def test_fallback_answers_why_and_did_the_drone_respond(pipeline, frame_factory, cfg):
    resp = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": True})
    a, r = _intrusion(pipeline, frame_factory)
    resp.handle(a, r)
    ag = SecurityAnalystAgent(pipeline)
    assert ag._fallback("Why did your system classify this as suspicious?").startswith(a.alert_id)
    assert "executed" in ag._fallback("Did the drone respond to the fence intrusion?")


def test_safety_veto_shows_in_explanation(pipeline, frame_factory, cfg):
    drone = DroneControlAPI(cfg)
    drone.state.battery_pct = 20
    a, r = _intrusion(pipeline, frame_factory)
    IncidentResponder(pipeline, drone).handle(a, r)
    assert "SAFETY VETO: battery 20%" in explain_alert(a.alert_id, pipeline.index, pipeline.tracker, cfg)


# ---- storage -------------------------------------------------------------------------------------
def test_old_database_without_evidence_column_is_migrated(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE alerts (alert_id TEXT PRIMARY KEY, rule_id TEXT, severity TEXT, severity_rank "
                "INTEGER, message TEXT, ts TEXT, ts_epoch REAL, frame_id INTEGER, zone TEXT, entity_id TEXT, "
                "recommendation TEXT, analyst_note TEXT)")
    con.commit()
    con.close()
    idx = FrameIndex(db)
    assert "evidence" in {r[1] for r in idx.conn.execute("PRAGMA table_info(alerts)")}


def test_api_explain_endpoint(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import drone_agent.api as api
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    api.S = api.State(use_llm=False, incident_db=tmp_path / "i.db")
    c = TestClient(api.app)
    c.post("/frames", json={"timestamp": "2026-11-25T02:30:00", "description": "Person climbing perimeter fence",
                            "telemetry": {"lat": 18.52, "lon": 73.8567, "zone": "perimeter_fence"}})
    body = c.get("/alerts/ALR-0001/explain").json()
    assert "WHY: rule INTRUSION" in body["explanation"] and body["evidence"]["trigger"] == "climbing"
    assert "awaiting_approval" in body["explanation"]
    assert c.get("/alerts/ALR-0042/explain").status_code == 404


# ---- reports (Phase 4.4) ---------------------------------------------------------------------------
def test_security_report_sections_are_built_from_facts(day_run, cfg):
    from drone_agent.summarizer import security_report
    p, _ = day_run
    rep = security_report(p.index, p.tracker, cfg)
    for h in ("## Daily summary", "## Incident summary", "## Vehicle activity", "## People",
              "## Suspicious activity"):
        assert h in rep
    assert "| Blue Ford F150 | no |" in rep and "11:58, 18:30" in rep  # repeat entries
    assert "| White Toyota Camry | yes |" in rep  # known vehicle
    assert "Black SUV" in rep and "Suv" not in rep
    assert "main gate 6 min" in rep  # loiterer's time in zone
    assert rep.count("`ALR-") == 4  # 4 HIGH/CRITICAL alerts, each traceable to its alert id
    only = security_report(p.index, p.tracker, cfg, ("vehicles",))
    assert "## Vehicle activity" in only and "## People" not in only


def test_report_tool_and_api(day_run, monkeypatch, tmp_path):
    p, _ = day_run
    assert "## Vehicle activity" in {t.name: t for t in make_tools(p)}["get_security_report"].invoke(
        {"section": "vehicles"})
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import drone_agent.api as api
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    api.S = api.State(use_llm=False, incident_db=tmp_path / "i.db")
    c = TestClient(api.app)
    c.post("/frames", json={"timestamp": "2026-11-25T02:30:00", "description": "Person climbing perimeter fence",
                            "telemetry": {"lat": 18.52, "lon": 73.8567, "zone": "perimeter_fence"}})
    body = c.get("/report", params={"section": "incidents"}).json()["report"]
    assert "awaiting_approval" in body
    assert c.get("/report", params={"section": "bogus"}).status_code == 422


def test_explanation_without_incident_says_no_action_was_taken(day_run, cfg):
    """Live Qwen 7B, before the fix, answered 'the drone was dispatched to hold position over the intruder' -
    it read the playbook line as an action record. The explanation must say no action was logged."""
    p, _ = day_run
    text = explain_alert("ALR-0002", p.index, p.tracker, cfg)
    assert "no drone action was taken or logged" in text
    assert "RECOMMENDED PLAYBOOK (a recommendation, not a record of actions)" in text


def test_explanation_says_pending_plan_has_not_acted(pipeline, frame_factory, cfg):
    """Live Qwen 7B, with the 02:30 incident still awaiting approval, answered 'the drone is instructed to hold
    position, start recording'. The explanation must state that a pending plan has not acted."""
    drone = DroneControlAPI(cfg)
    resp = IncidentResponder(pipeline, drone)
    a, r = _intrusion(pipeline, frame_factory)
    st = resp.handle(a, r)
    text = explain_alert(a.alert_id, pipeline.index, pipeline.tracker, cfg)
    assert "DRONE ACTION: NONE YET - the plan is waiting for a human decision; the drone has not acted." in text
    resp.resume(st["incident_id"], approved=False)
    assert "DRONE ACTION: NONE - the operator rejected the plan" in explain_alert(a.alert_id, pipeline.index,
                                                                                  pipeline.tracker, cfg)


def test_explanation_reports_executed_flight(pipeline, frame_factory, cfg):
    resp = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": True})
    a, r = _intrusion(pipeline, frame_factory)
    resp.handle(a, r)
    assert "DRONE ACTION: executed: fly_to, hover, spotlight_on, record, notify." in explain_alert(
        a.alert_id, pipeline.index, pipeline.tracker, cfg)


def test_soft_link_reaches_tracking_agent_explanation_api_and_router(pipeline, frame_factory, cfg):
    pipeline.process(frame_factory(1, "00:01", "Person in dark hoodie loitering near main gate"))
    r = pipeline.process(frame_factory(2, "00:45", "Person in dark hoodie loitering near main gate"))
    a = [x for x in r.alerts if x.rule_id == "LOITERING"][0]
    st = IncidentResponder(pipeline, DroneControlAPI(cfg), approver=lambda s: {"approved": False}).handle(a, r)
    assert st["history"]["possible_match"]["entity_id"] == "P001"
    assert "not merged" in " ".join(m["content"] for m in st["messages"] if m["from"] == "tracking")
    assert st["assessment"]["threat_level"] == "high"  # a soft link never escalates
    assert "POSSIBLE EARLIER SIGHTING (soft link, not merged" in explain_alert(a.alert_id, pipeline.index,
                                                                               pipeline.tracker, cfg)
    ans = SecurityAnalystAgent(pipeline)._fallback("Was the same person detected previously?")
    assert "P002" in ans and "possibly the same person as P001" in ans and "not merged" in ans
