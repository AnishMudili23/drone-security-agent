"""Endpoints behind the React console: replay control, overview, entities, telemetry, incident detail,
failure injection, real-footage replay, the WebSocket event stream and static frontend serving."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import drone_agent.api as api  # noqa: E402


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents.db")
    return TestClient(api.app)


def test_step_run_reset(client):
    assert client.get("/scenario").json() == {"pos": 0, "total": 153, "frames": 0, "alerts": 0, "incidents": []}
    out = client.post("/scenario/step", json={"n": 5}).json()
    assert out["pos"] == 5 and out["frames"] == 5
    out = client.post("/scenario/run").json()
    assert out["pos"] == 153 and out["frames"] == 153
    assert client.post("/scenario/run").json()["frames"] == 153  # nothing left: no duplicate processing
    client.post("/scenario/reset")
    assert client.get("/scenario").json()["pos"] == 0 and client.get("/incidents").json() == []
    assert client.post("/scenario/step", json={"n": 0}).status_code == 422


def test_overview_reflects_backend_state(client):
    assert client.get("/overview").json()["status"] == "idle"
    client.post("/scenario/run")
    ov = client.get("/overview").json()
    assert ov["frames"] == 153 and ov["status"] == "action_needed" and ov["awaiting_approval"] == 4
    assert ov["alerts_by_severity"] == {"critical": 2, "high": 2, "medium": 4, "low": 1}
    assert ov["tracked_objects"]["vehicle"] == 5 and len(ov["alerts_per_hour"]) == 24
    assert sum(h["alerts"] for h in ov["alerts_per_hour"]) == 9
    assert [a["rule_id"] for a in ov["recent_serious"]][-1] == "LOITERING"  # newest first


def test_entities_and_telemetry(client):
    client.post("/scenario/run")
    ents = client.get("/entities", params={"object_type": "vehicle"}).json()
    f150 = next(e for e in ents if e["label"] == "blue ford f150")
    assert [x[11:16] for x in f150["entries"]] == ["11:58", "18:30"] and f150["known"] is False
    assert client.get(f"/entities/{f150['entity_id']}").json()["sightings"] == 5
    assert client.get("/entities/V999").status_code == 404
    tel = client.get("/telemetry").json()
    assert len(tel) == 153 and {"battery_pct", "altitude_m", "lat", "lon"} <= set(tel[0])


def test_incident_detail_has_timestamped_agent_messages(client):
    client.post("/scenario/step", json={"n": 30})
    inc = next(i for i in client.get("/incidents").json() if i["rule_id"] == "INTRUSION")
    detail = client.get(f"/incidents/{inc['incident_id']}").json()
    senders = [m["from"] for m in detail["messages"]]
    assert {"perception", "tracking", "telemetry", "security_analyst", "safety", "response"} <= set(senders)
    assert all(m["ts"] for m in detail["messages"])
    assert detail["safety"]["plan_check"]["ok"] is True
    assert client.get("/incidents/INC-nope").status_code == 404


def test_inject_low_battery_then_approve_vetoes_at_preflight(client):
    """The console's demo: pending incident -> battery drops -> approve -> safety vetoes, nothing flies."""
    client.post("/scenario/step", json={"n": 30})
    inc = next(i for i in client.get("/incidents").json() if i["status"] == "awaiting_approval")
    d = client.post("/drone/inject", json={"battery_pct": 26}).json()
    assert d["status"]["battery_pct"] == 26
    rec = client.post(f"/incidents/{inc['incident_id']}/decision", json={"approved": True}).json()
    assert rec["status"] == "ground_response" and rec["safety"]["preflight"]
    assert not [e for e in client.get("/drone").json()["audit"] if e["command"] == "fly_to"]
    assert client.post("/drone/inject", json={"battery_pct": 140}).status_code == 422


def test_ask_returns_evidence_field(client):
    client.post("/scenario/run")
    body = client.post("/ask", json={"question": "Why was the black SUV flagged?"}).json()
    assert body["mode"] == "fallback" and "UNKNOWN_VEHICLE_NIGHT" in body["answer"] and body["evidence"] == []


def test_footage_replay_uses_cached_model_outputs(client):
    clips = {c["clip"]: c for c in client.get("/footage").json()}
    if not clips:
        pytest.skip("no cached VLM predictions")
    assert clips["person_walking_night"]["frames"] == 8 and clips["person_walking_night"]["night"] is True
    frames = client.get("/footage/person_walking_night").json()
    first = frames[0]
    assert first["boxes"] and first["detections"][0]["source"] == "detector"  # VLM missed it, YOLO added it
    assert {d["entity_id"] for f in frames[1:7] for d in f["detections"]} == {"P001"}  # one walker, one id
    assert client.get(first["image_url"]).headers["content-type"] == "image/jpeg"
    assert client.get("/footage-image/..%2F..%2Fconfig%2Fproperty.json").status_code == 404
    assert client.get("/footage/nope").status_code == 404


def test_websocket_streams_backend_events(client):
    with client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["data"]["total"] == 153
        client.post("/frames", json={"timestamp": "2026-11-25T02:30:00", "description": "Person climbing perimeter fence",
                                     "telemetry": {"lat": 18.52, "lon": 73.8567, "zone": "perimeter_fence"}})
        kinds = []
        while "incident" not in kinds:
            kinds.append(ws.receive_json()["type"])
        assert kinds[:2] == ["frame", "alert"]


def test_frontend_is_served_when_built(client, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "FRONTEND_DIST", tmp_path / "missing")
    assert client.get("/app/").status_code == 404
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<div id=root></div>")
    (dist / "assets" / "a.js").write_text("console.log(1)")
    monkeypatch.setattr(api, "FRONTEND_DIST", dist)
    assert client.get("/app/incidents/INC-1").text == "<div id=root></div>"  # client-side route
    assert client.get("/app/assets/a.js").text == "console.log(1)"
    assert client.get("/app/../../config/property.json").status_code in (200, 404)
    assert "property_name" not in client.get("/app/..%2F..%2Fconfig%2Fproperty.json").text
    assert client.get("/", follow_redirects=False).headers["location"] == "/app/"


def test_events_endpoint_seeds_late_clients(client):
    assert client.get("/events").json() == []
    client.post("/scenario/step", json={"n": 3})
    ev = client.get("/events").json()
    assert [e["type"] for e in ev][:1] == ["frame"] and len(ev) >= 3
    assert [e["seq"] for e in ev] == sorted(e["seq"] for e in ev)  # oldest first, resumable by seq
    assert len(client.get("/events", params={"limit": 2}).json()) == 2


def test_site_layout_with_alert_counts(client):
    client.post("/scenario/run")
    s = client.get("/site").json()
    zones = {z["key"]: z for z in s["zones"]}
    assert {"main_gate", "perimeter_fence", "warehouse"} <= set(zones)
    assert zones["perimeter_fence"]["serious_alerts"] == 1 and zones["main_gate"]["serious_alerts"] == 3
    assert zones["warehouse"]["restricted"] in {"night", "always"} and s["geofence_radius_m"] > 0
